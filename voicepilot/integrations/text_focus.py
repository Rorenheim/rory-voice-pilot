"""The text field that has the keyboard focus: what it is, what is in it, and careful edits.

On the desktop the answer comes from the accessibility bus (AT-SPI), asked in a short-lived helper process: its
library may hang or crash with a misbehaving app, and that must not take Rory down. Where nothing answers (most games,
some apps) the focus is "unknown": then only plain typing is allowed, never replacing or deleting.

A password field is never typed into, read or stored.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

from voicepilot.agent.tools import tool

MODES = ("type", "replace", "clear", "delete_word")
UNKNOWN = {"ok": True, "known": False}
MAX_TEXT = 20_000
_before: list[str] = []  # the text before the last edit, for undo; in memory only, never on disk

_HELPER = r'''
import json, sys, time
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A
A.init(); A.set_timeout(400, 400)
end, S, R = time.monotonic() + 1.6, A.StateType, A.Role
def has(o, s):
    try: return o.get_state_set().contains(s)
    except Exception: return False
def kids(o):
    try: n = min(o.get_child_count(), 400)
    except Exception: return
    for i in range(n):
        try: c = o.get_child_at_index(i)
        except Exception: c = None
        if c is not None: yield c
def search(top):
    stack, best = [top], None
    while stack and time.monotonic() < end:
        o = stack.pop()
        if has(o, S.FOCUSED): best = o
        stack.extend(reversed(list(kids(o))))
        if best is not None and (has(best, S.EDITABLE) or best.get_role() in (R.PASSWORD_TEXT, R.TERMINAL)): break
    return best
out = {"ok": True, "known": False}
for app in kids(A.get_desktop(0)):
    for win in kids(app):
        if not has(win, S.ACTIVE): continue
        o = search(win)
        if o is None: continue
        role = o.get_role()
        out = {"ok": True, "known": True, "app": app.get_name() or "", "role": o.get_role_name(),
               "password": role == R.PASSWORD_TEXT, "terminal": role == R.TERMINAL,
               "text_field": role == R.PASSWORD_TEXT or has(o, S.EDITABLE)}
        if out["text_field"] and not out["password"]:
            try: out["text"] = A.Text.get_text(o, 0, min(A.Text.get_character_count(o), 20001))
            except Exception: pass
        break
    if out["known"]: break
print(json.dumps(out))
'''


@tool("text_focused", "input", "Which field has the keyboard focus, and the text in it (never a password).")
def focused() -> dict:
    try:
        out = subprocess.run([sys.executable, "-I", "-c", _HELPER], capture_output=True, text=True, timeout=3.5)
        found = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 and out.stdout.strip() else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        found = {}
    if not found.get("known"):
        return dict(UNKNOWN)
    if found.get("password"):
        found.pop("text", None)
    return found


def _squash(text: str) -> str:
    return "".join(str(text or "").split())


def refuse(field: dict, mode: str) -> dict | None:
    """Why nothing may be typed here, or None."""
    if field.get("password"):
        return {"ok": False, "outcome": "declined", "secret": True,
                "reason": "that is a password field. I don't type, read or keep passwords"}
    if not field.get("known"):
        return None if mode == "type" else {
            "ok": False, "outcome": "declined", "reason": "I can't tell which text field is active here, so I won't delete anything"}
    if field.get("terminal"):
        return None if mode == "type" else {"ok": False, "outcome": "declined", "reason": "I only type in a terminal, I don't edit there"}
    if not field.get("text_field"):
        return {"ok": False, "outcome": "failed", "reason": "no text field is active. Click into one first"}
    if mode != "type" and "text" not in field:
        return {"ok": False, "outcome": "declined", "reason": "I can't read this field, so I won't delete anything in it"}
    return None


def remember(text: str | None) -> None:
    _before.clear()
    if text is not None and len(text) <= MAX_TEXT:
        _before.append(text)


def take_before() -> str | None:
    """The text before the last edit, once."""
    return _before.pop() if _before else None


@tool("text_edit", "input", "Type into the active text field, replace or clear its text, or delete the last word.",
      {"text": {"type": "string"}, "mode": {"type": "string", "enum": list(MODES)}, "submit": {"type": "boolean"}}, [],
      permission="reversible")
def text_edit(text: str = "", mode: str = "type", submit: bool = False) -> dict:
    from voicepilot.integrations import input_tools

    _before.clear()
    mode, text = mode or "type", str(text or "")
    if mode not in MODES:
        return {"ok": False, "error": f"mode must be one of {', '.join(MODES)}"}
    if mode in ("type", "replace") and not text.strip():
        return {"ok": False, "error": "nothing to type"}
    field = focused()
    no = refuse(field, mode)
    if no:
        return no
    old = field.get("text")
    if mode in ("replace", "clear") and old:
        input_tools.keyboard_press("ctrl+a")
        input_tools.keyboard_press("backspace")
    elif mode == "delete_word" and old:
        input_tools.keyboard_press("ctrl+backspace")
    if mode in ("type", "replace"):
        input_tools.keyboard_type(text, submit=False)
    out = {"ok": True, "mode": mode, "submitted": False, **({"typed": text} if mode in ("type", "replace") else {})}
    if old is None:
        out.update(verified=None, note="I couldn't check it: this app doesn't tell me what is in the field.")
    else:
        for _ in range(8):
            time.sleep(0.12)
            now = focused()
            good = _good(mode, old, text, now.get("text"))
            if good:
                break
        out["verified"] = good
        if not good:
            out.update(ok=False, reason="the text in the field is not what it should be now")
        elif not submit:
            remember(old)
    if submit and out["ok"]:
        input_tools.keyboard_press("enter")
        out["submitted"] = True
    return out


def _good(mode: str, old: str, text: str, now: str | None) -> bool:
    if now is None:
        return False
    if mode == "type":
        return _squash(text) in _squash(now) and now != old
    if mode == "replace":
        return _squash(now) == _squash(text)
    if mode == "clear":
        return not _squash(now)
    return len(_squash(now)) < len(_squash(old)) or not _squash(old)
