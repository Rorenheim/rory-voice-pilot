"""Kokoro-82M speech on the CPU (Apache-2.0, ONNX). It never uses the graphics card.

espeak-ng turns text into phonemes. It runs as a separate program, so nothing GPL is loaded into Rory."""

from __future__ import annotations

import ctypes
import gc
import json
import logging
import os
import re
import shutil
import subprocess
import threading

import numpy as np

from voicepilot.core import config

log = logging.getLogger("voicepilot")

RATE = 24000
DIR = os.path.join(config.ROOT, "models", "kokoro")
MODEL = os.path.join(DIR, "model.onnx")
_BUNDLED = os.path.join(config.ROOT, "models", "piper", "piper")  # Piper's release brings espeak-ng along
_THREADS = 4
_IDLE_S = 180.0
_MAX_PHONEMES = 480  # the model takes 510

# id -> name in the panel. The first letter is the accent (a = American, b = British), the second f or m.
VOICES = {
    "af_heart": "Heart (American, female)",
    "af_bella": "Bella (American, female)",
    "af_nicole": "Nicole (American, female, whispering)",
    "am_michael": "Michael (American, male)",
    "am_fenrir": "Fenrir (American, male)",
    "am_puck": "Puck (American, male)",
    "bf_emma": "Emma (British, female)",
    "bm_george": "George (British, male)",
    "bm_fable": "Fable (British, male)",
}
DEFAULT = "af_heart"

# espeak's IPA (sounds that belong together are tied with ^) -> the letters Kokoro was trained on.
_SOUNDS = [("a^ɪ", "I"), ("a^ʊ", "W"), ("d^ʒ", "ʤ"), ("e^ɪ", "A"), ("t^ʃ", "ʧ"), ("ɔ^ɪ", "Y"), ("ə^l", "ᵊl"),
           ("n\u0329", "ᵊn"), ("ʲo", "jo"), ("ʲə", "jə"), ("ʲ", ""), ("ɚ", "əɹ"), ("r", "ɹ"), ("x", "k"), ("ç", "k"),
           ("ɐ", "ə"), ("ɬ", "l"), ("\u0303", ""), ("ʔ", "t")]
_AMERICAN = [("o^ʊ", "O"), ("ɜːɹ", "ɜɹ"), ("ɜː", "ɜɹ"), ("ɪə", "iə"), ("ɾ", "T"), ("ː", "")]
_BRITISH = [("e^ə", "ɛː"), ("iə", "ɪə"), ("ə^ʊ", "Q")]
_PUNCTUATION = re.compile(r"([.,!?;:…]+(?=\s|$)|\s[-–—]+\s)")

_lock = threading.Lock()
_session = None
_vocab: dict[str, int] = {}
_timer: threading.Timer | None = None


def _espeak() -> tuple[list[str], dict] | None:
    """The command and its environment: the copy in Piper's folder, else the system's."""
    own = os.path.join(_BUNDLED, "espeak-ng")
    if os.path.isfile(own):
        if not os.access(own, os.X_OK):  # Piper's archive ships it without the permission to run
            try:
                os.chmod(own, 0o755)
            except OSError:
                pass
        if os.access(own, os.X_OK):
            lib = os.environ.get("LD_LIBRARY_PATH")
            return [own, f"--path={_BUNDLED}"], {**os.environ, "LD_LIBRARY_PATH": _BUNDLED + (f":{lib}" if lib else "")}
    system = shutil.which("espeak-ng")
    return ([system], dict(os.environ)) if system else None


def _voice_file(voice: str) -> str:
    return os.path.join(DIR, "voices", f"{voice}.bin")


def voices() -> dict[str, str]:
    """The voices that can be used right now."""
    if not os.path.isfile(MODEL) or not os.path.isfile(os.path.join(DIR, "tokenizer.json")) or _espeak() is None:
        return {}
    return {key: name for key, name in VOICES.items() if os.path.isfile(_voice_file(key))}


def phonemes(text: str, british: bool = False) -> str:
    found = _espeak()
    if found is None:
        raise OSError("espeak-ng is missing")
    command, env = found
    out = ""
    for i, part in enumerate(_PUNCTUATION.split(text)):
        if i % 2:  # espeak drops punctuation, but Kokoro takes its pauses and melody from it
            out += ("—" if part.strip()[0] in "-–—" else part[0]) + " "
            continue
        if not part.strip():
            continue
        done = subprocess.run([*command, "-q", "--ipa=1", "--tie=^", "-v", "en-gb" if british else "en-us", "--stdin"],
                              input=part.strip().encode("utf-8") + b"\n",  # without it the last sound is lost
                              capture_output=True, timeout=5, env=env)
        if done.returncode != 0:
            raise OSError(f"espeak-ng failed: {done.stderr.decode('utf-8', 'replace')[:200]}")
        sounds = " ".join(done.stdout.decode("utf-8", "replace").split())
        for old, new in _SOUNDS + (_BRITISH if british else _AMERICAN):
            sounds = sounds.replace(old, new)
        out += sounds.replace("^", "").replace("_", "")
    return out.strip()


def _load():
    """The model, loaded on first use. Call with the lock held."""
    global _session
    if _session is None:
        import onnxruntime as ort

        with open(os.path.join(DIR, "tokenizer.json"), encoding="utf-8") as handle:
            _vocab.update(json.load(handle)["model"]["vocab"])
        options = ort.SessionOptions()
        options.intra_op_num_threads = _THREADS
        options.enable_cpu_mem_arena = False  # give memory back after each sentence
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # no busy waiting next to a game
        _session = ort.InferenceSession(MODEL, options, providers=["CPUExecutionProvider"])
    return _session


def _trim() -> None:
    """Hand freed memory back to the system; glibc would keep several hundred MB."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (OSError, AttributeError):  # not glibc
        pass


def _unload_later() -> None:
    global _timer
    if _timer is not None:
        _timer.cancel()
    _timer = threading.Timer(_IDLE_S, release)
    _timer.daemon = True
    _timer.start()


def warm() -> None:
    """Load the model now, so the first answer doesn't wait for it."""
    with _lock:
        _load()
        _unload_later()


def release() -> None:
    global _session, _timer
    with _lock:
        _session = None
        if _timer is not None:
            _timer.cancel()
            _timer = None
    gc.collect()
    _trim()


def synth(text: str, voice: str) -> np.ndarray:
    """One sentence as mono float samples at 24 kHz."""
    spoken = phonemes(text, british=voice.startswith("b"))
    style = np.fromfile(_voice_file(voice), dtype=np.float32).reshape(-1, 1, 256)
    with _lock:
        session = _load()
        ids = [_vocab[c] for c in spoken if c in _vocab][:_MAX_PHONEMES]
        if not ids:
            return np.zeros(0, dtype=np.float32)
        audio = session.run(None, {"input_ids": np.array([[0, *ids, 0]], dtype=np.int64),
                                   "style": style[min(len(ids), len(style) - 1)],
                                   "speed": np.ones(1, dtype=np.float32)})[0]
        _unload_later()
    _trim()
    return np.asarray(audio, dtype=np.float32).reshape(-1)
