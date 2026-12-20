"""Record one command from the shared mic stream and stop on its own when the speaker goes quiet."""

import array
import math
import os
import threading
import wave

from voicepilot.core import config
from voicepilot.voice.mic import CHUNK_S, RATE, mic

_NO_SPEECH_S = 5.0       # nothing said this long after the cue = give up
_IGNORE_FIRST_S = 0.25   # the start chime may leak into the mic
_SPEECH_CHUNKS = 2       # loud chunks in a row that count as speech


def _rms(chunk: bytes) -> float:
    samples = array.array("h", chunk)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Capture:
    """Call start(); on_done(wav_path | None, reason) is called once, from the mic thread or stop()."""

    def __init__(self, on_done):
        self.on_done = on_done
        self.path = os.path.join(config.RUNTIME_DIR, "voice-pilot.wav")
        self._lock = threading.Lock()
        self._active = False
        self._frames: list[bytes] = []
        self._pre = b""
        self._hold = False

    @property
    def active(self) -> bool:
        return self._active

    def start(self, prebuffer_s: float = 0.0, hold: bool = False) -> None:
        with self._lock:
            if self._active:
                return
            self._active = True
            self._frames = []
            self._elapsed = 0.0
            self._speech_run = 0
            self._heard = False
            self._quiet = 0.0
            self._floor = None
            self._hold = bool(hold)
            cfg = config.load()
            self._max_s = float(cfg["max_record_s"])
            self._end_s = float(cfg["end_silence_s"])  # quiet this long after speech = done
        # Words said together with the wake phrase are already in the ring buffer.
        self._pre = mic.recent(prebuffer_s) if prebuffer_s else b""
        mic.hold("capture", self._feed)

    def stop(self, reason: str = "stopped") -> None:
        """End now (second button press) and keep what was said."""
        self._finish(reason)

    def abort(self) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
        mic.let_go("capture")

    def _feed(self, chunk: bytes) -> None:
        with self._lock:
            if not self._active:
                return
            self._frames.append(chunk)
            self._elapsed += CHUNK_S
            level = _rms(chunk)
            if self._elapsed < _IGNORE_FIRST_S:
                return
            # Noise floor follows the quietest recent level; speech is well above it.
            self._floor = level if self._floor is None else min(self._floor * 1.03 + 1, max(level, 1.0))
            loud = level > max(self._floor * 3.0, 350.0)
            if loud:
                self._speech_run += 1
                self._quiet = 0.0
                if self._speech_run >= _SPEECH_CHUNKS:
                    self._heard = True
            else:
                self._speech_run = 0
                self._quiet += CHUNK_S
            done = None
            if self._hold:
                if self._elapsed >= self._max_s:
                    done = "limit"
            elif self._heard and self._quiet >= self._end_s:
                done = "silence"
            elif not self._heard and self._elapsed >= _NO_SPEECH_S:
                done = "nothing"
            elif self._elapsed >= self._max_s:
                done = "limit"
        if done:
            self._finish(done)

    def _finish(self, reason: str) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            audio = self._pre + b"".join(self._frames)
            heard = self._heard
        mic.let_go("capture")
        if reason == "nothing" or (not heard and reason != "stopped") or len(audio) < RATE * 2 * 0.4:
            self.on_done(None, reason)
            return
        with wave.open(self.path, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(audio)
        self.on_done(self.path, reason)
