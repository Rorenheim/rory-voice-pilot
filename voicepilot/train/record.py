"""With RORY_RECORD=<file.jsonl>, every agent model call is appended there: the exact request body
(messages, tool specs, JSON schema) and the model's answer. build.py turns passing runs into training rows,
so training sees exactly the prompts Rory sends at run time.
"""

from __future__ import annotations

import json
import os
import threading
import time

_lock = threading.Lock()


def path() -> str:
    return os.environ.get("RORY_RECORD", "")


def write(body: dict, message: dict) -> None:
    target = path()
    if not target:
        return
    row = {"t": time.time(), "model": body.get("model"), "messages": body.get("messages"),
           "tools": body.get("tools"), "format": body.get("format"),
           "answer": {"content": message.get("content") or "", "tool_calls": message.get("tool_calls") or []}}
    with _lock, open(target, "a", encoding="utf-8") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
