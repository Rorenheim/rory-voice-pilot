"""Request log: one entry per request with its whole thread, always on.

Each entry: trigger, transcript, how it was routed (rule, macro, LLM, ...), the skill and
its fields, every progress stage with timings, and the result. Audio is kept only in debug
mode. Files live in ~/.local/share/voice-pilot/:
  requests.jsonl        newest last, trimmed to _KEEP entries
  debug/<id>.wav        audio, debug mode only (newest _KEEP_AUDIO kept)
"""

import glob
import json
import os
import shutil
import threading
import time

from voicepilot.core import config

DIR = os.path.join(config.HOME, ".local", "share", "voice-pilot")
LOG = os.path.join(DIR, "requests.jsonl")
AUDIO_DIR = os.path.join(DIR, "debug")
LEGACY_LOG = os.path.join(AUDIO_DIR, "requests.jsonl")
_KEEP = 500
_KEEP_AUDIO = 300
_lock = threading.Lock()


def debug_enabled() -> bool:
    return bool(config.load().get("debug"))


def new_trace(source: str) -> dict:
    now = time.time()
    return {
        "id": time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}",
        "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "source": source,
        "t0": time.monotonic(),
    }


def keep_audio(trace: dict, wav: str) -> None:
    if not debug_enabled():
        return
    os.makedirs(AUDIO_DIR, exist_ok=True)
    dest = os.path.join(AUDIO_DIR, trace["id"] + ".wav")
    shutil.copyfile(wav, dest)
    trace["wav"] = dest


def record(trace: dict) -> dict:
    entry = {k: v for k, v in trace.items() if k != "t0"}
    if "t0" in trace:
        entry["total_s"] = round(time.monotonic() - trace["t0"], 2)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with _lock:
        os.makedirs(DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(line)
        _trim()
    return entry


def _trim() -> None:
    try:
        with open(LOG, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return
    if len(lines) > _KEEP + 50:
        tmp = LOG + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.writelines(lines[-_KEEP:])
        os.replace(tmp, LOG)
    wavs = sorted(glob.glob(os.path.join(AUDIO_DIR, "*.wav")))
    for old in wavs[:-_KEEP_AUDIO]:
        try:
            os.remove(old)
        except OSError:
            pass


def _read_all() -> list[dict]:
    rows = []
    for path in (LEGACY_LOG, LOG):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        except OSError:
            continue
    return rows


def _summary(row: dict) -> dict:
    intent = row.get("intent") or {}
    return {
        "id": row.get("id"),
        "time": row.get("time"),
        "source": row.get("source"),
        "text": row.get("text") or row.get("stt_raw") or "",
        "skill": row.get("skill") or intent.get("action") or "",
        "route": row.get("route") or ("rule" if row.get("rules") else ""),
        "ok": bool(row.get("ok")),
        "result": row.get("result") or "",
        "total_s": row.get("total_s"),
    }


def recent(limit: int = 50, offset: int = 0) -> dict:
    """Newest first, as short summaries."""
    rows = _read_all()
    rows.reverse()
    page = rows[offset:offset + max(1, min(int(limit), 200))]
    return {"total": len(rows), "items": [_summary(r) for r in page]}


def get(request_id: str) -> dict | None:
    for row in reversed(_read_all()):
        if row.get("id") == request_id:
            return row
    return None
