"""Record one command from the shared mic stream and stop on its own when the speaker goes quiet."""

import array
import logging
import math
import os
import re
import tempfile
import threading
import wave

from voicepilot.core import config
from voicepilot.voice import vad
from voicepilot.voice.mic import CHUNK_S, RATE, mic

log = logging.getLogger("voicepilot")

_NO_SPEECH_S = 7.0       # nothing said this long after the cue = give up
_IGNORE_FIRST_S = 0.25   # the start chime may leak into the mic
_SPEECH_CHUNKS = 2       # loud chunks in a row that count as speech
# Silero: speech starts at p >= _VAD_ON and continues while p >= _VAD_OFF (hysteresis).
_VAD_ON, _VAD_OFF = 0.5, 0.35
_COMMAND_SPEECH_S = 0.9  # after this much speech, a short silence ends the command
_ENERGY_END_S = 1.3      # end silence for the energy fallback (it cannot tell pauses from noise)
_TAIL_START_S = 0.6      # quiet this long: transcribe already, so the text is ready when the pause ends the command
_TAIL_WAIT_S = 0.8       # how much longer a pause may wait for that text
_TAIL_MAX_S = 2.0        # longest pause allowed when the last words sound unfinished
# Last words that mean the sentence goes on ("open steam and", "type hello to").
_UNFINISHED = re.compile(r"(\b(and|then|to|the|a|an|of|for|with|or|but|so|um+|uh+|like|my|in|on|at|that|"
                         r"which|because|if|after|before|into|about)|,)\W*$", re.I)


def unfinished(text: str) -> bool:
    """True when a transcript stops mid-sentence, so a pause is a breath, not the end."""
    return bool(_UNFINISHED.search((text or "").strip()))


def _write_wav(path: str, audio: bytes) -> None:
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(audio)


def _rms(chunk: bytes) -> float:
    samples = array.array("h", chunk)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Heard:
    """What was said up to a pause, transcribed while still listening."""

    def __init__(self):
        self.ready = threading.Event()
        self.text: str | None = None  # None: not known (transcription failed)
        self.quality: dict = {}

    @property
    def goes_on(self) -> bool:
        return unfinished(self.text or "")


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
        self._waiting = False
        self._tail: Heard | None = None
        self.heard: Heard | None = None  # the transcript of the last capture, if it was made while listening

    @property
    def active(self) -> bool:
        return self._active

    def start(self, prebuffer_s: float = 0.0, hold: bool = False, wait_s: float | None = None,
              nothing_s: float | None = None, waiting: bool = False, enough=None) -> None:
        """enough(text): what was said needs no more words (a yes), so it ends at once. waiting: record, but don't end before go_on() or rearm() says the wake word was real."""
        with self._lock:
            if self._active:
                return
            self._active = True
            self._waiting = waiting
            self.heard = None
            self._last_loud = 0.0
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
            self._short_s = min(self._wait_s, float(cfg["start_silence_s"]))  # after a word or two ("louder")
            self._enough = enough
            self._speech_s = 0.0
            self._speaking = False
            self._tail = None  # the transcript up to the current pause
            try:
                self._vad = vad.Stream() if vad.available() else None
            except Exception:  # noqa: BLE001 - fall back to energy
                self._vad = None
        # Words said together with the wake phrase are already in the ring buffer.
        self._pre = mic.recent(prebuffer_s) if prebuffer_s else b""
        mic.hold("capture", self._feed)

    @property
    def elapsed(self) -> float:
        return self._elapsed if self._active else 0.0

    def go_on(self) -> None:
        """The wake word was real and a command followed in the same breath: end as usual from here."""
        with self._lock:
            self._waiting = False

    def rearm(self, since: float) -> bool:
        """The wake word was real and nothing else was said yet: the time to speak starts now, at the chime.
        since = how much had been recorded when the wake check looked. Returns False if speech went on after it."""
        with self._lock:
            self._waiting = False
            if self._last_loud > since + 0.2:
                return False  # already talking; only the wake phrase itself doesn't count
            # The wake phrase and the silence after it would only confuse the transcription.
            self._pre, self._frames = b"", self._frames[-int(0.3 / CHUNK_S):]
            self._elapsed = self._quiet = self._speech_s = self._last_loud = 0.0
            self._speech_run = 0
            self._heard = self._speaking = False
            self._tail = None
            self._short_s = min(self._short_s, self._end_s + 0.3)  # whatever comes now is the command
            return True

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
                end_s = self._end_s if self._speech_s >= _COMMAND_SPEECH_S else self._short_s
            else:
                level = _rms(chunk)
                if self._elapsed < _IGNORE_FIRST_S:
                    return
                # Noise floor follows the quietest recent level; speech is well above it.
                self._floor = level if self._floor is None else min(self._floor * 1.03 + 1, max(level, 1.0))
                loud = level > max(self._floor * 3.0, 350.0)
                end_s = max(self._end_s, _ENERGY_END_S)
            if loud:
                self._last_loud = self._elapsed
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
            elif self._waiting:
                if self._elapsed >= self._max_s:
                    done = "limit"
            elif self._heard and self._quiet >= min(_TAIL_START_S, end_s):
                if self._tail is None and self._vad is not None:
                    self._tail = Heard()
                    threading.Thread(target=self._transcribe_so_far, daemon=True, name="speech-tail",
                                     args=(self._tail, self._pre + b"".join(self._frames))).start()
                tail = self._tail
                if tail is not None and tail.ready.is_set() and self._enough and self._enough(tail.text or ""):
                    done = "silence"
                elif self._quiet < end_s:
                    pass
                elif tail is not None and not tail.ready.is_set() and self._quiet < end_s + _TAIL_WAIT_S:
                    pass  # wait briefly for the text
                elif tail is not None and tail.goes_on and self._quiet < max(_TAIL_MAX_S, end_s + 0.8):
                    pass  # "...and" / "...then": a breath, keep listening
                else:
                    done = "silence"
            elif not self._heard and self._elapsed >= self._nothing_s:
                done = "nothing"
            elif self._elapsed >= self._max_s:
                done = "limit"
        if done:
            self._finish(done)

    def _transcribe_so_far(self, tail: Heard, audio: bytes) -> None:
        path = ""
        try:
            from voicepilot.voice import stt

            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=config.RUNTIME_DIR) as handle:
                path = handle.name
            _write_wav(path, audio)
            tail.text, tail.quality = stt.hear(path)
        except Exception as error:  # noqa: BLE001 - no text means the normal pause rule
            log.info("no transcript while listening: %s", error)
        finally:
            tail.ready.set()
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _finish(self, reason: str) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            audio = self._pre + b"".join(self._frames)
            heard = self._heard
            self.heard = self._tail  # nothing was said after it, or it would be gone
        mic.let_go("capture")
        if reason == "nothing" or (not heard and reason != "stopped") or len(audio) < RATE * 2 * 0.4:
            self.on_done(None, reason)
            return
        _write_wav(self.path, audio)
        self.on_done(self.path, reason)
