"""Start the official Discord app and drive voice rooms from the Discord window."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time

from voicepilot.skills import desktop, vision
from voicepilot.control import session

log = logging.getLogger("voicepilot")

_ALIASES = {
    "lock": "deadlock",
    "lock room": "deadlock",
    "lock lobby": "deadlock",
    "dead lock": "deadlock",
    "deadlock room": "deadlock",
    "deadlock lobby": "deadlock",
    "deadlock party": "deadlock",
}
_SKIP_CLIENTS = ("legcord",)


def _norm(text: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def room_query(said: str) -> str:
    q = _norm(said)
    if q in _ALIASES:
        return _ALIASES[q]
    import re
    q = re.sub(r"\b(the|a|voice|channel|room|lobby|party)\b", " ", q)
    q = re.sub(r"\s+", " ", q).strip()
    return _ALIASES.get(q, q) or "deadlock"


def _discord_binary() -> str | None:
    for candidate in (shutil.which("discord"), "/usr/bin/discord"):
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _discord_desktop() -> str | None:
    for app in desktop.installed_apps():
        name = _norm(app.get("name") or "")
        desktop_id = _norm(app.get("id") or "")
        hay = f"{name} {desktop_id}"
        if any(skip in hay for skip in _SKIP_CLIENTS):
            continue
        if name == "discord" or desktop_id in ("discord", "com discordapp discord"):
            return app["id"]
    return None


def _running() -> bool:
    try:
        entries = os.listdir("/proc")
    except OSError:
        return False
    uid = os.getuid()
    for entry in entries:
        if not entry.isdigit():
            continue
        proc = os.path.join("/proc", entry)
        try:
            if os.stat(proc).st_uid != uid:
                continue
            with open(os.path.join(proc, "cmdline"), "rb") as handle:
                raw = handle.read().replace(b"\x00", b" ").decode("utf-8", "replace").lower()
        except OSError:
            continue
        if "legcord" in raw:
            continue
        if "/discord" in raw or raw.startswith("discord") or "com.discordapp.discord" in raw:
            return True
    return False


def _window_ready() -> bool:
    try:
        return desktop.find_window("Discord") is not None
    except Exception:
        return False


def start() -> tuple[bool, str]:
    if not _running():
        desktop_id = _discord_desktop()
        binary = _discord_binary()
        try:
            if desktop_id:
                session.popen(["gtk-launch", desktop_id])
            elif binary:
                session.popen([binary])
            else:
                return False, "Discord is not installed."
        except OSError:
            return False, "Discord did not start."
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if _window_ready() or _running():
            if session.session() == "gamescope":
                if _running():
                    return True, "Discord is ready."
            else:
                try:
                    desktop.window_action("focus", "Discord")
                except Exception:
                    log.info("Discord started; window focus skipped")
                if _window_ready():
                    return True, "Discord is ready."
        time.sleep(0.5)
    if _running():
        return True, "Discord is starting."
    return False, "Discord did not open."


def _screen(goal: str, cancel: threading.Event, use_gpu: bool) -> tuple[bool, str]:
    return vision.run(goal, None, use_gpu, cancel, pause_first=False)


def join_room(said: str, cancel: threading.Event, use_gpu: bool) -> tuple[bool, str]:
    ok, message = start()
    if not ok:
        return False, message
    room = room_query(said)
    return _screen(
        f"Join the Discord voice room that best matches '{room}'. "
        "Open the server if needed, then click that voice channel. Stay in Discord.",
        cancel,
        use_gpu,
    )


def leave(cancel: threading.Event, use_gpu: bool) -> tuple[bool, str]:
    ok, message = start()
    if not ok:
        return False, message
    return _screen(
        "Leave the current Discord voice room. Click Disconnect. Stay in Discord.",
        cancel,
        use_gpu,
    )


def mute(goal: str, cancel: threading.Event, use_gpu: bool) -> tuple[bool, str]:
    ok, message = start()
    if not ok:
        return False, message
    import re
    unmute = bool(re.search(r"\b(unmute|unmuted|on)\b", (goal or "").lower()))
    if unmute:
        task = "Unmute the Discord microphone. If it is already unmuted, do nothing."
    else:
        task = "Mute the Discord microphone. If it is already muted, do nothing."
    return _screen(task, cancel, use_gpu)


def deafen(goal: str, cancel: threading.Event, use_gpu: bool) -> tuple[bool, str]:
    ok, message = start()
    if not ok:
        return False, message
    import re
    undeafen = bool(re.search(r"\b(undeafen|undeafened|hear|on)\b", (goal or "").lower()))
    if undeafen:
        task = "Undeafen Discord so you can hear the voice room. If already undeafened, do nothing."
    else:
        task = "Deafen Discord. If already deafened, do nothing."
    return _screen(task, cancel, use_gpu)
