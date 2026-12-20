"""'Hey Rory' wake word with Vosk, restricted to a tiny grammar (a few % of one CPU core).
The model is loaded only while the wake word is switched on, and freed when it is switched off."""

import json
import logging
import os
import re
import threading
import time

from voicepilot.core import config
from voicepilot.voice.mic import RATE, mic

log = logging.getLogger("voicepilot")

# "rory" is in the small Vosk vocabulary. Nearby spellings cover mishears.
WAKE_PHRASES = ["hey rory", "hey roar ee", "hey row ree", "hey lori", "a rory"]
_COOLDOWN_S = 1.5

# Whisper's spelling of the wake phrase at the start of a transcript.
STRIP = re.compile(
    r"^\W*(hey|hi|hay|a|okay|ok)[\s,]+(rory|rori|rorie|lori|roary|row[\s-]?ree|roar[\s-]?ee)\b[\W]*",
    re.I,
)


def _trim() -> None:
    """Hand freed model memory back to the system (glibc keeps it otherwise)."""
    import gc
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


# Whisper hears the wake phrase as "Hey, Nicky", "Hey Deke", ... : after a wake trigger,
# drop a leading greeting plus the one word after it.
_VERBS = r"open|close|quit|exit|start|launch|run|type|write|say|set|change|bind|turn|lower|raise|minimi[sz]e|maximi[sz]e|switch|go|join|send|find|play|stop|mute|unmute|increase|decrease|leave|cancel|confirm|answer|pause|resume|screenshot|search|look|apply|deafen"
_LOOSE = re.compile(r"^\W*(hey|hi|hay|a|okay|ok)\b[\s,.!?-]+(?!(" + _VERBS + r")\b)[\w'-]+[\s,.!?-]*", re.I)
_GREETING = re.compile(r"^\W*(hey|hi|hay|okay|ok)\b[\s,.!?-]*(?=(" + _VERBS + r")\b)", re.I)
_ONE_WORD = re.compile(r"^\W*(?!(" + _VERBS + r")\b)[\w'-]+[.!?,]\s+(?=\w)", re.I)


def strip_wake(text: str) -> str:
    out = STRIP.sub("", text, count=1)
    if out == text:
        out = _LOOSE.sub("", text, count=1)
    if out == text:
        out = _GREETING.sub("", text, count=1)
    if out == text:
        # A mangled wake phrase heard as one odd word: "Peidaki. Close Mega Man X."
        out = _ONE_WORD.sub("", text, count=1)
    return out.strip()


class WakeWord:
    def __init__(self, on_wake):
        self.on_wake = on_wake
        self._lock = threading.Lock()
        self._model = None
        self._rec = None
        self._paused = False
        self._last = 0.0
        self.error = ""

    @property
    def enabled(self) -> bool:
        return self._rec is not None

    @property
    def model(self):
        return self._model

    def set_enabled(self, on: bool) -> None:
        if on and not self.enabled:
            self._enable()
        elif not on and self.enabled:
            self._disable()

    def pause(self, paused: bool) -> None:
        """Ignore the mic while a command is being recorded or carried out."""
        with self._lock:
            self._paused = paused
            if not paused and self._rec is not None:
                self._rec.Reset()

    def _enable(self) -> None:
        path = config.load()["vosk_model"]
        if not os.path.isdir(path):
            self.error = "The wake word model is missing."
            log.warning("%s (%s)", self.error, path)
            return
        try:
            import vosk
        except ImportError:
            self.error = "vosk is not installed."
            return
        vosk.SetLogLevel(-1)
        model = vosk.Model(path)
        grammar = WAKE_PHRASES + ["[unk]"]
        rec = vosk.KaldiRecognizer(model, RATE, json.dumps(grammar))
        with self._lock:
            self._model, self._rec = model, rec
        self.error = ""
        mic.hold("wake", self._feed)
        log.info("wake word on")

    def _disable(self) -> None:
        mic.let_go("wake")
        with self._lock:
            self._rec = None
            self._model = None  # freed by vosk's __del__
        _trim()
        log.info("wake word off")

    def _feed(self, chunk: bytes) -> None:
        with self._lock:
            rec = self._rec
            if rec is None or self._paused:
                return
            final = rec.AcceptWaveform(chunk)
            text = json.loads(rec.Result() if final else rec.PartialResult()).get("text" if final else "partial", "")
            hit = any(phrase in text for phrase in WAKE_PHRASES)
            if hit:
                rec.Reset()
        if hit and time.monotonic() - self._last > _COOLDOWN_S:
            self._last = time.monotonic()
            log.info("wake word heard (%s)", text)
            self.on_wake()
