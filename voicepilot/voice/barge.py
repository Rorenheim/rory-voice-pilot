"""Cheap Vosk listener for Enough / Stop it while a command or speech is running."""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from voicepilot.core import config
from voicepilot.voice.mic import RATE, mic

log = logging.getLogger("voicepilot")

STOP_PHRASES = ["enough", "stop it", "stop", "cancel", "that's enough", "that is enough"]
_COOLDOWN_S = 1.2


class BargeIn:
    def __init__(self, on_stop, model_provider=None):
        self.on_stop = on_stop
        self._model_provider = model_provider
        self._lock = threading.Lock()
        self._model = None
        self._own_model = False
        self._rec = None
        self._last = 0.0
        self._active = False

    def start(self) -> None:
        with self._lock:
            if self._active:
                return
        if not self._ensure():
            return
        mic.hold("barge", self._feed)
        with self._lock:
            self._active = True
        log.info("barge-in on")

    def stop(self) -> None:
        mic.let_go("barge")
        with self._lock:
            self._active = False
            self._rec = None
            if self._own_model:
                self._model = None
                self._own_model = False
        log.info("barge-in off")

    def _ensure(self) -> bool:
        path = config.load()["vosk_model"]
        if not os.path.isdir(path):
            log.warning("barge-in skipped; wake word model is missing")
            return False
        try:
            import vosk
        except ImportError:
            log.warning("barge-in skipped; vosk is not installed")
            return False
        vosk.SetLogLevel(-1)
        shared = None
        if self._model_provider:
            try:
                shared = self._model_provider()
            except Exception:
                shared = None
        model = shared
        own = False
        if model is None:
            model = vosk.Model(path)
            own = True
        grammar = STOP_PHRASES + ["[unk]"]
        rec = vosk.KaldiRecognizer(model, RATE, json.dumps(grammar))
        with self._lock:
            self._model = model
            self._own_model = own
            self._rec = rec
        return True

    def _feed(self, chunk: bytes) -> None:
        with self._lock:
            rec = self._rec
            if rec is None or not self._active:
                return
            final = rec.AcceptWaveform(chunk)
            if not final:
                return
            text = (json.loads(rec.Result()).get("text") or "").strip()
            hit = text in STOP_PHRASES
            if hit:
                rec.Reset()
        if hit and time.monotonic() - self._last > _COOLDOWN_S:
            self._last = time.monotonic()
            log.info("barge-in heard (%s)", text)
            self.on_stop()
