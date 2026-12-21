"""First run: "set yourself up". A read-only scan of the PC (discovery.scan.initialize) and a short
interview, by voice or in the panel. Answers become user_preferences (source "onboarding"); the scan's
results are environment_facts. profile() is the short "who and what" every plan sees, so nothing about a
particular PC or person is hardcoded in prompts."""

from __future__ import annotations

import re

import json
import logging
import threading

from voicepilot.agent import store

log = logging.getLogger("voicepilot")
_state = {"active": False, "index": 0}
_lock = threading.Lock()


def _fact(key: str, default=None):
    row = store.row("SELECT value FROM environment_facts WHERE key=?", key)
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except (TypeError, ValueError):
        return row["value"]


def questions() -> list[dict]:
    browser = _fact("default_browser") or "your browser"
    outputs = _fact("audio_outputs") or []
    return [
        {"key": "name", "ask": "What should I call you?"},
        {"key": "use", "ask": "What do you mostly use this PC for? Gaming, movies, work, or a bit of everything?"},
        {"key": "browser", "ask": f"Should I use {str(browser).replace('-', ' ')} for the web? Say yes, or name another."},
        {"key": "google", "ask": "Do you use Gmail and Google Calendar? Yes or no."},
        {"key": "game_audio", "ask": "Where should game sound play by default?"
         + (f" For example {', '.join(outputs[:3])}." if outputs else "")},
        {"key": "chat_games", "ask": "Which games do you type in chat in? Say none to skip."},
    ]


def answers() -> dict:
    rows = store.rows("SELECT key, value FROM user_preferences WHERE scope='profile' AND enabled=1")
    return {r["key"]: r["value"] for r in rows}


def save(key: str, value: str) -> None:
    value = (value or "").strip()
    if not value or value.lower() in ("skip", "pass", "none", "no idea", "don't know", "i don't know"):
        return
    store.execute("DELETE FROM user_preferences WHERE scope='profile' AND key=?", key)
    from voicepilot import memory

    memory.add_preference("profile", key, value, source="onboarding")
    if key == "browser" and value.lower() not in ("yes", "yeah", "sure", "ok", "okay"):
        store.execute("INSERT OR REPLACE INTO environment_facts(key, value, source, updated) VALUES (?,?,?,?)",
                      "preferred_browser", json.dumps(value), "onboarding", store.now())


def profile() -> dict:
    """Who the user is and what this PC has, short enough for every prompt."""
    got = answers()
    out = {k: v for k, v in got.items() if k in ("name", "use", "browser", "game_audio")}
    for key in ("os_flavor", "default_browser", "messengers"):
        value = _fact(key)
        if value:
            out[key] = value
    return out


# ---------------------------------------------------------------- the voice interview

def active() -> bool:
    return _state["active"]


def short_gpu(raw) -> str:
    """"Advanced Micro Devices… Navi 31 [Radeon RX 7900 XT/7900 XTX/…] (rev c8), … [Radeon 610M]" -> "Radeon RX 7900 XT"."""
    names = []
    for part in re.split(r",\s*(?=Advanced|NVIDIA|Intel)", str(raw or "")):
        models = re.findall(r"\[([^\]]+)\]", part)
        model = models[-1] if models else part
        name = model.split("/")[0].strip()
        if "/" in model:  # a family ("7900 XT/7900 XTX/7900 GRE"): don't guess which one
            name = re.sub(r"\s+(XTX?|GRE|Ti|SUPER|M)$", "", name)
        if name and not re.search(r"\b(\d{3}M|UHD|Iris|Vega \d+ Mobile|Graphics)$", name):
            names.append(name)  # skip the integrated GPU when there is a real one
    return names[0] if names else "your GPU"


def start() -> str:
    from voicepilot.discovery import scan

    summary = scan.initialize()
    with _lock:
        _state.update(active=True, index=0)
    games = summary.get("games")
    found = (f"I looked around: {short_gpu(summary.get('gpu'))}, {summary.get('distro', 'Linux')}, "
             f"{games if isinstance(games, int) else len(games or [])} games. ")
    return found + "A few quick questions; say skip to skip any. " + questions()[0]["ask"]


def answer(text: str) -> str:
    """Save the answer to the current question and ask the next one."""
    qs = questions()
    with _lock:
        index = _state["index"]
        if index >= len(qs):
            _state["active"] = False
            return "We're done."
        if text.strip().lower() in ("stop", "cancel", "enough", "that's enough", "later"):
            _state["active"] = False
            return "Okay, we can finish later. Say set yourself up to continue."
        save(qs[index]["key"], text)
        index += 1
        _state["index"] = index
        if index >= len(qs):
            _state["active"] = False
    if index >= len(qs):
        name = answers().get("name")
        return f"Thanks{', ' + name if name else ''}. I'm set up. Ask me what I can do any time."
    return qs[index]["ask"]


def knows() -> dict:
    """Everything Rory knows about the user and this PC, for the panel's "What Rory knows" page."""
    facts = {r["key"]: r["value"] for r in store.rows("SELECT key, value FROM environment_facts")}
    prefs = store.rows("SELECT id, scope, key, value, source, enabled FROM user_preferences ORDER BY scope, key")
    return {"facts": facts, "preferences": prefs, "profile": profile()}
