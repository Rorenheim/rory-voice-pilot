"""`python -m voicepilot.cli doctor`: what works on this PC, what doesn't, and what to do about it. Changes nothing."""

from __future__ import annotations

import os
import re
import shutil
import socket

from voicepilot.core import config

OK, NOTE, BAD = "ok", "note", "problem"


def checks() -> list[tuple[str, str, str]]:
    """[(state, what, detail)]"""
    out = []
    for probe in (_models, _cloud, _voice, _session, _accessibility, _steam, _browser, _gamescope, _servers, _tools, _service, _panels):
        try:
            out += probe()
        except Exception as error:  # noqa: BLE001 - one probe must not hide the others
            out.append((BAD, probe.__name__.strip("_"), f"the check itself failed: {type(error).__name__}: {error}"))
    return out


def _models() -> list:
    from voicepilot import cloud
    from voicepilot.core import hardware, llm

    installed = llm.installed_models()
    total, free = hardware.vram()
    out = [(OK, "graphics memory", f"{free:.0f} of {total:.0f} GB free") if total else
           (NOTE, "graphics memory", "no card found; models run on the processor, which is slow")]
    if not installed:
        all_cloud = cloud.active() and str(cloud.settings().get("scope")) == "all"
        return out + [(NOTE, "Ollama", "not running; the cloud model answers everything") if all_cloud else
                      (BAD, "Ollama", f"not reachable at {config.load()['ollama_url']}, or no models. Start it, then: "
                                      "ollama pull qwen3.5:4b")]
    best = hardware.recommended()
    for role in ("agent_model", "agent_model_desktop", "llm_model", "vision_model"):
        name = str(config.load().get(role) or "")
        if not name or role == "agent_model_desktop" and not config.load().get("bigger_model"):
            continue
        state, detail = OK, name
        if name not in installed and f"{name}:latest" not in installed:
            state, detail = BAD, f"{name} is not installed: ollama pull {name}"
        elif best[role] and name != best[role]:
            state, detail = NOTE, f"{name} (your choice; recommended here: {best[role]}, see: models recommend)"
        out.append((state, role, detail))
    return out


def _cloud() -> list:
    from voicepilot import cloud

    s = cloud.status()
    if not s["provider"]:
        return [(OK, "cloud", "off")]
    if not s["active"]:
        return [(BAD, "cloud", f"{s['label']} is chosen but not ready (key, sign-in or address missing)")]
    limit = f", limit ${s['monthly_limit_usd']:.2f}" if s["monthly_limit_usd"] else ", no limit"
    pictures = "sent" if s["send_screenshots"] else "kept on this PC"
    return [(OK, "cloud", f"{s['label']}, {s['model']}; ${s['this_month']['usd']:.2f} this month{limit}; "
                          f"screenshots are {pictures}")]


def _voice() -> list:
    cfg = config.load()
    from voicepilot.voice import stt

    out = []
    wanted = [("speech program", cfg["whisper_bin"]), ("speech model", stt.model_path(cfg))]
    if cfg.get("stt_quality") == "accurate":
        wanted.append(("speech model for second opinions", cfg["whisper_model"]))
    for what, path in wanted:
        out.append((OK if os.path.isfile(path) else BAD, what, os.path.basename(path) if os.path.isfile(path)
                    else f"missing: {path}"))
    from voicepilot.voice import tts

    name = next((v["name"] for v in tts.voices() if v["id"] == tts.current()), "")
    out.append((OK, "spoken answers", name) if name else
               (NOTE, "spoken answers", "no voice installed, Rory answers with text (run ./build.sh)"))
    return out


def _session() -> list:
    from voicepilot.control import session

    now = session.session()
    return [(OK, "session", "Game Mode" if now == "gamescope" else "desktop")]


def _steam() -> list:
    import asyncio

    from voicepilot.integrations.steam_mcp import server

    try:
        found = asyncio.run(server.capabilities())
    except Exception as error:  # noqa: BLE001
        found = {"ok": False, "reason": str(error)}
    if not found.get("ok"):
        if not any(os.path.exists(os.path.expanduser(f"{root}/.cef-enable-remote-debugging"))
                   for root in ("~/.steam/steam", "~/.local/share/Steam")):
            return [(BAD, "Steam", "its local debugging port is off, and Rory controls Steam through it: "
                                   "touch ~/.steam/steam/.cef-enable-remote-debugging, then restart Steam")]
        return [(BAD, "Steam", str(found.get("reason") or found.get("error") or "not reachable"))]
    items = found.get("tools") or {}
    missing = [k for k, v in items.items() if v is False] if isinstance(items, dict) else []
    return [(NOTE if missing else OK, "Steam", "this client lacks: " + ", ".join(missing) if missing else "all functions found")]


def _browser() -> list:
    """Chrome-like browsers tell Rory about a page's text fields only when they were started with one option."""
    import glob

    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(path, "rb") as f:
                args = f.read().decode(errors="replace").replace("\0", " ")
        except OSError:
            continue
        if re.search(r"^\S*/(google/chrome|chromium\S*|brave\S*|microsoft/msedge|vivaldi)\S*/\S+ ", args) and " --type=" not in args \
                and "--headless" not in args and "--remote-debugging-port" not in args:
            if "--force-renderer-accessibility" in args:
                return [(OK, "browser", "tells Rory which text fields a page has")]
            return [(NOTE, "browser", "text fields are only found on a picture, which is slower: scripts/chrome_accessibility.sh, then restart it")]
    return []


def _accessibility() -> list:
    from voicepilot.integrations import a11y

    return [(OK, "accessibility", "apps can name their buttons and fields")] if a11y.alive() else [(NOTE, "accessibility", a11y.GONE)]


def _gamescope() -> list:
    from voicepilot.integrations.gamescope_mcp import server

    if not server._active():
        return [(OK, "Gamescope", "not running (that is normal on the desktop)")]
    state = server.get_display_state()
    return [(OK if state.get("ok") else BAD, "Gamescope", "settings can be read" if state.get("ok") else str(state)[:120])]


def _servers() -> list:
    from voicepilot.agent import tools
    from voicepilot.core import health
    from voicepilot.integrations import mcp_bridge

    tools.load()
    out = []
    for name, link in mcp_bridge.bridge().links.items():
        if link.session is not None:
            out.append((OK, f"{name} server", f"{len(link.tools)} tools"))
        else:
            out.append((NOTE, f"{name} server", health.why(name) or "not needed in this session"))
    return out


def _tools() -> list:
    from voicepilot import capabilities, sdk

    out = [(OK, "tools", f"{sum(1 for t in capabilities.CAPS.values() if t.domain not in ('services', 'plugins'))} built in")]
    out += [(OK if why == "ok" else BAD, f"your tools: {where}", why) for where, why in sdk.loaded.items()]
    return out


def _service() -> list:
    try:
        with socket.create_connection((config.HOST, config.PORT), 0.5):
            return [(OK, "service", f"running on port {config.PORT}")]
    except OSError:
        return [(NOTE, "service", "not running: systemctl --user start voice-pilot")]


def _panels() -> list:
    import importlib.util

    decky = os.path.isdir(os.path.expanduser("~/homebrew/plugins/voice-pilot"))
    out = [(OK, "panel in Decky", "installed" if decky else "not installed (not required)"),
           (OK, "panel in Steam without Decky", str(config.load().get("steam_panel")))]
    has_qt = importlib.util.find_spec("PySide6") is not None
    out.append((OK if has_qt else NOTE, "panel as an app", "python3 -m voicepilot.panel" if has_qt else
                "needs PySide6: pip install PySide6"))
    if not shutil.which("nmcli"):
        out.append((NOTE, "network", "NetworkManager is missing, so Wi-Fi commands don't work"))
    return out


def main() -> int:
    marks = {OK: "  ok     ", NOTE: "  note   ", BAD: "  PROBLEM"}
    found = checks()
    for state, what, detail in found:
        print(f"{marks[state]} {what}: {detail}")
    bad = sum(state == BAD for state, _w, _d in found)
    print(f"\n{bad} problem{'s' if bad != 1 else ''}." if bad else "\nNo problems found.")
    return 1 if bad else 0
