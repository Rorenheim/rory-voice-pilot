"""What Rory does when it has no tool for a request: a fixed ladder instead of giving up or repeating.

1. Understand: the conversation thread already rewrote follow-ups (agent/conversation.py).
2. Capability lookup: tools, the capability index and learned procedures (the engine's first try).
3. Known place + 4. Research: look up how on the web, then follow it on screen (observe, act, verify).
5. Stop honestly: say what was tried and how the user can teach it ("show me once" / "tell me how").
6. Gap log: every request that ends here is saved (capability_gaps) for the panel and for new tools.

Each rung shows on the pill and in the task trace; the whole ladder is capped at ladder_s seconds.
"""

from __future__ import annotations

import json
import logging
import re
import time

from voicepilot.core import config

log = logging.getLogger("voicepilot")

# Failures the ladder must not "fix" by trying harder: the user said no, or it was a plain question.


def _tried(task_id) -> list[str]:
    if not task_id:
        return []
    from voicepilot.agent import store

    out = []
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", int(task_id)):
        data = store.loads(row["data"], {})
        name = str(data.get("tool") or "")
        if name and name not in out and not (data.get("result") or {}).get("repeat"):
            out.append(name)
    return out


def log_gap(request: str, tried: list[str], outcome: str, task_id=None) -> None:
    from voicepilot.agent import store

    app = ""
    try:
        from voicepilot.integrations import input_tools

        win = input_tools.focused_window()
        app = (win or {}).get("cls") or ""
    except Exception:  # noqa: BLE001
        pass
    store.execute("INSERT INTO capability_gaps (request, tried, app, outcome, task_id, created) VALUES (?,?,?,?,?,?)",
                  request, json.dumps(tried), app, outcome, task_id, store.now())


def gaps(limit: int = 50) -> list[dict]:
    from voicepilot.agent import store

    rows = store.rows("SELECT * FROM capability_gaps ORDER BY id DESC LIMIT ?", int(limit))
    return [{**r, "tried": store.loads(r.get("tried"), [])} for r in rows]


