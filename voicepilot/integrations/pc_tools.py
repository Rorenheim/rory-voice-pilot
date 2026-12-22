"""This PC's own actions as typed tools: apps, windows, Discord, messages, the running game, the screen, volume.

The capabilities (voicepilot/capabilities) decide which of these runs; none of them plans or picks another way.
The three that need eyes hand one goal to the screen agent (skills/agent.py), the only code that looks and clicks.
"""

from __future__ import annotations

import re

from voicepilot.agent.tools import Tool, add
from voicepilot.core import outcome

S = {"type": "string"}


def tool(name: str, domain: str, description: str, params: dict | None = None, required: tuple = (),
         permission: str = "reversible"):
    def register(fn):
        add(Tool(name, domain, description, fn, params or {}, list(required), permission))
        return fn
    return register


def _said(result: tuple[bool, str]) -> dict:
    """The (ok, message) of the skills as a tool result."""
    ok, message = result
    return {"ok": True, "message": message} if ok else outcome.failed(message or "it did not work")


# ---- apps and windows

@tool("app_start", "apps", "Start a desktop app, the browser, or a website said by name.", {"name": S}, ("name",))
def app_start(name):
    from voicepilot.control import session
    from voicepilot.skills import desktop, web

    if web.BROWSER_WORDS.match(web.site_name(name)) and (session.session() == "gamescope" or desktop.resolve_app(name) is None):
        return _said(web.open_browser())
    if desktop.resolve_app(name) is None and web.looks_like_site(name):
        return _said(web.open_site(name))  # not an installed app: "open LinkedIn"
    return _said(desktop.open_app(name))


@tool("window_action", "apps", "Minimize, maximize, restore, focus or close a window (name empty = every window).",
      {"action": {"type": "string", "enum": ["minimize", "maximize", "restore", "focus", "close"]}, "name": S},
      ("action",))
def window_action(action, name=""):
    from voicepilot.skills import desktop

    return _said(desktop.window_action(action, name))


# ---- Discord voice and messages

@tool("discord_voice", "apps", "Discord voice: join a room, leave it, mute, unmute, deafen, undeafen.",
      {"action": {"type": "string", "enum": ["join", "leave", "mute", "unmute", "deafen", "undeafen"]}, "room": S},
      ("action",))
def discord_voice(action, room=""):
    from voicepilot.skills import discordctl

    return _said(discordctl.voice(action, room))


@tool("message_compose", "apps", "Write a message to someone in a messenger without sending it.",
      {"app": S, "contact": S, "text": S}, ("app", "contact", "text"))
def message_compose(app, contact, text):
    from voicepilot.skills import messengers

    return _said(messengers.draft(app, contact, text))


# ---- the running game

@tool("game_close_current", "games", "Close the game that is running now.")
def game_close_current():
    from voicepilot.skills import games

    now = games.running()
    if not now:
        return outcome.declined("no game is running")
    name = now[0]["name"]
    if not games.close(now[0]["pid"]):
        return outcome.unverified(f"{name} did not close")
    return {"ok": True, "message": f"Closed {name}."}


@tool("game_facts", "games", "Facts about a game from the web: ProtonDB, how long to beat, patch notes.",
      {"game": S, "question": S}, (), "read")
def game_facts(game="", question=""):
    from voicepilot.skills import answers, common, games

    said = common.said_game(game)
    now = games.running()
    found = common.resolve_game(said) if said else (now[0] if now else None)
    return _said(answers.game_fact(question, (found or {}).get("name") or said))


@tool("game_change", "games", "Change something in a game's own menus (settings, key bindings) by looking at the game.",
      {"goal": S, "game": S}, ("goal",))
def game_change(goal, game=""):
    from voicepilot.skills import agent, common

    running = common.target_running(game)
    return _said(agent.run(goal, running, pause_first=bool(running)))


# ---- the screen

# A goal that names something else than the game on screen must not open the game's pause menu first.
_ELSEWHERE = re.compile(r"\b(steam|discord|desktop|browser|dolphin)\b", re.I)


@tool("screen_operate", "screen", "Work out a task on screen by looking, clicking and typing.", {"goal": S}, ("goal",))
def screen_operate(goal):
    from voicepilot.skills import agent, common

    running = common.target_running("")
    return _said(agent.run(goal, running, pause_first=bool(running) and not _ELSEWHERE.search(goal)))


# ---- volume

@tool("volume_set", "audio", "The PC's volume: a percent, or up or down by an amount.",
      {"percent": {"type": "integer"}, "change": {"type": "string", "enum": ["", "up", "down"]}, "by": {"type": "integer"}})
def volume_set(percent=None, change="", by=None):
    from voicepilot.skills import desktop

    if percent is not None:
        return _said(desktop.set_volume("set", f"{int(percent)}%"))
    return _said(desktop.set_volume("increase" if change == "up" else "decrease", f"{int(by)}%" if by else ""))
