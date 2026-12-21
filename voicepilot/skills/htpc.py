"""HTPC and Gamescope actions that already have a local control path."""

from __future__ import annotations

import glob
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


def _power_cap() -> dict | None:
    """The graphics card's power limit in watts: now, lowest and highest. None if the driver doesn't report a range."""
    for folder in sorted(glob.glob("/sys/class/drm/card[0-9]*/device/hwmon/hwmon*")):
        try:
            values = {}
            for key, name in (("now", "power1_cap"), ("low", "power1_cap_min"), ("high", "power1_cap_max")):
                with open(os.path.join(folder, name), encoding="ascii") as handle:
                    values[key] = int(handle.read()) // 1_000_000
            return values
        except (OSError, ValueError):
            continue
    return None


def power_limit(goal: str, amount: str) -> tuple[bool, str]:
    """Read the limit, or change it through the LACT service (changing it needs root, which LACT has)."""
    cap = _power_cap()
    if cap is None:
        return False, "This graphics card doesn't report a power limit."
    match = _WATTS.search(amount or goal or "")
    if not match:
        return True, f"GPU power limit is {cap['now']} W."
    watts = int(match.group(1))
    if not cap["low"] <= watts <= cap["high"]:
        return False, f"The power limit has to be between {cap['low']} and {cap['high']} W. It is {cap['now']} W."
    active = subprocess.run(["systemctl", "is-active", "--quiet", "lactd"], timeout=4).returncode == 0
    if not active:
        return False, f"Changing the power limit needs the LACT service, which isn't running. The limit is {cap['now']} W."
    done = subprocess.run(["lact", "cli", "power-limit", "set", str(watts)], capture_output=True, text=True, timeout=8)
    now = (_power_cap() or cap)["now"]
    if done.returncode != 0 or now != watts:
        return False, f"The power limit was not changed. It is {now} W."
    return True, f"GPU power limit set to {watts} W."


def screenshot() -> tuple[bool, str]:
    os.makedirs(_SHOT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(_SHOT_DIR, f"voice-pilot-{stamp}.png")
    screen.save(path)
    return True, f"Screenshot saved to {path}."


def running_status() -> tuple[bool, str]:
    names = ", ".join(game["name"] for game in games.running()) or "no Steam game"
    return True, f"Running {names}. Session is {screen.session()}."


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


def blocked(text: str, engine: bool = False) -> str | None:
    """engine: the request goes to the tools, which ask before power off, restart and uninstall."""
    said = (text or "").lower()
    if not engine and re.search(r"\b(power off|shut ?down|reboot|restart the (pc|computer|system)|uninstall)\b", said):
        return "That action is blocked."
    if re.search(r"\b(quit to desktop|exit to desktop)\b", said):
        return "That action is blocked."
    return None


def app_volume(goal: str, amount: str, app: str) -> tuple[bool, str]:
    """Mute or unmute one output device if it was named, otherwise the system volume."""
    from voicepilot.integrations import audio

    text = f"{goal} {amount}".strip().lower()
    muting = re.search(r"\b(un)?mute\b", text)
    needle = (app or "").strip().lower()
    try:
        sinks = audio.snapshot()["sinks"] if muting and needle else []
    except Exception:  # noqa: BLE001 - no sound server: the system volume says so itself
        sinks = []
    match = next((s for s in sinks if needle in f"{s['name']} {s.get('description') or ''}".lower()), None)
    if match is None:
        return desktop.set_volume(goal, amount)
    off = bool(muting.group(1))
    done = subprocess.run(["pactl", "set-sink-mute", match["name"], "0" if off else "1"], capture_output=True, timeout=4)
    name = match.get("description") or match["name"]
    return done.returncode == 0, f"{'Unmuted' if off else 'Muted'} {name}." if done.returncode == 0 else f"{name} was not changed."
