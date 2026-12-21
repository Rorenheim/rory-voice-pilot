"""Local reminders: "remind me in 20 minutes to check the oven". They work in games too: when one is due,
Rory says it and shows a card over the screen (the note card) that stays until dismissed."""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime

from voicepilot.agent import store
from voicepilot.core import when as when_

log = logging.getLogger("voicepilot")
_started = False
_lock = threading.Lock()

_ASK = re.compile(r"^\W*(?:please\s+)?(?:remind me|set (?:a |an )?(?:reminder|alarm|timer)|reminder)\b(?P<rest>.*)$",
                  re.I)


def add(text: str, due: datetime) -> dict:
    text = text.strip().rstrip(".") or "Reminder"
    rid = store.execute("INSERT INTO reminders (text, due, created) VALUES (?,?,?)", text, due.timestamp(),
                        store.now())
    return {"id": rid, "text": text, "due": due.timestamp(), "spoken": when_.spoken(due)}


def upcoming() -> list[dict]:
    return store.rows("SELECT * FROM reminders WHERE fired IS NULL ORDER BY due")


def cancel(words: str = "") -> list[dict]:
    want = {w for w in re.findall(r"[a-z0-9]+", (words or "").lower()) if len(w) > 2}
    gone = []
    for row in upcoming():
        have = set(re.findall(r"[a-z0-9]+", row["text"].lower()))
        if not want or want & have:
            store.execute("UPDATE reminders SET fired=?, dismissed=? WHERE id=?", store.now(), store.now(), row["id"])
            gone.append(row)
    return gone


def parse_request(text: str) -> tuple[str, datetime] | None:
    """("check the oven", datetime) from "remind me in 20 minutes to check the oven"."""
    asked = _ASK.match(text or "")
    if not asked:
        return None
    due = when_.parse(text)
    if due is None:
        return None
    rest = asked.group("rest")
    rest = re.sub(r"\b(in\s+\S+(\s+and a half)?\s+(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)|"
                  r"at\s+\d{1,2}(:\d{2})?\s*([ap]\.?m\.?)?|tomorrow|today|tonight|this (morning|afternoon|evening)|"
                  r"(on |next )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)|at noon|at midnight)\b",
                  " ", rest, flags=re.I)
    rest = re.sub(r"^\W*(to|that|about|of)\b", "", rest.strip(), flags=re.I)
    rest = re.sub(r"\s+", " ", rest).strip(" ,.")
    return (rest or "Reminder"), due


def _fire(row: dict) -> None:
    store.execute("UPDATE reminders SET fired=? WHERE id=?", store.now(), row["id"])
    log.info("reminder due: %s", row["text"])
    try:
        from voicepilot.hud import client

        client.show_note("Reminder", row["text"])
        from voicepilot import notes

        notes._shown["id"] = 0  # the card counts as shown: "hide note", "dismiss" and the talk button close it
    except Exception:  # noqa: BLE001
        log.exception("reminder card failed")
    try:
        from voicepilot.core import events

        events.emit("info", f"Reminder: {row['text']}")
    except Exception:  # noqa: BLE001
        pass
    try:
        from voicepilot.voice import tts

        if tts.enabled():
            tts.speak(f"Reminder: {row['text']}")
    except Exception:  # noqa: BLE001
        log.exception("reminder speech failed")


def _loop() -> None:
    while True:
        try:
            now = time.time()
            for row in store.rows("SELECT * FROM reminders WHERE fired IS NULL AND due <= ? ORDER BY due", now):
                if now - row["due"] > 6 * 3600:
                    store.execute("UPDATE reminders SET fired=? WHERE id=?", store.now(), row["id"])  # stale
                    continue
                _fire(row)
        except Exception:  # noqa: BLE001 - the timer must keep running
            log.exception("reminder loop")
        time.sleep(5)


def start() -> None:
    """Start the reminder timer once per process (the daemon calls this)."""
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, daemon=True, name="reminders").start()
