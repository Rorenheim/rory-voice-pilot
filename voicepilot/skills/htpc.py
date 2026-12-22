"""HTPC and Gamescope actions that already have a local control path."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
from datetime import datetime

from voicepilot.core import config
from voicepilot.skills import desktop, games
from voicepilot.perceive import screen
from voicepilot.control import session

log = logging.getLogger("voicepilot")

_SHOT_DIR = os.path.join(config.HOME, "Pictures", "Voice Pilot")


def _steam(url: str) -> None:
    session.popen(["steam", url])


def _game(said: str, gpu_resolve) -> dict | None:
    now = games.running()
    key = (said or "").strip().lower()
    if key in ("the game", "this game", "current", "current game", "running game", "it"):
        said = ""
    if said:
        wanted = gpu_resolve(said)
        if wanted:
            return wanted
    if now:
        return now[0]
    return None


def _gamescope_hdr_enabled() -> bool | None:
    try:
        current = session.gamescopectl(["hdr_enabled"], timeout=4)
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        current = None
    raw = ""
    if current is not None:
        raw = ((current.stdout or "") + " " + (current.stderr or "")).strip().lower()
    if raw:
        if re.search(r"\b(0|false|no|off|disabled)\b", raw):
            return False
        if re.search(r"\b(1|true|yes|on|enabled)\b", raw):
            return True
    log_path = os.path.join(config.HOME, ".gamescope-stdout.log")
    try:
        log_mtime = os.path.getmtime(log_path)
        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()[-8000:].lower()
    except OSError:
        return None
    started = None
    for pid in session.gamescope_pids():
        try:
            started = os.stat(f"/proc/{pid}").st_ctime
            break
        except OSError:
            continue
    if started is not None and log_mtime + 2 < started:
        return None
    if time.time() - log_mtime > 12 * 3600:
        return None
    if "hdr output enabled" in text or "cv_hdr_enabled: true" in text:
        return True
    if "cv_hdr_enabled: false" in text or "hdr output disabled" in text:
        return False
    return None


def _gamescope_hdr(goal: str) -> tuple[bool, str]:
    text = (goal or "").lower()
    enabled = _gamescope_hdr_enabled()
    status = "unknown" if enabled is None else ("enabled" if enabled else "disabled")
    if re.search(r"\b(status|state)\b", text) or text in ("", "status") or re.search(r"\bis hdr\b", text):
        return True, f"HDR is {status} in Game Mode."
    if re.search(r"\b(off|disable|disabled)\b", text):
        want = "0"
        label = "off"
    elif re.search(r"\b(on|enable|enabled)\b", text):
        want = "1"
        label = "on"
    else:
        return True, f"HDR is {status} in Game Mode."
    try:
        changed = session.gamescopectl(["hdr_enabled", want], timeout=4)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return False, f"Could not change Gamescope HDR: {exc}"
    if changed.returncode != 0:
        detail = (changed.stderr or changed.stdout or "Gamescope rejected the HDR change.").strip()
        return False, detail
    return True, f"HDR {label} in Game Mode."


def hdr(goal: str) -> tuple[bool, str]:
    if screen.session() == "gamescope":
        return _gamescope_hdr(goal)
    from voicepilot.integrations import display

    outputs = [o for o in display._outputs() if o.get("enabled")]
    if not outputs:
        return False, "No enabled display was found."
    name, on = outputs[0]["name"], bool(display._view(outputs[0])["hdr"])
    text = (goal or "").lower()
    off_said, on_said = re.search(r"\b(off|disabled?)\b", text), re.search(r"\b(on|enabled?)\b", text)
    if re.search(r"\b(status|state)\b|\bis hdr\b", text) or not (off_said or on_said):
        return True, f"HDR is {'on' if on else 'off'} on {name}."
    want = not off_said
    result = display.display_set(hdr=want, output=name)
    if not result.get("ok"):
        return False, str(result.get("error") or "HDR was not changed.")
    return True, f"HDR {'on' if want else 'off'} on {name}. It switches back in {display.REVERT_S} seconds unless you say keep it."


def screenshot() -> tuple[bool, str]:
    os.makedirs(_SHOT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(_SHOT_DIR, f"voice-pilot-{stamp}.png")
    screen.save(path)
    return True, f"Screenshot saved to {path}."


def open_site(kind: str, said: str, resolve) -> tuple[bool, str]:
    game = _game(said, resolve)
    if game is None:
        return False, "No game is running, and I could not match that name."
    query = game["name"]
    kind = (kind or "").lower()
    if "grid" in kind:
        url = "https://www.steamgriddb.com/search/grids?term=" + query.replace(" ", "+")
        label = "SteamGridDB"
    else:
        url = f"https://www.protondb.com/app/{game['appid']}"
        label = "ProtonDB"
    opener = "xdg-open" if os.path.exists("/usr/bin/xdg-open") else "steam"
    session.popen([opener, url] if opener == "xdg-open" else ["steam", url])
    return True, f"Opening {label} for {game['name']}."


def blocked(text: str) -> bool:
    """Leaving the session throws away what is open; power off and uninstall are tools, and those ask first."""
    return bool(re.search(r"\b(quit|exit) to desktop\b", text or "", re.I))
