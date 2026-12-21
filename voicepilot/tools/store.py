"""JSON packs for installed games and a few desktop apps."""

from __future__ import annotations

import json
import logging
import os
import re

from voicepilot.core import config

log = logging.getLogger("voicepilot")

TOOLS_DIR = os.path.join(config.HOME, ".local", "share", "voice-pilot", "tools")
GAMES_DIR = os.path.join(TOOLS_DIR, "games")
APPS_DIR = os.path.join(TOOLS_DIR, "apps")


def _safe(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z_-]", "", name or "") or "unknown"


def game_path(appid: str) -> str:
    return os.path.join(GAMES_DIR, f"{_safe(appid)}.json")


def app_path(name: str) -> str:
    return os.path.join(APPS_DIR, f"{_safe(name).lower()}.json")


def _read(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    os.replace(tmp, path)


def load_game(appid: str) -> dict:
    return _read(game_path(appid))


def save_game(pack: dict) -> None:
    appid = str(pack.get("appid") or "")
    if appid:
        _write(game_path(appid), pack)


def load_app(name: str) -> dict:
    return _read(app_path(name))


def save_app(pack: dict) -> None:
    name = str(pack.get("id") or pack.get("name") or "")
    if name:
        _write(app_path(name), pack)


def list_game_packs() -> list[dict]:
    if not os.path.isdir(GAMES_DIR):
        return []
    packs = []
    for filename in sorted(os.listdir(GAMES_DIR)):
        if filename.endswith(".json"):
            pack = _read(os.path.join(GAMES_DIR, filename))
            if pack.get("appid"):
                packs.append(pack)
    return packs


def thin_game(game: dict) -> dict:
    return {
        "appid": str(game.get("appid") or ""),
        "name": str(game.get("name") or ""),
        "kind": "game",
        "pause": "",
        "menu_keys": [],
        "screens": [],
        "actions": [],
    }


def ensure_packs() -> None:
    """Create missing thin packs for installed games and the Discord/Telegram app packs."""
    from voicepilot.skills import games
    from voicepilot.tools.seed import APP_PACKS, GAME_GUIDES

    try:
        installed = games.installed()
    except Exception:  # noqa: BLE001 - Steam library may be unavailable in tests
        log.exception("tools: could not list installed games")
        installed = []
    for game in installed:
        current = load_game(game["appid"])
        guide = GAME_GUIDES.get(str(game["appid"]))
        if guide:
            merged = thin_game(game)
            merged.update(guide)
            merged["appid"] = str(game["appid"])
            merged["name"] = game["name"]
            save_game(merged)
        elif not current:
            save_game(thin_game(game))
        elif current.get("name") != game["name"]:
            current["name"] = game["name"]
            save_game(current)
    for pack in APP_PACKS:
        if not load_app(pack["id"]):
            save_app(pack)
