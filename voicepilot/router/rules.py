"""Obvious spoken commands that should never wait for a model."""

from __future__ import annotations

import re

from voicepilot.skills import steamui

_VOLUME = re.compile(r"\b(volume|mute|unmute|louder|quieter)\b", re.I)
_SCREENSHOT = re.compile(r"\b(screenshot|screen shot|capture the screen)\b", re.I)
_PAD = re.compile(
    r"\b(press|hit|push|tap|hold)\b.+\b(a|b|x|y|start|select|back|guide|lb|rb|lt|rt|"
    r"button|any)\b|\bpress any\b|\b(dpad|d-pad|left stick|right stick)\b",
    re.I,
)
_SETTINGS = re.compile(r"\bsettings?\b", re.I)
_STEAM = re.compile(r"\bsteam\b", re.I)
_CONTROLLER = re.compile(r"\bcontrollers?\b", re.I)
_SHOW = re.compile(r"\b(show|list|display|see|select|open|go to)\b", re.I)
_IN_GAME = re.compile(r"\b(in[- ]game|game settings|pause menu)\b", re.I)
_PAGE = re.compile(
    r"\b(open|show|go to)\b.+\b(library|friends|downloads|store|big picture|screenshots|news)\b",
    re.I,
)


def _intent(action: str, said: str, **fields) -> dict:
    data = {"action": action, "game": "", "text": "", "goal": "", "app": "", "target": "", "contact": ""}
    data.update(fields)
    data["goal"] = data.get("goal") or said
    return data


def match(text: str) -> dict | None:
    said = (text or "").strip()
    if not said:
        return None
    low = said.lower()

    if _SCREENSHOT.search(said) and not _SETTINGS.search(said):
        return _intent("screenshot", said)

    if _PAD.search(said) and not _SETTINGS.search(said) and not _CONTROLLER.search(said):
        return _intent("gamepad", said, goal=said)

    if _VOLUME.search(said) and not _SETTINGS.search(said) and not _IN_GAME.search(said):
        goal = "mute" if re.search(r"\bmute\b", low) and "unmute" not in low else ""
        if re.search(r"\bunmute\b", low):
            goal = "unmute"
        elif re.search(r"\b(decrease|lower|quieter|down)\b", low):
            goal = "decrease"
        elif re.search(r"\b(increase|raise|louder|up)\b", low):
            goal = "increase"
        elif re.search(r"\b(set|to)\b", low):
            goal = "set"
        amount = ""
        found = re.search(r"(\d+(?:\.\d+)?)\s*%?", said)
        if found:
            amount = found.group(1)
        return _intent("set_volume", said, goal=goal or said, text=amount)

    if _IN_GAME.search(said):
        return None

    tab = steamui.tab_key(said)
    asked_settings = bool(_SETTINGS.search(said) or _STEAM.search(said) and tab)
    asked_controllers = bool(_CONTROLLER.search(said) and (_SHOW.search(said) or _SETTINGS.search(said) or "my controller" in low))
    if asked_controllers or (tab == "controller" and (_SETTINGS.search(said) or _SHOW.search(said) or _STEAM.search(said))):
        goal = "show connected controllers" if re.search(r"\b(show|list|connected)\b", low) else "open controller settings"
        return _intent("steam_settings", said, target="controller", goal=goal)
    if asked_settings or (tab and _SETTINGS.search(said)):
        if tab:
            return _intent("steam_settings", said, target=tab, goal=f"open {tab} settings")
        return _intent("steam_settings", said, target="settings", goal="open settings")
    if tab and _SETTINGS.search(said):
        return _intent("steam_settings", said, target=tab, goal=f"open {tab} settings")

    page = _PAGE.search(said)
    if page:
        target = page.group(2).lower()
        return _intent("open_steam", said, target=target, goal=said)

    if re.fullmatch(r"(open|show)\s+(steam\s+)?settings\.?", low):
        return _intent("steam_settings", said, target="settings", goal="open settings")
    return None
