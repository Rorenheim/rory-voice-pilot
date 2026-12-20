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
from voicepilot.control.uinput import devices

log = logging.getLogger("voicepilot")

_SHOT_DIR = os.path.join(config.HOME, "Pictures", "Voice Pilot")
_WATTS = re.compile(r"(\d+)\s*w?", re.I)


def _htpc():
    from voicepilot.skills import games as _games  # noqa: F401  # puts htpc_core on sys.path
    import htpc_core
    return htpc_core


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


def steam_input(said: str, resolve) -> tuple[bool, str]:
    game = _game(said, resolve)
    if game:
        _steam(f"steam://controllerconfig/{game['appid']}")
        return True, f"Opening Steam Input for {game['name']}."
    _steam("steam://open/controllerconfig")
    return True, "Opening Steam controller settings."


def steam_game_page(said: str, resolve, page: str) -> tuple[bool, str]:
    game = _game(said, resolve)
    if game is None:
        return False, "No game is running, and I could not match that name."
    page = (page or "store").lower()
    if "control" in page or "layout" in page or "input" in page:
        _steam(f"steam://controllerconfig/{game['appid']}")
        return True, f"Opening the controller layout for {game['name']}."
    if "propert" in page:
        _steam(f"steam://nav/games/details/{game['appid']}")
        return True, f"Opening Steam properties for {game['name']}."
    _steam(f"steam://nav/games/details/{game['appid']}")
    return True, f"Opening the Steam page for {game['name']}."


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
    from htpc_core import display

    snap = display.snapshot()
    outputs = [item for item in snap.get("outputs") or [] if item.get("enabled")]
    if not outputs:
        return False, str(snap.get("error") or "No enabled display was found.")
    output = outputs[0]
    name = output.get("name") or ""
    current = str(output.get("hdr") or "")
    text = (goal or "").lower()
    if re.search(r"\b(status|state)\b", text) or text in ("", "status") or re.search(r"\bis hdr\b", text):
        return True, f"HDR is {current or 'unknown'} on {name}."
    if re.search(r"\b(off|disable|disabled)\b", text):
        mode = "disable"
    elif re.search(r"\b(on|enable|enabled)\b", text):
        mode = "enable"
    else:
        return True, f"HDR is {current or 'unknown'} on {name}."
    result = display.set_hdr({"output": name, "mode": mode, "confirm": "do-it"})
    if not result.get("ok"):
        return False, str(result.get("error") or "HDR was not changed.")
    return True, f"HDR {'on' if mode == 'enable' else 'off'} on {name}."


def power_limit(goal: str, amount: str) -> tuple[bool, str]:
    from htpc_core import hardware

    status = hardware.lact_status()
    gpu = hardware.primary_gpu() or {}
    current = gpu.get("power_cap_w")
    text = f"{goal} {amount}".strip()
    if not status.get("active"):
        extra = f" Current limit is {current} W." if current else ""
        return False, (status.get("detail") or "LACT is not active.") + extra
    match = _WATTS.search(amount or goal or "")
    if not match:
        if current:
            return True, f"GPU power limit is {current} W."
        return False, "Say the power limit in watts."
    watts = int(match.group(1))
    result = hardware.set_power_limit({"watts": watts, "confirm": "do-it"})
    if not result.get("ok"):
        return False, str(result.get("error") or "The power limit was not changed.")
    return True, f"GPU power limit set to {watts} W."


def screenshot() -> tuple[bool, str]:
    os.makedirs(_SHOT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(_SHOT_DIR, f"voice-pilot-{stamp}.png")
    screen.save(path)
    return True, f"Screenshot saved to {path}."


def running_status() -> tuple[bool, str]:
    from htpc_core import gaming

    now = games.running()
    snap = gaming.snapshot()
    names = ", ".join(game["name"] for game in now) or "no Steam game"
    overlay = snap.get("frame_note") or "No overlay status."
    session = screen.session()
    return True, f"Running {names}. Session is {session}. {overlay}"


def pause_game(resume: bool = False) -> tuple[bool, str]:
    now = games.running()
    if not now:
        return False, "No game is running."
    devices.key("esc")
    time.sleep(0.8)
    try:
        screen.grab()
    except RuntimeError:
        pass
    verb = "Resumed" if resume else "Paused"
    return True, f"{verb} {now[0]['name']} with Esc."


def lsfg_status() -> tuple[bool, str]:
    home = config.HOME
    lib = os.path.join(home, ".local", "lib", "liblsfg-vk.so")
    layer = os.path.join(home, ".local", "share", "vulkan", "implicit_layer.d", "VkLayer_LS_frame_generation.json")
    installed = os.path.isfile(lib) and os.path.isfile(layer)
    plugins = []
    plugin_root = os.path.join(home, "homebrew", "plugins")
    for name, label in (("decky-lsfg-vk", "LSFG"), ("Decky-Framegen", "Framegen")):
        if os.path.isdir(os.path.join(plugin_root, name)):
            plugins.append(label)
    plugin_text = ", ".join(plugins) if plugins else "no Framegen plugin"
    if installed:
        return True, f"LSFG is installed. Plugins present: {plugin_text}. Toggling it still needs the plugin UI."
    return True, f"LSFG is not installed. Plugins present: {plugin_text}."


def plugin_hint(name: str) -> tuple[bool, str]:
    key = (name or "").lower()
    hints = {
        "css": "CSS Loader themes stay a panel action for now. I will not switch themes by voice.",
        "theme": "CSS Loader themes stay a panel action for now. I will not switch themes by voice.",
        "animation": "Animation Changer stays a panel action for now.",
        "vibrant": "vibrantDeck stays a panel action for now.",
        "storage": "Storage Cleaner stays a panel action for now. I will not delete files by voice.",
        "cleaner": "Storage Cleaner stays a panel action for now. I will not delete files by voice.",
    }
    for needle, message in hints.items():
        if needle in key:
            return True, message
    return True, (
        "I can look up ProtonDB or HowLongToBeat, open SteamGridDB, report LSFG, "
        "and change volume. Theme and cleanup plugins stay in their panels."
    )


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


def blocked(text: str) -> str | None:
    said = (text or "").lower()
    if re.search(r"\b(power off|shut ?down|reboot|restart the (pc|computer|system)|uninstall)\b", said):
        return "That action is blocked."
    if re.search(r"\b(quit to desktop|exit to desktop)\b", said):
        return "That action is blocked."
    return None


def app_volume(goal: str, amount: str, app: str) -> tuple[bool, str]:
    """Per-app sink if one exists, otherwise system volume."""
    try:
        from htpc_core import audio
        sinks = (audio.snapshot() or {}).get("sinks") or []
    except Exception:
        sinks = []
    needle = (app or "").strip().lower()
    match = None
    if needle:
        for sink in sinks:
            if needle in str(sink.get("name") or "").lower():
                match = sink
                break
    if match is None:
        return desktop.set_volume(goal, amount)
    # Named sink: still use the same wpctl verbs against that id.
    sink_id = str(match["id"])
    text = f"{goal} {amount}".strip().lower()
    if re.search(r"\bunmute\b", text):
        subprocess.run(["wpctl", "set-mute", sink_id, "0"], capture_output=True, timeout=4)
        return True, f"Unmuted {match['name']}."
    if re.search(r"\bmute\b", text):
        subprocess.run(["wpctl", "set-mute", sink_id, "1"], capture_output=True, timeout=4)
        return True, f"Muted {match['name']}."
    return desktop.set_volume(goal, amount)
