"""First-run discovery: what this machine is and what Rory can do on it. Read-only.

Writes environment_facts (key -> value) and the capability index (path -> status), where path is
"<area>/<thing>": system/audio, steam/launch, gamescope/set_fps_limit, game/deadlock/audio_settings, ...
Statuses: supported (implemented and checked), available (integration exists, not yet checked),
limited (part of it works), unverified (found, untested), unsupported, requires_permission.

A full scan runs from "Initialize my system" in the panel; refresh_games() is cheap and runs whenever
the set of installed games changes.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import time

from voicepilot.agent import store

log = logging.getLogger("voicepilot")


def _run(cmd: list[str], timeout: float = 5) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _fact(key: str, value, source: str) -> None:
    store.execute("INSERT INTO environment_facts (key, value, source, updated) VALUES (?,?,?,?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value, source=excluded.source, "
                  "updated=excluded.updated", key, value if isinstance(value, str) else json.dumps(value),
                  source, store.now())


def _cap(path: str, domain: str, status: str, detail: str = "") -> None:
    store.execute("INSERT INTO capabilities (path, domain, status, detail, updated) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(path) DO UPDATE SET domain=excluded.domain, status=excluded.status, "
                  "detail=excluded.detail, updated=excluded.updated", path, domain, status, detail[:300], store.now())


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


# ---------------------------------------------------------------- system

def scan_system() -> dict:
    facts = {}
    release = {}
    try:
        with open("/etc/os-release", encoding="utf-8") as handle:
            for line in handle:
                if "=" in line:
                    k, v = line.rstrip().split("=", 1)
                    release[k] = v.strip('"')
    except OSError:
        pass
    facts["distro"] = release.get("PRETTY_NAME") or release.get("NAME") or "unknown"
    facts["distro_family"] = release.get("ID_LIKE") or release.get("ID") or ""
    facts["kernel"] = platform.release()

    gpus = []
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]")):
        dev = os.path.join(card, "device")
        driver = os.path.basename(os.path.realpath(os.path.join(dev, "driver"))) if os.path.exists(
            os.path.join(dev, "driver")) else ""
        slot = os.path.basename(os.path.realpath(dev))
        name = _run(["lspci", "-s", slot]).split(": ", 1)[-1].strip()
        gpus.append({"card": os.path.basename(card), "name": name, "driver": driver})
    facts["gpus"] = gpus

    displays = []
    for status in sorted(glob.glob("/sys/class/drm/card*-*/status")):
        try:
            with open(status, encoding="utf-8") as handle:
                if handle.read().strip() == "connected":
                    displays.append(os.path.basename(os.path.dirname(status)).split("-", 1)[1])
        except OSError:
            continue
    facts["displays_connected"] = displays

    info = _run(["pactl", "info"])
    server = re.search(r"Server Name: (.+)", info)
    facts["audio_server"] = server.group(1).strip() if server else "unknown"
    default = re.search(r"Default Sink: (.+)", info)
    facts["audio_default_output"] = default.group(1).strip() if default else ""
    try:
        sinks = json.loads(_run(["pactl", "-f", "json", "list", "sinks"]) or "[]")
        facts["audio_outputs"] = [s.get("description") or s.get("name") for s in sinks]
    except ValueError:
        facts["audio_outputs"] = []

    try:
        import evdev

        pads = set()
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
                keys = dev.capabilities().get(evdev.ecodes.EV_KEY, [])
                if evdev.ecodes.BTN_SOUTH in keys or evdev.ecodes.BTN_GAMEPAD in keys:
                    pads.add(dev.name)
                dev.close()
            except OSError:
                continue
        facts["controllers"] = sorted(pads)
    except ImportError:
        facts["controllers"] = []

    facts.update(_scan_more(release))

    from voicepilot.control import session

    facts["session"] = session.session()
    facts["desktop"] = os.environ.get("XDG_CURRENT_DESKTOP", "")
    facts["gamescope_installed"] = bool(shutil.which("gamescope"))

    for key, value in facts.items():
        _fact(key, value, "discovery")

    _cap("system/audio", "audio", "supported" if "PipeWire" in facts["audio_server"] else "limited",
         facts["audio_server"])
    _cap("system/journal", "system", "supported" if shutil.which("journalctl") else "unsupported")
    _cap("system/processes", "system", "supported")
    _cap("desktop/windows", "desktop", "supported" if "KDE" in facts["desktop"] else "limited", facts["desktop"])
    _cap("desktop/controllers", "desktop", "supported" if facts["controllers"] else "unverified",
         ", ".join(facts["controllers"]))
    return facts


def _scan_more(release: dict) -> dict:
    """CPU, memory, Bluetooth, apps, browser, messengers: what onboarding needs to know about this PC."""
    more: dict = {}
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            model = re.search(r"model name\s*:\s*(.+)", handle.read())
        more["cpu"] = model.group(1).strip() if model else platform.processor()
    except OSError:
        more["cpu"] = platform.processor()
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            kb = int(re.search(r"MemTotal:\s+(\d+)", handle.read()).group(1))
        more["ram_gb"] = round(kb / 1024 / 1024)
    except (OSError, AttributeError, ValueError):
        pass
    ids = f"{release.get('ID', '')} {release.get('ID_LIKE', '')} {release.get('VARIANT_ID', '')}".lower()
    more["os_flavor"] = next((name for key, name in (("steamos", "SteamOS"), ("bazzite", "Bazzite"),
                                                      ("nobara", "Nobara"), ("chimeraos", "ChimeraOS"),
                                                      ("holoiso", "HoloISO")) if key in ids), release.get("NAME", ""))
    try:
        from voicepilot.integrations import bluetooth

        more["bluetooth_paired"] = [d["name"] for d in bluetooth.paired()]
    except Exception:  # noqa: BLE001
        more["bluetooth_paired"] = []
    try:
        from voicepilot.skills import desktop, web

        apps = [a.get("name") for a in desktop.installed_apps() if a.get("name")]
        more["apps_count"] = len(apps)
        more["default_browser"] = web._default_browser()
        low = [a.lower() for a in apps]
        more["messengers"] = sorted({a for a, l in zip(apps, low) if re.search(
            r"discord|vesktop|telegram|signal|whatsapp|slack|element|teams|skype|zapzap", l)})
        more["mail_calendar_apps"] = sorted({a for a, l in zip(apps, low) if re.search(
            r"thunderbird|evolution|kmail|kontact|korganizer|merkuro|geary|gnome calendar|mailspring", l)})
        more["notable_apps"] = sorted({a for a, l in zip(apps, low) if re.search(
            r"spotify|vlc|mpv|obs|lutris|heroic|bottles|retroarch|kodi|jellyfin|plex|chrome|firefox|brave", l)})
    except Exception:  # noqa: BLE001
        log.exception("discovery: app scan failed")
    return more


# ---------------------------------------------------------------- Steam and Gamescope tools

def scan_tools() -> dict:
    """Ask the Steam and Gamescope servers what works here and record each tool's status."""
    from voicepilot.agent import tools

    tools.load()
    out = {"steam": {}, "gamescope": {}}
    probe = tools.get("steam_capabilities")
    steam_ok = {}
    if probe is not None:
        result = probe.run()
        steam_ok = result.get("tools") or {} if result.get("ok") else {}
        if not result.get("ok"):
            _cap("steam/client", "steam", "unsupported", result.get("reason") or result.get("error") or "")
        else:
            _cap("steam/client", "steam", "supported", "Steam's debugger is reachable")
    for t in tools.TOOLS.values():
        if t.domain not in ("steam", "gamescope") or getattr(t, "cap", False):
            continue
        short = t.name.split("_", 1)[-1]
        if t.domain == "steam":
            exists = steam_ok.get(short)
            if exists is False:
                status, detail = "unsupported", "this Steam build has no such function"
            elif t.permission == "sensitive":
                status, detail = "requires_permission", "asks before running"
            else:
                status, detail = ("available", "") if steam_ok else ("unverified", "Steam was not reachable")
        else:
            installed = bool(shutil.which("gamescope"))
            status = "available" if installed else "unsupported"
            detail = "works in Game Mode only" if installed else "gamescope is not installed"
        if t.permission == "read" and t.domain == "steam" and steam_ok and short in ("get_downloads", "list_games",
                                                                                     "list_install_folders"):
            try:
                res = t.run(**({"which": "installed", "limit": 1} if short == "list_games" else {}))
            except Exception:  # noqa: BLE001 - this one tool is limited, the scan goes on
                log.exception("discovery: %s failed", t.name)
                res = {}
            status = "supported" if res.get("ok") else "limited"
        _cap(f"{t.domain}/{short}", t.domain, status, detail)
        out[t.domain][short] = status
    return out


# ---------------------------------------------------------------- games

def refresh_games() -> dict:
    """Index installed games and what Rory can do with each. Cheap: files only."""
    from voicepilot.integrations import steam

    games = steam.installed()
    appids = sorted(g["appid"] for g in games)
    _fact("steam_libraries", steam.libraries(), "discovery")
    _fact("installed_appids", appids, "discovery")
    known = {r["path"].split("/")[1] for r in store.rows("SELECT path FROM capabilities WHERE path LIKE 'game/%'")}
    current = set()
    for g in games:
        s = slug(g["name"])
        current.add(s)
        base = f"game/{s}"
        _cap(f"{base}/launch_close", "game", "supported", f"Steam app {g['appid']}")
        _cap(f"{base}/launch_options_proton", "game", "supported", "Steam game properties")
        proton = os.path.isdir(g.get("compatdata") or "")
        _cap(f"{base}/runs_with", "game", "supported", "Proton" if proton else "native or not run yet")
        cfgs = []
        for d in steam.userdata_dirs(g["appid"]):
            cfgs += glob.glob(os.path.join(d, "*", "cfg", "*.vcfg")) + glob.glob(os.path.join(d, "remote", "*"))
        _cap(f"{base}/config_files", "game", "available" if cfgs else "unverified",
             f"{len(cfgs)} file(s) in Steam userdata" if cfgs else "no config found in Steam userdata")
        _cap(f"{base}/in_game_settings", "game", "limited", "by looking at the game's menus (screen agent)")
        _cap(f"{base}/app_audio", "game", "supported", "PipeWire stream routing, mute, volume")
    from voicepilot.adapters import deadlock

    for path, status in getattr(deadlock, "CAPABILITIES", {}).items():
        _cap(path, "game", status, "Deadlock adapter")
    for gone in known - current:
        store.execute("DELETE FROM capabilities WHERE path LIKE ?", f"game/{gone}/%")
    return {"games": len(games), "removed": sorted(known - current)}


def games_changed() -> bool:
    from voicepilot.integrations import steam

    row = store.row("SELECT value FROM environment_facts WHERE key='installed_appids'")
    if row is None:
        return False  # never initialized: wait for the user to start it
    return store.loads(row["value"], []) != sorted(g["appid"] for g in steam.installed())


# ---------------------------------------------------------------- entry points

def _part(scan, otherwise):
    """One part of the scan; if it breaks, the others still count."""
    try:
        return scan()
    except Exception:  # noqa: BLE001
        log.exception("discovery: %s failed", scan.__name__)
        return otherwise


def initialize() -> dict:
    """The full first-run scan."""
    started = time.monotonic()
    system = _part(scan_system, {})
    games = _part(refresh_games, {})
    found = _part(scan_tools, {})
    steam = found.get("steam") or {}
    _fact("initialized", time.time(), "discovery")
    load_index(force=True)
    summary = {
        "distro": system.get("distro", "unknown"), "kernel": system.get("kernel", "unknown"),
        "gpu": ", ".join(g["name"] for g in system.get("gpus") or [] if g["name"]) or "unknown",
        "audio": system.get("audio_server"), "controllers": system.get("controllers"), "session": system.get("session"),
        "games": games.get("games", 0),
        "steam_tools": {s: sum(1 for v in steam.values() if v == s) for s in set(steam.values())},
        "gamescope_tools": len(found.get("gamescope") or {}),
        "seconds": round(time.monotonic() - started, 1),
    }
    log.info("discovery: %s", summary)
    return summary


def status() -> dict:
    row = store.row("SELECT value FROM environment_facts WHERE key='initialized'")
    counts = {r["status"]: r["n"] for r in store.rows("SELECT status, COUNT(*) AS n FROM capabilities GROUP BY status")}
    return {"initialized": float(row["value"]) if row else None, "capabilities": counts}


_index: dict[str, str] = {}
_index_at = 0.0


def load_index(force: bool = False) -> dict[str, str]:
    """path -> status, cached for a minute."""
    global _index, _index_at
    if force or time.monotonic() - _index_at > 60:
        try:
            _index = {r["path"]: r["status"] for r in store.rows("SELECT path, status FROM capabilities")}
        except Exception:  # noqa: BLE001 - no database yet
            _index = {}
        _index_at = time.monotonic()
    return _index


def unsupported(domain: str, tool_name: str) -> bool:
    short = tool_name.split("_", 1)[1] if "_" in tool_name else tool_name
    return load_index().get(f"{domain}/{short}") == "unsupported" and domain == "steam"
