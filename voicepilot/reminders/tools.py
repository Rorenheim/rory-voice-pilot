"""Reminder tools for the engine (the quick path in reminders.voice handles plain "remind me ...")."""

from __future__ import annotations

from datetime import datetime

from voicepilot.agent.tools import tool
from voicepilot.core import when as when_
from voicepilot.reminders import add, cancel, upcoming


@tool("reminder_set", "notes", "Set a reminder. when = the time as the user said it ('in 20 minutes', "
      "'tomorrow at 9'); text = what to remind about. It is spoken and shown on screen when due, in games too.",
      params={"text": {"type": "string"}, "when": {"type": "string"}}, required=["text", "when"],
      permission="reversible")
def reminder_set(text: str, when: str) -> dict:
    due = when_.parse(when)
    if due is None:
        return {"ok": False, "error": f"I couldn't tell when {when!r} is"}
    found = add(text, due)
    return {"ok": True, **found}


@tool("reminder_list", "notes", "The reminders still to come.")
def reminder_list() -> dict:
    rows = upcoming()
    return {"ok": True, "reminders": [{"text": r["text"], "when": when_.spoken(datetime.fromtimestamp(r["due"]))}
                                      for r in rows[:10]]}


@tool("reminder_cancel", "notes", "Cancel reminders whose text has these words (empty = all upcoming).",
      params={"words": {"type": "string"}}, permission="reversible")
def reminder_cancel(words: str = "") -> dict:
    gone = cancel(words)
    return {"ok": bool(gone), "cancelled": [g["text"] for g in gone]}
