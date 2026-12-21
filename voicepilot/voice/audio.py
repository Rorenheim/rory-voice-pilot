"""Record one command from the shared mic stream and stop on its own when the speaker goes quiet."""

import array
import math
import os
import re
import tempfile
import threading
import wave

from voicepilot.core import config
from voicepilot.voice import vad
from voicepilot.voice.mic import CHUNK_S, RATE, mic

_NO_SPEECH_S = 5.0       # nothing said this long after the cue = give up
_IGNORE_FIRST_S = 0.25   # the start chime may leak into the mic
_SPEECH_CHUNKS = 2       # loud chunks in a row that count as speech
# Silero: speech starts at p >= _VAD_ON and continues while p >= _VAD_OFF (hysteresis).
_VAD_ON, _VAD_OFF = 0.5, 0.35
_COMMAND_SPEECH_S = 0.9  # after this much speech, a short silence ends the command
_ENERGY_END_S = 1.3      # end silence for the energy fallback (it cannot tell pauses from noise)
_TAIL_WAIT_S = 0.6       # how long a pause may wait for the "did they finish?" check
_TAIL_MAX_S = 2.0        # longest pause allowed when the last words sound unfinished
# Last words that mean the sentence goes on ("open steam and", "type hello to").
_UNFINISHED = re.compile(r"(\b(and|then|to|the|a|an|of|for|with|or|but|so|um+|uh+|like|my|in|on|at|that|"
                         r"which|because|if|after|before|into|about)|,)\W*$", re.I)


def unfinished(text: str) -> bool:
    """True when a transcript stops mid-sentence, so a pause is a breath, not the end."""
    return bool(_UNFINISHED.search((text or "").strip()))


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

    def start(self, prebuffer_s: float = 0.0, hold: bool = False, wait_s: float | None = None,
              nothing_s: float | None = None) -> None:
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
            self._end_s = float(cfg["end_silence_s"])      # quiet this long after a command = done
            self._wait_s = float(cfg["start_silence_s"] if wait_s is None else wait_s)
            self._nothing_s = float(_NO_SPEECH_S if nothing_s is None else nothing_s)
            self._speech_s = 0.0
            self._speaking = False
            self._tail = None  # None | "pending" | "unfinished" | "finished", per pause
            try:
                self._vad = vad.Stream() if vad.available() else None
            except Exception:  # noqa: BLE001 - fall back to energy
                self._vad = None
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
            if self._vad is not None:
                prob = self._vad.prob(chunk)  # always fed, so its state follows the audio
                if self._elapsed < _IGNORE_FIRST_S:
                    return
                loud = prob >= _VAD_ON or (self._speaking and prob >= _VAD_OFF)
                self._speaking = loud
                end_s = self._end_s if self._speech_s >= _COMMAND_SPEECH_S else self._wait_s
            else:
                level = _rms(chunk)
                if self._elapsed < _IGNORE_FIRST_S:
                    return
                # Noise floor follows the quietest recent level; speech is well above it.
                self._floor = level if self._floor is None else min(self._floor * 1.03 + 1, max(level, 1.0))
                loud = level > max(self._floor * 3.0, 350.0)
                end_s = max(self._end_s, _ENERGY_END_S)
            if loud:
                self._speech_s += CHUNK_S
                self._speech_run += 1
                self._quiet = 0.0
                self._tail = None
                if self._speech_run >= _SPEECH_CHUNKS:
                    self._heard = True
            else:
                self._speech_run = 0
                self._quiet += CHUNK_S
            done = None
            if self._hold:
                if self._elapsed >= self._max_s:
                    done = "limit"
            elif self._heard and self._quiet >= end_s:
                if self._tail is None and self._vad is not None:
                    self._tail = "pending"
                    threading.Thread(target=self._check_tail, args=(self._pre + b"".join(self._frames),),
                                     daemon=True, name="speech-tail").start()
                if self._tail == "pending" and self._quiet < end_s + _TAIL_WAIT_S:
                    pass  # wait briefly for the verdict
                elif self._tail == "unfinished" and self._quiet < _TAIL_MAX_S:
                    pass  # "...and" / "...then": a breath, keep listening
                else:
                    done = "silence"
            elif not self._heard and self._elapsed >= self._nothing_s:
                done = "nothing"
            elif self._elapsed >= self._max_s:
                done = "limit"
        if done:
            self._finish(done)

    def _check_tail(self, audio: bytes) -> None:
        verdict = "finished"
        try:
            from voicepilot.voice import stt

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
                path = handle.name
            with wave.open(path, "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(audio)
            if unfinished(stt.transcribe(path)):
                verdict = "unfinished"
        except Exception:  # noqa: BLE001 - no verdict means the normal pause rule
            pass
        finally:
            try:
                os.remove(path)
            except (OSError, UnboundLocalError):
                pass
        with self._lock:
            if self._tail == "pending":
                self._tail = verdict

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
