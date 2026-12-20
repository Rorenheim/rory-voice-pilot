"""Local Piper speech. Falls back to silence if the binary or voice is missing."""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import threading
import time

from voicepilot.core import config

log = logging.getLogger("voicepilot")

_PIPER_DIR = os.path.join(config.ROOT, "models", "piper")
_BIN = os.path.join(_PIPER_DIR, "piper", "piper")
_VOICE = os.path.join(_PIPER_DIR, "en_US-lessac-medium.onnx")
_ESPEAK = os.path.join(_PIPER_DIR, "piper", "espeak-ng-data")
_play_lock = threading.Lock()
_play: subprocess.Popen | None = None


def stop() -> None:
    """Stop speech immediately so Enough / Stop it can interrupt."""
    global _play
    with _play_lock:
        proc, _play = _play, None
    if proc is None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        proc.kill()


def available() -> bool:
    return os.path.isfile(_BIN) and os.access(_BIN, os.X_OK) and os.path.isfile(_VOICE)


def enabled() -> bool:
    return bool(config.load().get("voiceover", True))


def speak(text: str, timeout: float = 45.0, cancel: threading.Event | None = None) -> bool:
    """Synthesize text with Piper and play it. Returns False if speech did not play."""
    said = " ".join((text or "").split())
    if not enabled() or not said or not available():
        return False
    if cancel is not None and cancel.is_set():
        return False
    wav = None
    try:
        fd, wav = tempfile.mkstemp(prefix="voice-pilot-tts-", suffix=".wav", dir=config.RUNTIME_DIR)
        os.close(fd)
        env = dict(os.environ)
        lib = os.path.join(_PIPER_DIR, "piper")
        env["LD_LIBRARY_PATH"] = lib + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        cmd = [_BIN, "--model", _VOICE, "--output_file", wav, "--quiet"]
        if os.path.isdir(_ESPEAK):
            cmd.extend(["--espeak_data", _ESPEAK])
        synth = subprocess.run(
            cmd, input=said.encode("utf-8"), capture_output=True, timeout=timeout, env=env,
        )
        if synth.returncode != 0 or not os.path.isfile(wav) or os.path.getsize(wav) < 44:
            log.warning("piper failed: %s", (synth.stderr or b"").decode("utf-8", "replace")[:300])
            return False
        global _play
        play = subprocess.Popen(["pw-play", wav], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        with _play_lock:
            _play = play
        deadline = time.monotonic() + timeout
        while play.poll() is None:
            if cancel is not None and cancel.is_set():
                stop()
                return False
            if time.monotonic() > deadline:
                stop()
                log.warning("pw-play timed out")
                return False
            time.sleep(0.05)
        with _play_lock:
            if _play is play:
                _play = None
        if play.returncode != 0:
            err = b""
            try:
                err = play.stderr.read() if play.stderr else b""
            except OSError:
                pass
            log.warning("pw-play failed: %s", err.decode("utf-8", "replace")[:200])
            return False
        return True
    except (OSError, subprocess.TimeoutExpired):
        log.exception("tts failed")
        return False
    finally:
        if cancel is not None and cancel.is_set():
            stop()
        if wav:
            try:
                os.remove(wav)
            except OSError:
                pass
