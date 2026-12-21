"""Whatever plays music or video: MPRIS, the standard way Linux players (Spotify, browsers, VLC, mpv...) can be
controlled, through systemd's busctl so nothing extra has to be installed. Steam's own music player doesn't speak
MPRIS; it is used when it is named, or when no other player is there."""

from __future__ import annotations

import json
import subprocess

from voicepilot.agent.tools import tool

PREFIX = "org.mpris.MediaPlayer2."
OBJ, PLAYER = "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"
ACTIONS = ("play", "pause", "next", "previous", "seek", "louder", "quieter", "playing")


def _bus(*args: str) -> dict | list | None:
    try:
        out = subprocess.run(["busctl", "--user", "--json=short", *args], capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode:
        return None
    try:
        return json.loads(out.stdout) if out.stdout.strip() else {}
    except ValueError:
        return None


def _get(name: str, prop: str, interface: str = PLAYER):
    found = _bus("get-property", name, OBJ, interface, prop)
    return found.get("data") if isinstance(found, dict) else None


def _view(name: str) -> dict:
    meta = _get(name, "Metadata") or {}
    value = {k.split(":")[-1]: v.get("data") for k, v in meta.items() if isinstance(v, dict)} if isinstance(meta, dict) else {}
    artist = value.get("artist")
    return {"bus": name, "player": _get(name, "Identity", "org.mpris.MediaPlayer2") or name[len(PREFIX):].split(".")[0],
            "status": str(_get(name, "PlaybackStatus") or "").lower(), "title": value.get("title") or "",
            "artist": ", ".join(artist) if isinstance(artist, list) else str(artist or "")}


def players() -> list[dict]:
    names = _bus("list") or []
    found = [_view(n["name"]) for n in names if str(n.get("name", "")).startswith(PREFIX)]
    order = {"playing": 0, "paused": 1}
    return sorted(found, key=lambda p: order.get(p["status"], 2))


def _what(p: dict) -> str:
    return (f"{p['title']}" + (f" by {p['artist']}" if p["artist"] else "")) if p["title"] else ""


@tool("media_players", "audio", "Media players that are open, and what each plays.")
def media_players() -> dict:
    return {"ok": True, "players": [{k: v for k, v in p.items() if k != "bus"} for p in players()]}


@tool("media_control", "audio", "Control a media player.",
      {"action": {"type": "string", "enum": list(ACTIONS)}, "player": {"type": "string"},
       "seconds": {"type": "integer"}}, ["action"], permission="reversible")
def media_control(action: str, player: str = "", seconds: int = 0) -> dict:
    want = (player or "").lower().replace(" ", "")
    every = players()
    fits = [p for p in every if not want or want in (p["player"] + p["bus"]).lower().replace(" ", "")]
    if not fits:
        names = ", ".join(p["player"] for p in every)
        return {"ok": False, "no_player": True, "reason": f"{player} is not open or can't be controlled"
                + (f" (open: {names})" if names else "") if player else "no media player is open"}
    p = fits[0]
    bus, was = p["bus"], p["status"]
    if action == "playing":
        text = _what(p)
        return {"ok": True, "player": p["player"], "status": was, "title": p["title"], "artist": p["artist"],
                "message": f"{text or 'Something'} is {was or 'open'} in {p['player']}." if was != "stopped" or text
                else f"Nothing is playing in {p['player']}."}
    if action == "seek":
        if not seconds:
            return {"ok": False, "reason": "say how many seconds to skip"}
        ok = _bus("call", bus, OBJ, PLAYER, "Seek", "x", "--", str(int(seconds) * 1_000_000)) is not None
        return {"ok": ok, "player": p["player"], "verified": None, **({} if ok else {"reason": f"{p['player']} can't skip"})}
    if action in ("louder", "quieter"):
        now = _get(bus, "Volume")
        if not isinstance(now, (int, float)):
            return {"ok": False, "reason": f"{p['player']} has no volume control"}
        new = max(0.0, min(1.0, now + (0.1 if action == "louder" else -0.1)))
        _bus("set-property", bus, OBJ, PLAYER, "Volume", "d", str(new))
        after = _get(bus, "Volume")
        ok = isinstance(after, (int, float)) and (abs(after - new) < 0.02 or new == now)
        return {"ok": ok, "player": p["player"], "before": round(now * 100), "after": round((after or 0) * 100),
                **({} if ok else {"reason": f"{p['player']} ignored the change"})}
    method = {"play": "Play", "pause": "Pause", "next": "Next", "previous": "Previous"}.get(action)
    if method is None:
        return {"ok": False, "reason": f"{action} is not something a media player does"}
    if _bus("call", bus, OBJ, PLAYER, method) is None:
        return {"ok": False, "reason": f"{p['player']} refused to {action}"}
    if action in ("play", "pause"):
        want_status = "playing" if action == "play" else "paused"
        import time

        for _ in range(10):
            now = str(_get(bus, "PlaybackStatus") or "").lower()
            if now == want_status or action == "pause" and now == "stopped":
                return {"ok": True, "player": p["player"], "before": was, "after": now, "verified": True}
            time.sleep(0.15)
        return {"ok": False, "player": p["player"], "verified": False, "reason": f"{p['player']} is still {now or 'silent'}"}
    return {"ok": True, "player": p["player"], "verified": None}
