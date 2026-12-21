"""The Steam card: what the model needs to pick the right Steam action in one call.

It is a map of Steam's places (so "my friends list" is the friends list, not the Friends & Chat
settings tab), Steam's live state, contrast examples, and the real game and friend names that match the
request (picked in code, so the model chooses from real names instead of guessing).
"""

from __future__ import annotations

import re
import threading
import time

_cache: dict = {"t": 0.0, "state": ""}
_lock = threading.Lock()

MAP = """Steam places and actions (pick exactly one that matches; never a similar-sounding one):
- Friends list = the people. "open / show / go to / see my friends (list)" -> steam_open_page(page="friends")
  (shows it on screen). steam_list_friends(online_only=false) is only for QUESTIONS ("who is online?",
  "is Alex online?", "how many friends do I have?"); it shows nothing on screen.
- "Friends & Chat" SETTINGS (how chat and notifications behave) -> steam_open_page(page="settings",
  tab="friends") ONLY when the user says settings, options or preferences.
- Library, home, store, downloads, media/screenshots -> steam_open_page(page=...).
- A settings tab -> steam_open_page(page="settings", tab=<tab>). Tabs: {tabs}.
- Send a message to a friend -> steam_send_message(friend, text) (asks the user first; text exactly as
  said). steam_open_chat(friend) only opens the chat window.
- Invite a friend -> steam_invite_to_game(friend, game).
- Launch / close a game -> steam_launch(game) / steam_close(game). Install / uninstall -> steam_install /
  steam_uninstall. Verify game files -> steam_verify_files(game). Updates -> steam_check_for_updates.
- Downloads: steam_get_downloads, steam_pause_all_downloads, steam_resume_download.
- Steam's music player volume -> steam_music_volume. A GAME's or the PC's sound volume is NOT Steam: use
  the audio tools.
- Big Picture on/off -> steam_open_big_picture / steam_exit_big_picture.
- Launch options -> steam_set_launch_options(game, options).
Examples:
"open my friends list" / "show my friends" -> steam_open_page(page="friends")
"open friends settings" -> steam_open_page(page="settings", tab="friends")
"who's online" -> steam_list_friends()
"message Alex gg" -> steam_send_message(friend="Alex", text="gg")
"open a chat with Alex" -> steam_open_chat(friend="Alex")
"verify the game files of Hades" -> steam_verify_files(game="Hades")
"check my sound" -> not Steam (audio tools)
"turn the music down" (Steam music player) -> steam_music_volume"""


def _state() -> str:
    with _lock:
        if time.monotonic() - _cache["t"] < 5:
            return _cache["state"]
    parts = []
    try:
        from voicepilot.skills import games, steamui

        route = steamui.current_route()
        if route:
            parts.append(f"open page: {route}")
        running = games.running()
        if running:
            parts.append("game running: " + ", ".join(g["name"] for g in running))
    except Exception:  # noqa: BLE001 - Steam may be closed
        parts.append("Steam is not reachable")
    online = _friends(online_only=True)
    if online is not None:
        parts.append("friends online: " + (", ".join(online[:8]) or "none"))
    text = "; ".join(parts)
    with _lock:
        _cache.update(t=time.monotonic(), state=text)
    return text


def _friends(online_only: bool = False) -> list[str] | None:
    try:
        from voicepilot.agent import tools

        t = tools.get("steam_list_friends")
        if t is None:
            return None
        result = t.run(online_only=online_only)
        return [f.get("name") for f in (result or {}).get("friends") or [] if f.get("name")]
    except Exception:  # noqa: BLE001
        return None


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 1}


def names(request: str) -> str:
    """Real game and friend names that the request's words point at."""
    out = []
    try:
        from voicepilot.skills import games

        found = [c for c in games.candidates(request) if c.get("score", 0) >= 0.5][:3]
        if found:
            out.append("games that match: " + ", ".join(c["name"] for c in found))
    except Exception:  # noqa: BLE001
        pass
    want = _tokens(request)
    friends = _friends() or []
    hits = [f for f in friends if _tokens(f) & want or any(w in f.lower() for w in want if len(w) > 3)]
    if hits:
        out.append("friends that match: " + ", ".join(hits[:4]))
    return "; ".join(out)


def card(request: str) -> str:
    from voicepilot.skills import steamui

    tabs = ", ".join(sorted({k for k in steamui.TABS if k not in ("home", "library", "store")}))
    text = MAP.replace("{tabs}", tabs)
    state = _state()
    if state:
        text += f"\nSteam now: {state}"
    matched = names(request)
    if matched:
        text += f"\nNames: {matched}"
    return text + "\n"
