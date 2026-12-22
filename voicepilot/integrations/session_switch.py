"""Switch between the desktop and Game Mode with the distribution's own session script."""

from __future__ import annotations

import shutil
import subprocess

from voicepilot.agent.tools import tool

SCRIPT = "steamos-session-select"  # SteamOS, Nobara, Bazzite and ChimeraOS all provide it


@tool("session_switch", "system", "Leave for Game Mode or the desktop. This closes every open app and game.",
      {"to": {"type": "string", "enum": ["game_mode", "desktop"]}}, ["to"], permission="sensitive",
      available=lambda: bool(shutil.which(SCRIPT)))
def switch(to: str) -> dict:
    from voicepilot.control import session

    if (session.session() == "gamescope") == (to == "game_mode"):
        return {"ok": True, "verified": True, "message": "You are there already."}
    if not shutil.which(SCRIPT):
        return {"ok": False, "outcome": "unavailable", "reason": "this system has no session switcher"}
    subprocess.Popen([SCRIPT, "gamescope" if to == "game_mode" else "plasma"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "verified": None}
