"""What is on the PC right now, as compact data for every model decision (cached briefly per source)."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
import time

log = logging.getLogger("voicepilot")
_cache: dict[str, tuple[float, object]] = {}


def _cached(key: str, ttl: float, fn):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    try:
        value = fn()
    except Exception:  # noqa: BLE001 - a missing source is left out, never an error
        value = None
    _cache[key] = (time.monotonic(), value)
    return value


def forget() -> None:
    """After an action: the next snapshot reads everything fresh."""
    _cache.clear()


def _session() -> str:
    from voicepilot.integrations import input_tools

    return "gamescope" if input_tools._session() == "gamescope" else "desktop"


def _windows() -> dict:
    from voicepilot.skills import desktop

    wins = [w for w in desktop.list_windows() if not w.get("minimized")]
    focused = next((w for w in wins if w.get("active")), None)
    return {"focused": {"app": focused.get("cls"), "title": str(focused.get("caption") or "")[:90]} if focused
            else None, "windows": [f"{w.get('cls')}: {str(w.get('caption') or '')[:50]}" for w in wins[:6]]}


def _gamescope_focus():
    from voicepilot.agent import tools

    t = tools.TOOLS.get("gamescope_get_focus")
    return t.run() if t else None


def _steam_page():
    from voicepilot.agent import tools

    t = tools.TOOLS.get("steam_get_current_page")
    if t is None:
        return None
    page = t.run()
    route = str(page.get("route") or "") if isinstance(page, dict) else ""
    if not route:
        return None
    from voicepilot.skills import steamdom

    tab = steamdom.tab_from_route(route)
    return f"settings, {tab} page" if tab else route.strip("/") or None


def _game():
    from voicepilot.skills import games

    running = games.running()
    return running[0]["name"] if running else None


def _audio():
    sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=2).stdout.strip()
    vol = subprocess.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], capture_output=True, text=True,
                         timeout=2).stdout
    pct = next((w for w in vol.split() if w.endswith("%")), "")
    mute = subprocess.run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], capture_output=True, text=True,
                          timeout=2).stdout.strip()
    return {"output": sink.split(".")[-1][:40] if sink else None, "volume": pct, "muted": mute.endswith("yes")}


def clock() -> str:
    """The user's own date and time, in words: without it a model makes one up."""
    from datetime import datetime

    return datetime.now().strftime("%A, %d %B %Y, %H:%M")


def snapshot(last_result: dict | None = None) -> dict:
    session = _cached("session", 10, _session) or "desktop"
    snap: dict = {"session": session}
    if session == "gamescope":
        snap["focused"] = _cached("gs_focus", 1.5, _gamescope_focus)
    else:
        snap.update(_cached("windows", 1.5, _windows) or {})
    snap["steam_page"] = _cached("steam_page", 2, _steam_page)
    snap["running_game"] = _cached("game", 3, _game)
    snap["audio"] = _cached("audio", 3, _audio)
    if last_result is not None:
        snap["last_result"] = last_result
    snap["local_time"] = clock()
    return {k: v for k, v in snap.items() if v not in (None, [], {})}


def digest(snap: dict) -> str:
    """Fingerprint of what is visible, to tell whether an action changed anything."""
    keep = {k: snap.get(k) for k in ("focused", "windows", "steam_page", "running_game", "audio")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:12]
