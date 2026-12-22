"""Gmail and Google Calendar on the web, in the user's own browser and sign-in (no Google API account).

Compose and new events use Google's URL templates, so one call fills the form; sending or saving is a
separate [sensitive] tool the user approves after hearing exactly what will go out. Reading the inbox or
the day uses the screen (screen_observe's OCR), so it reads what the user would see.
"""

from __future__ import annotations

import re
import time
import urllib.parse
from datetime import timedelta

from voicepilot.agent.tools import tool
from voicepilot.core import when as when_
from voicepilot.integrations import input_tools

GMAIL = "https://mail.google.com/mail/u/0/"
CALENDAR = "https://calendar.google.com/calendar/u/0/r"


def _wait_title(words: tuple[str, ...], seconds: float = 8.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        win = input_tools.focused_window() or {}
        title = (win.get("caption") or "").lower()
        if any(w in title for w in words):
            return True
        time.sleep(0.4)
    return False


def _read_screen(limit: int = 1500) -> str:
    seen = input_tools.screen_observe()
    return str(seen.get("screen_text") or "")[:limit]


@tool("gmail_open", "desktop", "Open Gmail in the browser: the inbox, or a search (query = Gmail search words "
      "like 'from:anna' or 'is:unread'). Returns the text on screen so you can tell the user what is there.",
      params={"query": {"type": "string"}}, permission="read")
def gmail_open(query: str = "") -> dict:
    url = GMAIL + ("#search/" + urllib.parse.quote(query) if query else "#inbox")
    opened = input_tools.go_to(url)
    loaded = _wait_title(("gmail", "inbox", "search results"))
    time.sleep(1.0)
    text = _read_screen() if loaded else ""
    return {"ok": bool(opened.get("ok")), "loaded": loaded, "url": url,
            "messages": mail_rows(text),
            "say": "Tell the user the first few senders and subjects from messages, briefly.",
            "screen_text": text or "(the page did not load; maybe not signed in)"}


_ROW_END = re.compile(r"\s+(\d{1,2}:\d{2}( ?[ap]m)?|\d{3,4}|[A-Z][a-z]{2} \d{1,2}|\d{1,2}\.\d{1,2}\.)\s*$")


def mail_rows(text: str, limit: int = 6) -> list[str]:
    """Inbox rows from the OCR text: Gmail draws a star before each sender, the time ends the row."""
    rows = []
    for line in (text or "").splitlines():
        if "☆" not in line:
            continue
        row = line.split("☆", 1)[1].strip(" -·|")
        row = _ROW_END.sub("", row).strip()
        if len(row) > 8:
            rows.append(row[:140])
        if len(rows) >= limit:
            break
    return rows


@tool("gmail_compose", "desktop", "Start an email in Gmail with the recipient, subject and body filled in "
      "(nothing is sent). to = an email address, or a contact's name to pick from Gmail's suggestions.",
      params={"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}},
      required=["to"], permission="reversible")
def gmail_compose(to: str, subject: str = "", body: str = "") -> dict:
    params = {"view": "cm", "fs": "1", "su": subject or "", "body": body or ""}
    by_name = "@" not in (to or "")
    if not by_name:
        params["to"] = to
    url = GMAIL + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    opened = input_tools.go_to(url)
    loaded = _wait_title(("compose", "gmail", "new message"))
    if by_name and loaded and to:
        time.sleep(1.5)  # the To field has focus in a fresh compose window
        from voicepilot.skills import common

        common.type_text(to)
        time.sleep(1.2)
        input_tools._press("enter")  # take Gmail's first suggestion
    return {"ok": bool(opened.get("ok")) and loaded, "to": to, "subject": subject, "body": body,
            "picked_from_suggestions": by_name, "note": "Draft is open; nothing sent. gmail_send sends it."}


@tool("gmail_send", "desktop", "Send the email that is open in Gmail's compose window (Ctrl+Enter).",
      params={"to": {"type": "string"}, "subject": {"type": "string"}}, permission="sensitive")
def gmail_send(to: str = "", subject: str = "") -> dict:
    win = input_tools.focused_window() or {}
    title = (win.get("caption") or "").lower()
    if "gmail" not in title and "compose" not in title and "message" not in title:
        return {"ok": False, "error": "Gmail's compose window is not in front; nothing was sent"}
    input_tools._press("ctrl+enter")
    time.sleep(2.0)
    seen = _read_screen(600).lower()
    sent = "message sent" in seen or "sent" in seen
    return {"ok": True, "verified": sent, "screen": seen[:200]}


@tool("calendar_open", "desktop", "Open Google Calendar in the browser on a view: day, week, month or "
      "agenda. Returns the text on screen (the events) so you can read them to the user.",
      params={"view": {"type": "string", "enum": ["day", "week", "month", "agenda"]}}, permission="read",
     traits=("opens", "shows"))
def calendar_open(view: str = "day") -> dict:
    url = f"{CALENDAR}/{view if view in ('day', 'week', 'month', 'agenda') else 'day'}"
    opened = input_tools.go_to(url)
    loaded = _wait_title(("calendar",))
    time.sleep(1.2)
    return {"ok": bool(opened.get("ok")), "loaded": loaded,
            "screen_text": _read_screen() if loaded else "(the page did not load; maybe not signed in)"}


def _stamp(moment) -> str:
    return moment.strftime("%Y%m%dT%H%M%S")


@tool("calendar_create", "desktop", "Fill in a new Google Calendar event (title, start as said: 'tomorrow at "
      "3', duration in minutes, guests' emails, details) and save it.",
      params={"title": {"type": "string"}, "start": {"type": "string"}, "minutes": {"type": "integer"},
              "guests": {"type": "string"}, "details": {"type": "string"}},
      required=["title", "start"], permission="sensitive")
def calendar_create(title: str, start: str, minutes: int = 30, guests: str = "", details: str = "") -> dict:
    begin = when_.parse(start)
    if begin is None:
        return {"ok": False, "error": f"I couldn't tell when {start!r} is"}
    end = begin + timedelta(minutes=int(minutes or 30))
    params = {"action": "TEMPLATE", "text": title, "dates": f"{_stamp(begin)}/{_stamp(end)}", "details": details or ""}
    if guests:
        params["add"] = guests
    url = "https://calendar.google.com/calendar/render?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    opened = input_tools.go_to(url)
    loaded = _wait_title(("calendar",))
    if not loaded:
        return {"ok": False, "error": "Google Calendar didn't load (maybe not signed in)"}
    time.sleep(2.0)
    saved = click_word("Save")
    time.sleep(1.5)
    return {"ok": bool(opened.get("ok")) and saved, "verified": saved, "title": title,
            "when": when_.spoken(begin), "minutes": int(minutes or 30)}


def click_word(label: str) -> bool:
    """Find a word on screen with OCR and click its middle."""
    import os

    from PIL import Image

    from voicepilot.control.uinput import devices
    from voicepilot.core import config
    from voicepilot.perceive import ocr, screen

    if not ocr.available():
        return False
    path = os.path.join(config.RUNTIME_DIR, "rory-click.png")
    try:
        screen.save(path)
        with Image.open(path) as image:
            words = ocr.read(image)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    hits = ocr.find(words, label)
    if not hits:
        return False
    word = hits[0] if isinstance(hits, list) else hits
    devices.click(word.cx, word.cy)
    return True
