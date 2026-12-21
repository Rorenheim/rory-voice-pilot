"""On-screen text with positions (RapidOCR on onnxruntime, CPU).

read() returns the words on a screenshot with normalized boxes, so the screen agent can click
a label directly and macros can find their anchors again. About 18 ms per text box: a game
menu with 20-40 labels reads in 0.4-0.8 s. The engine (~250-550 MB) loads on first use and is
dropped after IDLE_UNLOAD_S without use, so it costs nothing between commands.
"""

from __future__ import annotations

import difflib
import logging
import re
import threading
import time
from dataclasses import dataclass

from voicepilot.core import config
from voicepilot.core.tasks import abandonable

log = logging.getLogger("voicepilot")

IDLE_UNLOAD_S = 180
MAX_WIDTH = 1280          # 4K screens are read smaller; menu text stays legible and OCR stays fast
MIN_SCORE = 0.5


@dataclass
class Word:
    text: str
    score: float
    x0: float             # normalized 0..1 box in screen coordinates
    y0: float
    x1: float
    y1: float

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    def as_dict(self) -> dict:
        return {"text": self.text, "x": round(self.cx, 3), "y": round(self.cy, 3),
                "box": [round(v, 4) for v in (self.x0, self.y0, self.x1, self.y1)]}


_engine = None
_engine_threads = 0
_lock = threading.Lock()
_last_used = 0.0
_reaper: threading.Timer | None = None


def _threads() -> int:
    from voicepilot.core import llm

    cfg = config.load()
    try:
        return int(cfg["cpu_threads_in_game"]) if llm.constrained() else int(cfg["whisper_threads"])
    except Exception:  # noqa: BLE001
        return 4


def _make_engine(threads: int):
    """RapidOCR with capped CPU threads (it uses every core by default) and no rotation step."""
    from rapidocr_onnxruntime import RapidOCR, utils as rutils

    original = rutils.SessionOptions

    def limited():
        options = original()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        return options

    rutils.SessionOptions = limited
    try:
        return RapidOCR(use_angle_cls=False, print_verbose=False)
    finally:
        rutils.SessionOptions = original


def _get():
    global _engine, _engine_threads, _last_used
    threads = _threads()
    with _lock:
        if _engine is None or _engine_threads != threads:
            started = time.monotonic()
            _engine, _engine_threads = _make_engine(threads), threads
            log.info("ocr: engine ready in %.2fs (%d threads)", time.monotonic() - started, threads)
        _last_used = time.monotonic()
        _schedule_unload()
        return _engine


def _schedule_unload() -> None:
    global _reaper
    if _reaper is not None:
        _reaper.cancel()
    _reaper = threading.Timer(IDLE_UNLOAD_S + 1, _maybe_unload)
    _reaper.daemon = True
    _reaper.start()


def _maybe_unload() -> None:
    if time.monotonic() - _last_used >= IDLE_UNLOAD_S:
        release()


def release() -> None:
    """Drop the OCR engine and its memory."""
    global _engine
    with _lock:
        if _engine is not None:
            _engine = None
            log.info("ocr: engine released")


def available() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def read(image, region: tuple[float, float, float, float] | None = None) -> list[Word]:
    """Words in a PIL image (optionally only in region = normalized x0, y0, x1, y1)."""
    import numpy as np

    width, height = image.size
    left, top = 0, 0
    if region:
        left, top = int(region[0] * width), int(region[1] * height)
        image = image.crop((left, top, max(left + 1, int(region[2] * width)), max(top + 1, int(region[3] * height))))
    scale = 1.0
    if image.width > MAX_WIDTH:
        scale = MAX_WIDTH / image.width
        image = image.resize((MAX_WIDTH, max(1, round(image.height * scale))))
    pixels = np.array(image.convert("RGB"))
    engine = _get()
    result, _elapsed = abandonable(engine, pixels)
    words: list[Word] = []
    for box, text, score in result or []:
        score = float(score)
        text = str(text).strip()
        if not text or score < MIN_SCORE:
            continue
        xs = [p[0] / scale + left for p in box]
        ys = [p[1] / scale + top for p in box]
        words.append(Word(text, score, min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height))
    words.sort(key=lambda w: (round(w.cy, 2), w.cx))
    return words


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def find(words: list[Word], target: str, near: tuple[float, float] | None = None,
         cutoff: float = 0.72) -> Word | None:
    """The word that best matches target (fuzzy); ties go to the one nearest `near`."""
    want = _norm(target)
    if not want:
        return None
    best, best_score = None, 0.0
    for word in words:
        have = _norm(word.text)
        if not have:
            continue
        if have == want:
            score = 1.0
        elif want in have.split() or (len(want) >= 4 and want in have):
            score = 0.9 - 0.1 * (len(have) - len(want)) / max(len(have), 1)
        else:
            score = difflib.SequenceMatcher(None, want, have).ratio()
        if near is not None:
            score -= 0.15 * min(1.0, abs(word.cx - near[0]) + abs(word.cy - near[1]))
        if score > best_score:
            best, best_score = word, score
    return best if best_score >= cutoff else None


def listing(words: list[Word], limit: int = 80) -> str:
    """Numbered text lines for a language model: [3] Video @ (0.12, 0.30)."""
    lines = []
    for index, word in enumerate(words[:limit]):
        lines.append(f"[{index}] {word.text} @ ({word.cx:.2f}, {word.cy:.2f})")
    return "\n".join(lines)
