"""Silero VAD (ONNX, ~2 MB): speech probability for 16 kHz mono s16 audio.

Much more reliable than an energy threshold: fans, game audio and breathing don't count as
speech, so the recorder can stop after a short silence without cutting off pauses.
One onnxruntime session (single thread, ~25 MB) is created on first use and shared.
"""

from __future__ import annotations

import logging
import os
import threading

from voicepilot.core import config

log = logging.getLogger("voicepilot")

WINDOW = 512     # samples per model step at 16 kHz (32 ms)
CONTEXT = 64     # samples of the previous window the model expects in front

_session = None
_session_lock = threading.Lock()
_failed = False


def model_path() -> str:
    return os.path.join(config.ROOT, "models", "silero", "silero_vad.onnx")


def _load():
    global _session, _failed
    with _session_lock:
        if _session is not None or _failed:
            return _session
        try:
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            options.log_severity_level = 3
            _session = ort.InferenceSession(model_path(), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        except Exception as exc:  # noqa: BLE001 - the recorder falls back to energy
            log.warning("vad: Silero unavailable (%s); using the energy detector", exc)
            _failed = True
        return _session


def available() -> bool:
    return _load() is not None


class Stream:
    """Feed s16 chunks of any size; prob() gives the highest speech probability among them."""

    def __init__(self):
        import numpy as np

        self.np = np
        self.session = _load()
        if self.session is None:
            raise RuntimeError("Silero VAD is not available")
        self.reset()

    def reset(self) -> None:
        np = self.np
        self.state = np.zeros((2, 1, 128), dtype=np.float32)
        self.context = np.zeros(CONTEXT, dtype=np.float32)
        self.pending = np.zeros(0, dtype=np.float32)
        self.sr = np.array(16000, dtype=np.int64)

    def prob(self, chunk: bytes) -> float:
        np = self.np
        samples = np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0
        self.pending = np.concatenate([self.pending, samples])
        best = 0.0
        while len(self.pending) >= WINDOW:
            window, self.pending = self.pending[:WINDOW], self.pending[WINDOW:]
            x = np.concatenate([self.context, window])[None, :]
            out, self.state = self.session.run(None, {"input": x, "state": self.state, "sr": self.sr})
            self.context = window[-CONTEXT:]
            best = max(best, float(out[0][0]))
        return best
