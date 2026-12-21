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
_DECLINED = re.compile(r"\b(declined|you said no|not authori[sz]ed|did not authori[sz]e)\b", re.I)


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


def _declined(task_id) -> bool:
    if not task_id:
        return False
    from voicepilot.agent import store

    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='approval'", int(task_id)):
        if not store.loads(row["data"], {}).get("yes"):
            return True
    return False


def should_climb(request: str, reply: str, task_id) -> bool:
    if _DECLINED.search(reply or "") or _declined(task_id):
        return False
    if re.match(r"^\W*(what|who|which|how many|is|are|does|do|did|when|where)\b", request or "", re.I) and \
            not re.search(r"\bhow (do|can) i\b", request or "", re.I):
        return False  # a question that wasn't answered is answered honestly, not explored on screen
    return bool(config.load().get("unknown_ladder", True))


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


def climb(request: str, task_id, token, progress) -> tuple[bool, str] | None:
    """Rungs 3-6 after the engine could not do it. None = leave the engine's reply as it is."""
    started = time.monotonic()
    budget = float(config.load().get("ladder_s") or 60)
    tried = _tried(task_id)

    def stage(text: str) -> None:
        if progress is not None:
            progress.stage("thinking", text)

    from voicepilot.skills import agent, games, research
    from voicepilot.skills.common import use_gpu

    stage("Trying: looking it up…")
    try:
        found = research.how_to(request)
    except Exception:  # noqa: BLE001 - no internet is a normal case
        log.exception("ladder: research failed")
        found = {"steps": [], "summary": "", "doable": True}
    token.check()
    if found.get("steps") and not found.get("doable"):
        # Terminal commands, purchases, account changes: tell the steps, never click them.
        log_gap(request, tried + ["web how-to (told, not done)"], "told", task_id)
        return True, found.get("summary") or "; ".join(found["steps"])
    remaining = budget - (time.monotonic() - started)
    if remaining > 10:
        stage("Trying: working it out on screen…")
        hints = ""
        if found.get("steps"):
            hints = "Steps found on the web (menus may differ):\n" + "\n".join(f"- {s}" for s in found["steps"])
        running = games.running()
        try:
            ok, message = agent.run(request, running[0] if running else None, use_gpu(), hints=hints,
                                    researched=bool(found.get("steps")))
        except Exception as error:  # noqa: BLE001
            ok, message = False, f"{type(error).__name__}: {error}"
        token.check()
        tried.append("following it on screen" + (" with steps from the web" if hints else ""))
        if ok:
            from voicepilot.agent import verify

            seen = verify.on_screen(request)
            if seen.get("achieved") is not False:
                return True, message
            ok, message = False, f"the screen still doesn't show it ({seen.get('why') or 'not done'})"
        why = message
    else:
        tried.append("web search")
        why = ""
    log_gap(request, tried, "failed", task_id)
    reason = limitation(task_id) or _short(why)
    did = _plain(tried)
    head = f"I couldn't do that: {reason}." if reason else "I couldn't do that."
    return False, (f"{head} I tried {did}. Say \"show me once\" and do it yourself while I watch, "
                   "or tell me the steps, and I'll remember how.")


def _short(text: str) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().rstrip(".")
    return text[:160] if text and not re.match(r"^(ok|done|false|none)$", text, re.I) else ""


def limitation(task_id) -> str:
    """The most specific reason a tool gave for not doing it (unsupported, not found, refused)."""
    if not task_id:
        return ""
    from voicepilot.agent import store

    reasons = []
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool' ORDER BY id", task_id):
        data = store.loads(row["data"], {})
        result = data.get("result") or {}
        if result.get("ok") is False or result.get("unsupported") or result.get("verified") is False:
            for key in ("reason", "error", "why", "message", "note"):
                text = _short(result.get(key))
                if text and "Traceback" not in text:
                    reasons.append(text)
                    break
    return reasons[-1] if reasons else ""


def _plain(tried: list[str]) -> str:
    words = []
    for name in tried[-4:]:
        words.append(name.replace("do_", "").replace("steam_", "Steam ").replace("_", " "))
    if not words:
        return "looking it up"
    return ", ".join(words[:-1]) + (" and " if len(words) > 1 else "") + words[-1]
