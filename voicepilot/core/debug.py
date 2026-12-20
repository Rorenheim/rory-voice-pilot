"""Debug mode: keep every request's audio, transcript, intent and result for later review.

Files go to ~/.local/share/voice-pilot/debug/: one <id>.wav per spoken request and one line
per request in requests.jsonl. Only the newest _KEEP recordings are kept."""

import glob
import json
import os
import shutil
import threading
import time

from voicepilot.core import config

DIR = os.path.join(config.HOME, ".local", "share", "voice-pilot", "debug")
LOG = os.path.join(DIR, "requests.jsonl")
_KEEP = 300
_lock = threading.Lock()


def enabled() -> bool:
    return bool(config.load()["debug"])


def new_trace(source: str) -> dict:
    return {"id": time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}",
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source, "t0": time.monotonic()}


def keep_audio(trace: dict, wav: str) -> None:
    if not enabled():
        return
    os.makedirs(DIR, exist_ok=True)
    dest = os.path.join(DIR, trace["id"] + ".wav")
    shutil.copyfile(wav, dest)
    trace["wav"] = dest


def record(trace: dict) -> None:
    if not enabled():
        return
    entry = {k: v for k, v in trace.items() if k != "t0"}
    entry["total_s"] = round(time.monotonic() - trace["t0"], 2)
    with _lock:
        os.makedirs(DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        wavs = sorted(glob.glob(os.path.join(DIR, "*.wav")))
        for old in wavs[:-_KEEP]:
            try:
                os.remove(old)
            except OSError:
                pass
