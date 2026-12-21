"""Steam on disk: libraries, installed games, install and userdata paths, running state.

Read-only and works without the Steam UI. The Steam client itself (pages, settings, downloads)
is driven by the Steam MCP server (integrations/steam_mcp).
"""

from __future__ import annotations

import glob
import os
import re

from voicepilot.agent.tools import tool

# Steam's own folder: distribution packages, the older link, Flatpak, Debian and Ubuntu.
_ROOTS = ("~/.local/share/Steam", "~/.steam/steam", "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
          "~/.steam/debian-installation")
STEAM_ROOT = next((p for p in map(os.path.expanduser, _ROOTS) if os.path.isdir(os.path.join(p, "steamapps"))),
                  os.path.expanduser(_ROOTS[0]))


def _vdf_values(text: str, key: str) -> list[str]:
    return re.findall(rf'"{re.escape(key)}"\s+"([^"]*)"', text)


def libraries() -> list[str]:
    try:
        text = open(os.path.join(STEAM_ROOT, "steamapps", "libraryfolders.vdf"), encoding="utf-8").read()
    except OSError:
        return [STEAM_ROOT]
    return [p for p in _vdf_values(text, "path") if os.path.isdir(p)] or [STEAM_ROOT]


def installed() -> list[dict]:
    games = []
    for lib in libraries():
        for manifest in glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf")):
            try:
                with open(manifest, encoding="utf-8", errors="replace") as handle:
                    text = handle.read()
            except OSError:
                continue
            appid = (_vdf_values(text, "appid") or [""])[0]
            name = (_vdf_values(text, "name") or [""])[0]
            folder = (_vdf_values(text, "installdir") or [""])[0]
            flags = (_vdf_values(text, "StateFlags") or ["4"])[0]
            if appid and name:
                games.append({"appid": appid, "name": name, "library": lib,
                              "installed": bool(int(flags) & 4) if flags.isdigit() else True,  # False: still downloading
                              "install_dir": os.path.join(lib, "steamapps", "common", folder),
                              "compatdata": os.path.join(lib, "steamapps", "compatdata", appid)})
    return games


def find_game(name_or_appid: str) -> dict | None:
    want = (name_or_appid or "").lower().replace(" ", "")
    games = installed()
    return next((g for g in games if g["appid"] == want), None) or \
        next((g for g in games if g["name"].lower().replace(" ", "") == want), None) or \
        next((g for g in games if want and want in g["name"].lower().replace(" ", "")), None)


def userdata_dirs(appid: str) -> list[str]:
    return sorted(glob.glob(os.path.join(STEAM_ROOT, "userdata", "*", str(appid))))


@tool("game_status", "game", "Is a game installed and running? Gives app id, install folder, process id, and "
      "whether Game Mode (gamescope) or the desktop is the current session. game = name or app id.",
      {"game": {"type": "string"}}, ["game"])
def game_status(game: str) -> dict:
    from voicepilot.control import session
    from voicepilot.skills import games as running_games

    found = find_game(game)
    if not found:
        return {"ok": False, "error": f"no installed game matches {game}"}
    running = [g for g in running_games.running() if str(g["appid"]) == found["appid"]]
    return {"ok": True, "appid": found["appid"], "name": found["name"], "install_dir": found["install_dir"],
            "running": bool(running), "pid": running[0]["pid"] if running else None,
            "proton": os.path.isdir(found["compatdata"]), "session": session.session()}


@tool("game_hours", "steam", "How many hours a game's main story takes (looked up once, then remembered).",
      {"game": {"type": "string"}}, ["game"])
def game_hours(game: str) -> dict:
    from voicepilot.skills import pick

    return {"ok": True, "hours": pick.hours(game)}
