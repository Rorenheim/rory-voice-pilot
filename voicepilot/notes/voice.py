"""Note and help commands answered without the LLM: dictation is kept word for word.

handle(text) returns the spoken reply, or None when the text is not one of these commands.
"""

from __future__ import annotations

import re

from voicepilot import notes

_SEP = r"\s*(?:[:,;\-–—]|\bthat\b|\bsaying\b|\bsays\b)\s*"
_TAKE = re.compile(
    r"^\W*(?:please\s+)?(?:(?:take|make|create|write|start|add)\s+(?:a\s+|another\s+)?(?:new\s+)?note"
    r"(?:\s+(?:for|about|in)\s+(?P<scope>[\w' ]{2,40}?))?" + _SEP + r"|note" + _SEP +
    r"|(?:write|jot)\s+(?:this\s+)?down" + r"(?:\s*[:,;\-–—]\s*|\s+)" + r")(?P<body>\S.*)$", re.I | re.S)
_APPEND = re.compile(r"^\W*(?:please\s+)?(?:add|append|put)\s+(?P<text>.+?)\s+(?:to|in|into|on)\s+(?:my|the)\s+"
                     r"(?P<title>.*?)\s*notes?\W*$", re.I | re.S)
_SHOW = re.compile(r"^\W*(?:please\s+)?(?:show|open|display|bring up|pull up|put up|read)\s+(?:me\s+)?"
                   r"(?:(?:my|the)\s+)?(?:(?P<title1>.*?)\s+notes?|notes?\s+(?:about|for|called|named|on)\s+"
                   r"(?P<title2>.+?)|note)\W*$", re.I)
_HIDE = re.compile(r"^\W*(?:please\s+)?(?:hide|close|dismiss|remove|clear|get rid of|take down|put away)\s+"
                   r"(?:the\s+|my\s+|this\s+|that\s+)?(?:\w+\s+)?note(?:\s+card)?\W*$|"
                   r"^\W*(?:please\s+)?take\s+(?:the\s+|my\s+|this\s+|that\s+)?(?:\w+\s+)?note\s+(?:off|away|down)\b.*$", re.I)
_PAGE = re.compile(r"^\W*(?P<dir>next|previous|prev|last|back)\s+page\W*$", re.I)
_LIST = re.compile(r"^\W*(?:please\s+|can you\s+|could you\s+)*(?:list|show|read|check|open|display|see|find)\s+(?:me\s+)?(?:all\s+)?(?:of\s+)?"
                   r"(?:(?:my|the)\s+)?(?:existing\s+|saved\s+)?notes(?:\s+on (?:the )?screen)?\W*$|"
                   r"^\W*(?:what(?:'s| is| are)?(?: in)? (?:my )?notes(?: do i have)?|do i have (?:any )?notes|which notes do i have)\W*$", re.I)


_REMINDERS = re.compile(r"^\W*(what(?:'s| is| are)? (are )?my reminders|what reminders (do )?i have|"
                        r"(list|show|read) (me )?(my |all )?reminders|(do i have )?any reminders|my reminders|"
                        r"cancel (my |the |all )?([\w'-]+ ){0,3}reminders?\b.*)\W*$", re.I)
_DISMISS = re.compile(r"^\W*(dismiss|got it|ok(ay)? got it|close (the )?reminder|hide (the )?reminder)\W*$", re.I)


_SETUP = re.compile(r"^\W*(?:please\s+)?(set (yourself|rory|it) up|set up rory|run (the )?setup|onboarding|"
                    r"get to know me|let'?s get set up)\W*$", re.I)


def _reminder(text: str) -> str | None:
    from datetime import datetime

    from voicepilot import reminders
    from voicepilot.core import when

    if _DISMISS.search(text):
        notes.hide()
        return "Okay."
    from voicepilot.integrations import display

    if display._KEEP.search(text) and display.keep():
        return "Kept."
    if display._UNDO.search(text) and display._pending.get("undo") and display.revert():
        return "Switched back."
    asked = reminders.parse_request(text)
    if asked is not None:
        what, due = asked
        found = reminders.add(what, due)
        return f"I'll remind you {found['spoken']}: {found['text']}."
    m = _REMINDERS.search(text)
    if not m:
        return None
    if text.strip().lower().startswith("cancel"):
        words = re.sub(r"^\W*cancel (my |the |all )?(([\w'-]+ ){0,3})reminders?\W*(about|to|for)?", r"\2", text,
                       flags=re.I)
        gone = reminders.cancel(words)
        return f"Cancelled {len(gone)} reminder{'s' if len(gone) != 1 else ''}." if gone else "No reminder like that."
    rows = reminders.upcoming()
    if not rows:
        return "No reminders."
    return "; ".join(f"{r['text']} {when.spoken(datetime.fromtimestamp(r['due']))}" for r in rows[:5]) + "."


def matches(text: str) -> bool:
    from voicepilot.agent import help as assistant_help

    text = text or ""
    from voicepilot import reminders

    from voicepilot.discovery import onboarding

    if onboarding.active() or _SETUP.search(text):
        return True
    if reminders.parse_request(text) is not None or _REMINDERS.search(text) or _DISMISS.search(text):
        return True
    from voicepilot.integrations import display

    if (display._KEEP.search(text) or display._UNDO.search(text)) and display._pending.get("timer"):
        return True
    return bool(assistant_help.is_help(text) or _TAKE.search(text) or _APPEND.search(text) or _LIST.search(text)
                or _SHOW.search(text) or _HIDE.search(text) or (_PAGE.search(text) and notes.shown() is not None))


def _scope_now() -> str:
    try:
        from voicepilot.skills import games

        running = games.running()
        return running[0]["name"] if running else "global"
    except Exception:  # noqa: BLE001
        return "global"


def handle(text: str) -> str | None:
    from voicepilot.agent import help as assistant_help

    text = (text or "").strip()
    from voicepilot.discovery import onboarding

    if _SETUP.search(text):
        return onboarding.start()
    if onboarding.active():
        return onboarding.answer(text)
    if assistant_help.is_help(text):
        return assistant_help.answer(text)
    reply = _reminder(text)
    if reply is not None:
        return reply
    m = _PAGE.search(text)
    if m and notes.shown() is not None:
        notes.page(1 if m.group("dir").lower() == "next" else -1)
        return "Next page." if m.group("dir").lower() == "next" else "Previous page."
    if _HIDE.search(text):
        return "Note hidden." if notes.hide() else "No note is on screen."
    if _LIST.search(text):
        found = notes.show_list()
        if not found:
            return "You have no notes yet. Say “take a note” and what to write."
        titles = [n["title"] for n in found[:6]]
        return f"You have {len(found)} note{'s' if len(found) != 1 else ''}: " + "; ".join(titles) + "."
    m = _APPEND.search(text)
    if m:
        note = notes.find(m.group("title"))
        if note is None:
            return f"I couldn't find a {m.group('title').strip()} note."
        notes.append(note["id"], m.group("text").strip())
        return f"Added to {note['title']}."
    m = _TAKE.search(text)
    if m:
        body = m.group("body").strip()
        scope = (m.group("scope") or "").strip() or _scope_now()
        if scope != "global":
            from voicepilot.integrations import steam

            game = steam.find_game(scope)
            scope = game["name"] if game else scope.title()
        if scope != "global":
            existing = next((n for n in notes.all_notes() if n["title"].lower() == f"{scope} note".lower()), None)
            if existing:  # one running note per game
                notes.append(existing["id"], body)
                return f"Added to {existing['title']}."
        note = notes.create("", body, scope)
        return f"Saved: {note['title']}."
    m = _SHOW.search(text)
    if m:
        title = (m.group("title1") or m.group("title2") or "").strip()
        note = notes.find(title)
        if note is None:
            return "You have no notes yet." if not title else f"I couldn't find a note about {title}."
        notes.show(note["id"])
        return f"Showing {note['title']}. Say “hide note” to close it."
    return None
