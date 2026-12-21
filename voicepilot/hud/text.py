"""The pill's one short line: what Rory is doing, in a few plain words.

The full reply is spoken and kept in the request log; the pill only says enough to show
that Rory is working and on which step."""

from __future__ import annotations

import re

LIMIT = 56  # characters on the pill line

_TOOL = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")          # snake_case tool names
_PARENS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_QUOTED = re.compile(r"\s*[“\"‘][^”\"’]{0,120}[”\"’]")
_SUFFIX = re.compile(r"\s+[—–-]\s+.*$")
_PREFIX = re.compile(r"^\s*(?:fix|step\s*\d+|then|and then|next|finally|first)\s*[:,.-]?\s+", re.I)
_CLAUSE = re.compile(r"\s*(?:[,;:.]\s|\s(?:and|then|so|because|which|while|until)\s)", re.I)
_DANGLING = re.compile(r"(?:\s+(?:a|an|the|to|in|on|of|for|with|and|or|at|by|from|into|as|that|then|is|its|your|my))+$",
                       re.I)
_SPACES = re.compile(r"\s+")

_ING = {
    "open": "Opening", "close": "Closing", "go": "Going", "set": "Setting", "turn": "Turning",
    "find": "Finding", "search": "Searching", "type": "Typing", "send": "Sending",
    "check": "Checking", "switch": "Switching", "start": "Starting", "launch": "Launching",
    "change": "Changing", "mute": "Muting", "unmute": "Unmuting", "verify": "Verifying",
    "show": "Showing", "hide": "Hiding", "take": "Taking", "install": "Installing",
    "uninstall": "Uninstalling", "restart": "Restarting", "press": "Pressing", "click": "Clicking",
    "select": "Selecting", "navigate": "Going", "read": "Reading", "look": "Looking",
    "save": "Saving", "add": "Adding", "remove": "Removing", "enable": "Turning on",
    "disable": "Turning off", "increase": "Raising", "decrease": "Lowering", "raise": "Raising",
    "lower": "Lowering", "join": "Joining", "play": "Playing", "pause": "Pausing",
    "resume": "Resuming", "update": "Updating", "fix": "Fixing", "inspect": "Checking",
    "diagnose": "Checking", "apply": "Applying", "write": "Writing", "copy": "Copying",
    "move": "Moving", "minimize": "Minimizing", "maximize": "Maximizing", "focus": "Switching to",
    "scroll": "Scrolling", "list": "Listing", "get": "Getting", "run": "Running",
    "stop": "Stopping", "confirm": "Confirming", "ask": "Asking", "wait": "Waiting",
    "download": "Downloading", "connect": "Connecting", "disconnect": "Disconnecting",
    "capture": "Capturing", "browse": "Browsing", "visit": "Opening", "create": "Creating",
    "delete": "Deleting", "edit": "Editing", "rename": "Renaming", "answer": "Answering",
    "tell": "Telling", "describe": "Describing", "remember": "Remembering", "make": "Making",
    "enter": "Entering", "return": "Going back", "exit": "Leaving", "leave": "Leaving",
}

FIXED = {
    "listening": "Listening", "transcribing": "Hearing you", "speaking": "Answering",
    "failed": "Couldn't do that",
}


def clean(text: str) -> str:
    text = _SPACES.sub(" ", str(text or "")).strip()
    text = _SUFFIX.sub("", text)
    text = _PARENS.sub("", text)
    text = _QUOTED.sub("", text)
    text = _TOOL.sub("", text)
    text = _PREFIX.sub("", text)
    text = _SPACES.sub(" ", text).strip(" .,:;-")
    return text[:1].upper() + text[1:] if text else ""


def _ing(text: str) -> str:
    first, _, rest = text.partition(" ")
    verb = _ING.get(first.lower())
    return f"{verb} {rest}".strip() if verb else text


def cut(text: str, limit: int = LIMIT, clause: bool = False) -> str:
    """Shorten to whole words. `clause` may drop the later parts of a long instruction, so
    what is left still reads as a finished phrase."""
    if len(text) <= limit:
        return text
    if clause:
        ends = [m.start() for m in _CLAUSE.finditer(text) if 12 <= m.start() <= limit]
        if ends:
            return text[: ends[-1]]
    head = text[: limit - 1]
    if " " in head:
        head = _DANGLING.sub("", head[: head.rfind(" ")])
    return head.rstrip(" ,.;:-") + "…"


def short(stage: str, title: str = "", detail: str = "", step_text: str = "") -> str:
    """One line of at most LIMIT characters for the pill."""
    if stage in FIXED:
        return FIXED[stage]
    if stage == "done":
        words = clean(detail).split()
        return " ".join(words) if words and len(words) <= 5 else "Done"
    if stage == "waiting":
        return cut(clean(detail) or "Waiting for you")
    if stage == "thinking":
        said = clean(detail)
        return said if said and len(said) <= LIMIT else "Thinking"
    # acting / looking: the plan step's own words first, then what the tool is doing
    for source in (step_text, detail):
        said = clean(source)
        if said:
            return cut(_ing(said), clause=True)
    return "Looking" if stage == "looking" else "Working"
