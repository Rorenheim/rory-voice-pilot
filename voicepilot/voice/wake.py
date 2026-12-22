"""Wake word: Rory, Hey Rory, or Hi Rory. Vosk uses a tiny grammar (a few % of one CPU core).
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

WAKE_PHRASES = [  # Vosk's small model knows "rory"; the two spellings cover how it splits a mishear
    "rory", "hey rory", "hey roar ee", "hey row ree", "hi rory",
]
_COOLDOWN_S = 1.5
# Accepted spellings. "rori" isn't in Vosk's vocabulary (so not in the grammar) but is harmless here.
_WAKE_SET = {phrase.lower() for phrase in WAKE_PHRASES} | {"rori", "hey rori", "hi rori"}

# Whisper's spelling of the wake phrase at the start of a transcript.
STRIP = re.compile(
    r"^\W*(?:(?:hey|hi|hay)[\s,]+)?(rory|rori|rorie|lori|roary|row[\s-]?ree|roar[\s-]?ee)\b[\W]*"
    # What Whisper made of a real "Hey Rory": "Hey Rody", "Eirori", "E Errori", "Heirory", "Yeah, hey Rory".
    r"|^\W*(?:yeah[\s,]+)?(?:hey|hi|hay)[\s,]+(?:ro[rd](?:y|i|ie|ey))\b[\W]*"
    r"|^\W*(?:h?ei|e[\s,]+(?:er)?|e[\s,]*er)r?ro?[rd](?:y|i|ie)\b[\W]*",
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
_LOOSE = re.compile(r"^\W*(hey|hi|hay|okay|ok)\b[\s,.!?-]+(?!(" + _VERBS + r")\b)[\w'-]+[\s,.!?-]*", re.I)
_GREETING = re.compile(r"^\W*(hey|hi|hay|okay|ok)\b[\s,.!?-]*(?=(" + _VERBS + r")\b)", re.I)
_ONE_WORD = re.compile(r"^\W*(?!(" + _VERBS + r")\b)[\w'-]+[.!?,]\s+(?=\w)", re.I)


def heard_wake(text: str) -> bool:
    """Stage 1 (Vosk): the utterance so far starts with a wake phrase. Unknown words after it are
    fine ("hey rory [unk]" = a command in the same breath). One unknown token before it is a breath
    or noise; two or more mean the name came up mid-sentence. Whisper then confirms (confirm())."""
    words = re.sub(r"\s+", " ", (text or "").lower()).strip()
    words = re.sub(r"^\[unk\]\s+", "", words, count=1)
    if not words or words.startswith("[unk]"):
        return False
    return re.sub(r"(\s*\[unk\])+$", "", words).strip() in _WAKE_SET


SETTLE_S = 0.3   # after Vosk's hit, before Whisper looks: the end of the phrase is often still being said
CONFIRM_S = 2.5  # audio Whisper checks: the wake phrase plus a little after it

# How Whisper spells "Hey Rory" on a 2.5 s clip: "Errori", "Erory", "Herory", "A Rory", "Rory".
# The name must open the clip; "Error", "Heroes", "Sorry" and "Aurora" don't match.
CONFIRM = re.compile(r"^\W*(?:(?:hey|hi|hay|a)[\s,.!]+)?(?:h?e?r+)or+(?:y|i|ie|ee|ey)\b", re.I)


def confirm(audio: bytes) -> tuple[bool, str]:
    """Stage 2 (Whisper): the wake phrase must be the start of what was said.
    Returns (confirmed, what Whisper heard). If Whisper can't run, Vosk's hit stands."""
    import tempfile
    import wave

    from voicepilot.voice import stt

    if not audio:
        return True, ""
    path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False, dir=config.RUNTIME_DIR) as handle:
            path = handle.name
        with wave.open(path, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes(audio)
        text = stt.hear(path, prompt="Hey Rory.")[0].strip()
    except Exception as exc:  # noqa: BLE001 - never lose a real wake to a Whisper hiccup
        log.warning("wake check failed (%s); trusting the wake word", exc)
        return True, ""
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    return bool(CONFIRM.match(text) or STRIP.match(text)), text


def only_wake(text: str) -> bool:
    """What Whisper heard is the wake phrase and nothing after it."""
    rest = CONFIRM.sub("", text or "", count=1)
    return not re.search(r"\w{3,}", STRIP.sub("", rest, count=1))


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
            hit = heard_wake(text)
            if hit:
                rec.Reset()
        if hit and time.monotonic() - self._last > _COOLDOWN_S:
            self._last = time.monotonic()
            log.info("wake word heard (%s)", text)
            self.on_wake()
