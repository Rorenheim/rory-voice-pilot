"""Rory's spoken replies: Kokoro, or Piper as the light alternative. Silent if neither is installed."""

from __future__ import annotations

import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave

import numpy as np

from voicepilot.core import config
from voicepilot.voice import kokoro

log = logging.getLogger("voicepilot")

_PIPER_DIR = os.path.join(config.ROOT, "models", "piper")
_BIN = os.path.join(_PIPER_DIR, "piper", "piper")
_VOICE = os.path.join(_PIPER_DIR, "en_US-lessac-medium.onnx")
_ESPEAK = os.path.join(_PIPER_DIR, "piper", "espeak-ng-data")
PIPER = "piper"
_play_lock = threading.Lock()
_play: subprocess.Popen | None = None
_stops = 0  # counts stop() calls, so a reply that is still being made knows it was stopped


def stop() -> None:
    """Stop speech immediately so Enough / Stop it can interrupt."""
    global _play, _stops
    with _play_lock:
        _stops += 1
        proc, _play = _play, None
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _piper_ready() -> bool:
    return os.path.isfile(_BIN) and os.access(_BIN, os.X_OK) and os.path.isfile(_VOICE)


def voices() -> list[dict]:
    """What the panel offers: every voice that is installed."""
    found = [{"id": key, "name": name} for key, name in kokoro.voices().items()]
    if _piper_ready():
        found.append({"id": PIPER, "name": "Piper (light, more robotic)"})
    return found


def current() -> str:
    """The chosen voice, or the best one that is installed. "" when there is none."""
    ready = [v["id"] for v in voices()]
    wanted = config.load().get("voice")
    if wanted in ready:
        return wanted
    return kokoro.DEFAULT if kokoro.DEFAULT in ready else (ready[0] if ready else "")


def available() -> bool:
    return bool(current())


def enabled() -> bool:
    return bool(config.load().get("voiceover", True))


def warm() -> None:
    """Load the voice in the background while the user is still speaking."""
    if enabled() and current() not in ("", PIPER):
        threading.Thread(target=_warm, daemon=True, name="tts-warm").start()


def _warm() -> None:
    try:
        kokoro.warm()
    except Exception:  # noqa: BLE001 - speak() falls back to Piper
        log.exception("could not load the voice")


def release() -> None:
    kokoro.release()


def _sentences(text: str) -> list[str]:
    """Pieces that are spoken one after another: the first is heard while the next is being made."""
    pieces: list[str] = []
    for part in re.split(r"(?<=[.!?…])\s+", text):
        while len(part) > 250:  # nothing may be cut off by the model's length limit
            cut = max(part.rfind(mark, 80, 250) for mark in (", ", "; ", ": ", " "))
            cut = cut if cut > 0 else 249
            pieces.append(part[:cut + 1].strip())
            part = part[cut + 1:].strip()
        if part:
            pieces.append(part)
    return pieces


def _piper(text: str, wav: str, timeout: float) -> None:
    lib = os.path.join(_PIPER_DIR, "piper")
    old = os.environ.get("LD_LIBRARY_PATH")
    cmd = [_BIN, "--model", _VOICE, "--output_file", wav, "--quiet"]
    if os.path.isdir(_ESPEAK):
        cmd.extend(["--espeak_data", _ESPEAK])
    done = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=timeout,
                          env={**os.environ, "LD_LIBRARY_PATH": lib + (f":{old}" if old else "")})
    if done.returncode != 0 or os.path.getsize(wav) < 44:
        raise OSError(f"piper failed: {(done.stderr or b'').decode('utf-8', 'replace')[:300]}")


def _kokoro(text: str, wav: str, voice: str) -> None:
    samples = kokoro.synth(text, voice)
    with wave.open(wav, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(kokoro.RATE)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def _make(text: str, voice: str, timeout: float) -> str:
    """The spoken text as a wav file. If Kokoro fails, Piper says it."""
    fd, wav = tempfile.mkstemp(prefix="voice-pilot-tts-", suffix=".wav", dir=config.RUNTIME_DIR)
    os.close(fd)
    try:
        if voice != PIPER:
            try:
                _kokoro(text, wav, voice)
                return wav
            except Exception:  # noqa: BLE001
                if not _piper_ready():
                    raise
                log.exception("kokoro failed, using piper")
        _piper(text, wav, timeout)
        return wav
    except BaseException:
        _remove(wav)
        raise


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _play_file(wav: str, stopped, deadline: float) -> bool:
    global _play
    with _play_lock:
        if stopped():
            return False
        play = _play = subprocess.Popen(["pw-play", wav], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        while play.poll() is None:
            if stopped():
                return False
            if time.monotonic() > deadline:
                log.warning("pw-play timed out")
                return False
            time.sleep(0.03)
        if stopped():
            return False
        if play.returncode != 0:
            log.warning("pw-play failed: %s", play.stderr.read().decode("utf-8", "replace")[:200])
            return False
        return True
    finally:
        if play.poll() is None:
            play.kill()
        play.wait()
        play.stderr.close()
        with _play_lock:
            if _play is play:
                _play = None


def speak(text: str, timeout: float = 45.0, cancel: threading.Event | None = None,
          voice: str | None = None) -> bool:
    """Say the text and wait until it was said. Returns False if it was not, or not to the end.
    A voice given here is a sample from the settings: it is heard even while spoken answers are off."""
    said = " ".join((text or "").split())
    chosen = voice or current()
    if not said or not chosen or (voice is None and not enabled()):
        return False
    begun, deadline, over = _stops, time.monotonic() + timeout, threading.Event()

    def stopped() -> bool:
        return over.is_set() or _stops != begun or (cancel is not None and cancel.is_set())

    ready: queue.Queue = queue.Queue()

    def make() -> None:
        try:
            for piece in _sentences(said):
                if stopped():
                    break
                ready.put(_make(piece, chosen, timeout))
        except Exception:  # noqa: BLE001
            log.exception("tts failed")
            ready.put(False)
        ready.put(None)

    maker = threading.Thread(target=make, daemon=True, name="tts")
    maker.start()
    try:
        while True:
            try:
                wav = ready.get(timeout=0.05)
            except queue.Empty:
                if stopped() or time.monotonic() > deadline:
                    return False
                continue
            if not wav:
                return wav is None and not stopped()
            try:
                if not _play_file(wav, stopped, deadline):
                    return False
            finally:
                _remove(wav)
    except OSError:
        log.exception("tts failed")
        return False
    finally:
        over.set()
        threading.Thread(target=_clean, args=(maker, ready), daemon=True, name="tts-clean").start()


def _clean(maker: threading.Thread, ready: queue.Queue) -> None:
    """Delete sentences that were made but never played."""
    maker.join()
    while not ready.empty():
        wav = ready.get()
        if wav:
            _remove(wav)
