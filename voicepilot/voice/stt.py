"""Speech to text with a resident whisper-server (model stays loaded while Rory is on).

The server is a child process on 127.0.0.1 with a random free port. If it cannot start,
each command falls back to a one-shot whisper-cli run (slower: the model loads every time)."""

import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

from voicepilot.core import config
from voicepilot.core.tasks import abandonable, current_token

log = logging.getLogger("voicepilot")

# Whisper writes these for silence or noise.
_NOISE = re.compile(r"^\s*[\[(].*?[\])]\s*$|subtitles? by|subs by|amara\.org|thanks for watching", re.I)


def vocabulary() -> str:
    """Words whisper should expect: the wake phrase, installed games, common apps.
    Kept short: every prompt token is decoded on every command."""
    from voicepilot.skills import games
    try:
        names = [g["name"] for g in games.installed()]
    except Exception:
        names = []
    short = []
    for name in names:
        name = re.split(r"\s*[:\u2013\u2014-]\s+|\s+Demo$", name)[0].strip()
        if name and name.lower() not in {n.lower() for n in short}:
            short.append(name)
    apps = ["Steam", "Discord", "Telegram", "Big Picture", "lobby"]
    return "Hey Rory. " + ", ".join(short + [a for a in apps if a not in short]) + "."


def model_path(cfg: dict) -> str:
    return cfg["whisper_model_fast"] if cfg["stt_quality"] == "fast" else cfg["whisper_model"]


def _audio_ctx(wav: str) -> int:
    """Encode only as much of whisper's 30 s window as the clip needs (much faster).
    Below ~512 the model starts repeating itself, so never go lower."""
    try:
        with wave.open(wav, "rb") as handle:
            seconds = handle.getnframes() / float(handle.getframerate() or 1)
    except (OSError, wave.Error, EOFError):
        return 1500
    return max(512, min(1500, int(seconds * 50) + 128))


def _clean(raw: str) -> str:
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    lines = [line for line in lines if not _NOISE.search(line)]
    return dedupe(" ".join(lines).strip())


class _Server:
    """One whisper-server child. Restarted if the model choice changes or it dies."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.model = ""

    def _free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    def ensure(self, timeout: float = 15.0) -> bool:
        cfg = config.load()
        model = model_path(cfg)
        binary = cfg["whisper_server_bin"]
        with self.lock:
            if self.proc and self.proc.poll() is None and self.model == model:
                return True
            self._stop_locked()
            if not (os.path.isfile(binary) and os.path.isfile(model)):
                return False
            self.port, self.model = self._free_port(), model
            argv = [binary, "-m", model, "--host", "127.0.0.1", "--port", str(self.port),
                    "-t", str(int(cfg["whisper_threads"])), "-ng", "-fa", "-l", "en",
                    "-bs", "1", "-bo", "1", "-nf"]
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if self.proc.poll() is not None:
                    break
                try:
                    with socket.create_connection(("127.0.0.1", self.port), timeout=0.2):
                        log.info("stt: whisper-server ready (%s, port %s)", os.path.basename(model), self.port)
                        return True
                except OSError:
                    time.sleep(0.1)
            log.warning("stt: whisper-server did not start")
            self._stop_locked()
            return False

    def _stop_locked(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def stop(self) -> None:
        with self.lock:
            self._stop_locked()

    def transcribe(self, wav: str) -> str:
        fields = {
            "response_format": "verbose_json", "language": "en", "temperature": "0",
            "temperature_inc": "0", "no_timestamps": "true",
            "audio_ctx": str(_audio_ctx(wav)), "prompt": vocabulary(),
        }
        boundary = uuid.uuid4().hex
        body = b"".join(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode()
            for k, v in fields.items())
        with open(wav, "rb") as handle:
            body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                     f"filename=\"command.wav\"\r\nContent-Type: audio/wav\r\n\r\n").encode()
            body += handle.read() + f"\r\n--{boundary}--\r\n".encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/inference", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.loads(response.read())
        segments = data.get("segments") or []
        if segments:  # how sure whisper was: the weakest segment counts
            last_quality.clear()
            last_quality.update(
                avg_logprob=min(float(s.get("avg_logprob", 0)) for s in segments),
                no_speech_prob=max(float(s.get("no_speech_prob", 0)) for s in segments),
                raw=str(data.get("text", "")))
        return data.get("text", "")


_server = _Server()
# Confidence of the latest transcript (empty after a CLI fallback): avg_logprob, no_speech_prob, raw.
last_quality: dict = {}


def transcribe(wav: str, use_gpu: bool = False) -> str:
    """Return the text spoken in wav. Cancellable at any point."""
    token = current_token()
    last_quality.clear()
    if _server.ensure():
        started = time.monotonic()
        try:
            text = _clean(abandonable(_server.transcribe, wav))
            log.info("stt: %.2fs via server (%s)", time.monotonic() - started, model_name())
            return text
        except (OSError, ValueError, urllib.error.URLError) as exc:
            token.check()
            log.warning("stt: server request failed (%s); using whisper-cli", exc)
            _server.stop()
    return _transcribe_cli(wav, use_gpu)


def _transcribe_cli(wav: str, use_gpu: bool) -> str:
    cfg = config.load()
    model = model_path(cfg)
    if not os.path.isfile(cfg["whisper_bin"]):
        raise RuntimeError("whisper-cli is not built")
    if not os.path.isfile(model):
        raise RuntimeError("the whisper model file is missing")
    threads = cfg["whisper_threads"] if use_gpu else cfg["cpu_threads_in_game"]
    argv = [
        cfg["whisper_bin"], "-m", model, "-f", wav,
        "-t", str(int(threads)), "-nt", "-np", "-l", "en", "-fa", "-ng",
        "-ac", str(_audio_ctx(wav)), "--prompt", vocabulary(),
    ]
    token = current_token()
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    remove = token.on_cancel(proc.kill)
    try:
        out, err = proc.communicate(timeout=60)
    finally:
        remove()
    token.check()
    if proc.returncode != 0:
        log.warning("whisper failed: %s", err[-500:])
        raise RuntimeError("speech recognition failed")
    return _clean(out)


_SENTENCE = re.compile(r"(?<=[.!?])\s+")


def dedupe(text: str) -> str:
    """Whisper (with a prompt) sometimes repeats the whole sentence; keep each sentence once."""
    seen, out = set(), []
    for sentence in _SENTENCE.split(text):
        key = re.sub(r"[^a-z0-9]+", " ", sentence.lower()).strip()
        if key and key in seen:
            continue
        seen.add(key)
        out.append(sentence)
    return " ".join(out).strip()


def model_name() -> str:
    return os.path.basename(model_path(config.load()))


def warm() -> None:
    """Start the resident speech server in the background (about 300 MB with small.en)."""
    threading.Thread(target=_server.ensure, daemon=True, name="stt-warm").start()


def release() -> None:
    """Stop the speech server and free its memory."""
    _server.stop()
