"""Context Manager: what each model call gets, and nothing more.

  environment()  session, active game, focused window, audio summary (cheap, structured)
  best_match()   the tools whose names fit the words of a request (for services with dozens of tools)
"""

from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("voicepilot")


def environment() -> dict:
    from voicepilot.control import session
    from voicepilot.skills import games

    env = {"session": session.session()}
    try:
        from voicepilot.discovery import onboarding

        user = onboarding.profile()
        if user:
            env["user"] = user
    except Exception:  # noqa: BLE001 - not set up yet
        pass
    try:
        running = games.running()
        env["running_games"] = [g["name"] for g in running]
    except Exception:  # noqa: BLE001
        running, env["running_games"] = [], []
    if running:  # the game is what the user is doing: it comes first, with its controls
        game = running[0]
        env["active_game"] = {"name": game["name"], "appid": str(game["appid"]),
                              "note": "Settings, menus, chat and controls mean this game's own unless Steam is named."}
        try:
            from voicepilot.integrations import controller_layout

            controls = controller_layout.summary_text(str(game["appid"]), max_lines=8)
            if controls:
                env["active_game"]["controls"] = controls
        except Exception:  # noqa: BLE001 - no Steam Input layout for this game
            pass
    try:
        from voicepilot.integrations import audio

        snap = audio.snapshot()
        default = next((s for s in snap["sinks"] if s["default"]), {})
        env["audio"] = {"default_output": default.get("description"), "default_muted": default.get("muted"),
                        "default_volume": default.get("volume"),
                        "apps_playing": sorted({s["app"] for s in snap["streams"] if s.get("app")})}
    except Exception:  # noqa: BLE001
        env["audio"] = {"error": "audio server not answering"}
    if env["session"] != "gamescope":
        try:
            from voicepilot.skills import desktop

            focused = next((w for w in desktop.list_windows() if w.get("active")), None)
            env["focused_window"] = focused.get("caption") if focused else None
        except Exception:  # noqa: BLE001
            pass
    return env


def named_games(text: str) -> list[dict]:
    """Installed games the request names (whole words; short names need an exact word)."""
    from voicepilot.integrations import steam

    low = f" {re.sub(r'[^a-z0-9]+', ' ', text.lower())} "
    found = []
    for game in steam.installed():
        name = re.sub(r"[^a-z0-9]+", " ", game["name"].lower()).strip()
        if name and f" {name} " in low:
            found.append(game)
    return found


# ---------------------------------------------------------------- tool narrowing
# A large domain (Steam has ~57 tools) would fill an 8B model's context, so only the tools that
# match the request are offered, plus a few anchors that most Steam tasks need.

_SYNONYMS = {
    "song": "music", "track": "music", "playlist": "music", "tune": "music",
    "email": "gmail", "emails": "gmail", "mail": "gmail", "inbox": "gmail", "unread": "gmail",
    "meeting": "calendar", "meetings": "calendar", "appointment": "calendar", "agenda": "calendar",
    "schedule": "calendar", "event": "calendar", "events": "calendar",
    "proton": "compat", "wine": "compat", "compatibility": "compat",
    "boot": "startup", "intro": "startup", "movie": "startup",
    "update": "download", "updates": "download", "queue": "download",
    "text": "message", "dm": "message", "chat": "message", "tell": "message", "write": "message",
    "buddy": "friend", "friends": "friend", "invite": "invite",
    "save": "cloud", "saves": "cloud", "sync": "cloud", "synced": "cloud",
    "gamepad": "controller", "layout": "controller", "buttons": "controller", "bindings": "controller",
    "sleep": "suspend", "reboot": "restart", "power": "shutdown",
    "start": "launch", "play": "launch", "run": "launch", "quit": "close", "stop": "close", "kill": "close",
    "options": "launch_options", "arguments": "launch_options", "args": "launch_options",
    "screenshot": "screenshot", "screenshots": "screenshot", "pictures": "screenshot",
    "files": "verify", "integrity": "verify", "repair": "verify",
    "disk": "install", "drive": "install", "library": "list",
}


_STOP = {"steam", "game", "games", "the", "and", "for", "with", "that", "this", "your", "you", "from", "into",
         "one", "all", "can", "are", "its", "has", "was", "not", "but", "what", "how"}


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", (text or "").lower()):
        if w in _STOP:
            continue
        for v in (w, w[:-1] if w.endswith("s") and len(w) > 3 else w, _SYNONYMS.get(w, "")):
            if v and len(v) > 2:
                out.add(v)
                out.update(v.split("_"))
    return out


def _score(want: set, t) -> int:
    name = set(t.name.lower().split("_")[1:])
    joined = {t.name.lower().split("_", 1)[-1]}  # "launch_options" style synonyms match the joined name too
    return 3 * len(want & (name | joined)) + len(want & _words(t.description))


def best_match(request: str, tools: list, n: int = 3) -> list:
    """The tools whose name matches the request's own words: the likely final action."""
    want = _words(request)
    # a tool named after the game the request mentions (deadlock_*) is that game's own setting
    scored = [(_score(want, t) + (3 if t.name.split("_")[0] in want else 0), t) for t in tools
              if t.domain != "memory"]
    scored = [(sc, t) for sc, t in scored
              if sc >= 6 or (sc >= 3 and want & set(t.name.lower().split("_")[1:]) - {"get", "list", "set"})]
    return [t for _, t in sorted(scored, key=lambda x: -x[0])[:n]]


# Tools that start or stop things, offered only when the request asks for that.
_TEACH = re.compile(r"^\W*(please )?(remember( that)?|from now on|always|never|don'?t ever|"
                    r"forget(?!.*\b(reminder|timer|alarm|note)s?\b)|"
                    r"i prefer|next time|in (the )?future)\b", re.I)


_SET_IT = re.compile(r"\b(set|turn|switch|change) (it|that|this) (to|on|off)\b", re.I)  # that is to be done now


def is_teaching(text: str) -> bool:
    return bool(_TEACH.search(text or "")) and not _SET_IT.search(text)


