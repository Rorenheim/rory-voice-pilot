"""docs/game-mode-coverage.md: every settings page, submenu, Steam area and Gamescope feature, and how it is tested.

python3 -m voicepilot.bench.coverage > docs/game-mode-coverage.md

tests/test_coverage.py fails when a row has no simulated request, or when a Steam or Gamescope tool can't be reached.
"""

from __future__ import annotations

import json
import os
import re

PACKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOT_AUTOMATED = {"Security": "account security is left to you", "Family": "family settings are left to you"}

# Tools the planner doesn't need by name, and why.
INDIRECT = {
    "gamescope_verify_configuration": "used after a change", "gamescope_get_sessions": "used to find the session",
    "gamescope_get_active_session": "used to find the session", "gamescope_get_application": "gamescope_get_focus says the same",
    "steam_capabilities": "used by the setup scan", "steam_cancel_launch": "steam_close stops a launch too",
    "steam_list_settings": "steam_read_setting finds a setting by name", "steam_last_screenshot": "the media page shows them",
    "steam_list_startup_movies": "the Customization page lists them",
    **dict.fromkeys(("gamescope_capture_screenshot", "gamescope_click", "gamescope_press", "gamescope_key", "gamescope_type_text"),
                    "for other MCP clients; Rory's own screen and typing tools do the same"),
}
AREAS = {
    "home": "steam_page", "game page": "steam_page", "library view": "steam_library_view", "collections": "steam_collection",
    "search": "steam_search", "wishlist": "steam_page", "downloads": "steam_download", "friends": "steam_friends",
    "media": "steam_page", "notifications": "steam_notifications", "quick access": "steam_side_menu",
    "steam menu": "steam_side_menu", "power": "power", "client": "steam_client", "state": "steam_state",
}
READS = {"read_app": "app", "read_effects": "effects", "read_fps": "performance", "read_hdr": "hdr", "read_hz": "picture",
         "read_limit": "picture", "read_modes": "modes", "read_peak": "hdr", "read_vrr": "picture"}


def requests() -> dict[str, list[str]]:
    """What is covered -> the simulated requests for it."""
    from voicepilot.bench.sim_gamemode import GAMEMODE

    out: dict[str, list[str]] = {}
    for task in GAMEMODE:
        for tag in task.get("covers") or ():
            out.setdefault(tag, []).append(task["name"])
    return out


def rows() -> list[tuple[str, str, str, str]]:
    """(tag, what it is, the tool, how the result is checked)"""
    from voicepilot import capabilities

    with open(os.path.join(PACKAGE, "bench", "steam_settings.json"), encoding="utf-8") as handle:
        tabs = json.load(handle)["tabs"]
    from unittest import mock

    from voicepilot.skills import steam_settings, steamdom

    with mock.patch.object(steamdom, "load_catalog", lambda: {"tabs": tabs}):
        entries = steam_settings.entries()
    out = []
    for e in entries:
        if e["tab"] in NOT_AUTOMATED or e["kind"] not in ("tab", "submenu"):
            continue
        name = e["name"] if e["kind"] == "tab" else f"{e['tab']}/{e['name']}"
        out.append((f"{e['kind']}:{name}", name.replace("/", " > "), "steam_page, steam_setting, steam_setting_value",
                    "Steam shows that page; the control has the new value"))
    out += [(f"steam:{area}", area, tool, "Steam's page, menu or list is read back") for area, tool in AREAS.items()]
    out += [(f"gamescope:{name}", name.replace("_", " "), "display_tune", "the value is read back") for name in capabilities._TUNE]
    out += [("gamescope:hdr", "hdr", "display_set, display_tune", "the value is read back"),
            ("gamescope:refresh", "refresh rate", "display_set", "the value is read back"),
            ("gamescope:resolution", "resolution of the game", "display_set", "the value is read back"),
            ("gamescope:focus", "switch between running apps", "window_focus", "the app in front is read back"),
            ("gamescope:convar", "gamescope's own options", "display_option", "gamescope can't tell them back: unverified"),
            ("gamescope:read_options", "which options there are", "display_option", "asked from gamescope")]
    out += [(f"gamescope:{name}", name.replace("read_", "tell: ").replace("_", " "), f"display_state ({about})", "asked from gamescope")
            for name, about in READS.items()]
    return out


def tools() -> dict[str, bool]:
    """Every tool of the Steam and Gamescope servers -> whether anything a request can use calls it."""
    used = ""
    for folder, _dirs, files in os.walk(PACKAGE):
        if "bench" in folder or "_mcp" in folder:
            continue
        for name in files:
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    used += handle.read()
    patterns = [re.sub(r"\\\{\w+\\\}", r"\\w+", re.escape(m)) for m in re.findall(r"f\"((?:steam|gamescope)_[^\"]*\{\w+\}[^\"]*)\"", used)]
    out = {}
    for server in ("steam", "gamescope"):
        with open(os.path.join(PACKAGE, "integrations", f"{server}_mcp", "server.py"), encoding="utf-8") as handle:
            code = handle.read()
        for name in re.findall(r"^@server\.tool[^\n]*\n(?:@[^\n]*\n)*(?:async )?def (\w+)", code, re.M):
            full = f"{server}_{name}"
            out[full] = bool(re.search(rf"[\"']{full}[\"']", used)) or any(re.fullmatch(p, full) for p in patterns)
    return out


def markdown() -> str:
    tested = requests()
    lines = ["# What Rory can do in Game Mode, and how it is tested", "",
             "Made by `python3 -m voicepilot.bench.coverage`. Simulated tests are requests in `voicepilot/bench/sim_gamemode.py`. "
             "The live test is `voicepilot/bench/live_gamemode.py`, started by hand on a TV.", "",
             "| Area | What | Tool | Done means | Simulated requests |", "|---|---|---|---|---|"]
    kinds = {"tab": "Settings page", "submenu": "Settings submenu", "steam": "Steam", "gamescope": "Gamescope"}
    for tag, what, tool, check in rows():
        lines.append(f"| {kinds[tag.split(':')[0]]} | {what} | {tool} | {check} | {len(tested.get(tag, []))} |")
    lines += ["", "Left out on purpose: " + "; ".join(f"{k} ({v})" for k, v in NOT_AUTOMATED.items())
              + "; purchases, account and passwords, and playing a game for you.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    print(markdown())
