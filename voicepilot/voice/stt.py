"""Speech to text with a whisper-cli subprocess. It exits after each file, so its memory is freed."""

import logging
import os
import re
import subprocess
import wave

from voicepilot.core import config

log = logging.getLogger("voicepilot")

# Whisper writes these for silence or noise.
_NOISE = re.compile(r"^\s*[\[(].*?[\])]\s*$")


def vocabulary() -> str:
    """Words whisper should expect: the wake phrase, installed games, common apps."""
    from voicepilot.skills import games
    try:
        names = [g["name"] for g in games.installed()]
    except Exception:
        names = []
    apps = ["Steam", "Discord", "Telegram", "Spotify", "Firefox",
            "Big Picture", "Deadlock", "lobby"]
    return "Hey Rory. " + ", ".join(names + apps) + "."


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


def transcribe(wav: str, use_gpu: bool) -> str:
    cfg = config.load()
    model = model_path(cfg)
    if not os.path.isfile(cfg["whisper_bin"]):
        raise RuntimeError("whisper-cli is not built")
    if not os.path.isfile(model):
        raise RuntimeError("the whisper model file is missing")
    # This whisper build is CPU-only; "use_gpu" here only means no game is running.
    threads = cfg["whisper_threads"] if use_gpu else cfg["cpu_threads_in_game"]
    argv = [
        cfg["whisper_bin"], "-m", model, "-f", wav,
        "-t", str(int(threads)), "-nt", "-np", "-l", "en", "-fa", "-ng",
        "-ac", str(_audio_ctx(wav)),
        "--prompt", vocabulary(),
    ]
    log.info("stt: model=%s threads=%s", os.path.basename(model), threads)
    from voicepilot.core.tasks import current_token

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
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    lines = [line for line in lines if not _NOISE.match(line)]
    return dedupe(" ".join(lines).strip())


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
    """Keep the speech model ready (resident server). whisper-cli needs nothing."""


def release() -> None:
    """Free the speech model."""
