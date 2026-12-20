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
_CHANGE = re.compile(r"\b(change|set|turn|enable|disable|switch|pick|choose|toggle|make|select|use|increase|"
                     r"decrease|raise|lower|different|another)\b", re.I)
_NOT_STEAM = re.compile(r"\b(game|graphics|resolution|fps|discord|telegram|windows|kde|system settings)\b", re.I)
_WEBSITE = re.compile(r"^(?:please\s+)?(?:open|go to|visit|navigate to|take me to|load|bring up)\s+(?P<target>.+?)[.!?]?$",
                      re.I)
_LAUNCH = re.compile(r"^(?:please\s+)?(?:open|launch|start|run|play|fire up)\s+(?:the\s+|my\s+)?(?P<name>[\w' :.-]{2,40}?)"
                     r"(?:\s+app|\s+game)?[.!?]?$", re.I)
_BROWSER = re.compile(r"\b(browser|internet)\b", re.I)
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

    if re.fullmatch(r"(?:please\s+)?(?:open|launch|start|show)\s+(?:the\s+|my\s+)?(?:kde\s+)?system settings[.!?]?", low):
        return _intent("open_app", said, app="System Settings")

    if _SETTINGS.search(said) and _CHANGE.search(said) and not _NOT_STEAM.search(said):
        return _intent("steam_setting", said, goal=said)

    from voicepilot.skills import web as _web

    if _web.SEARCH.match(said) and not _SETTINGS.search(said):
        return _intent("open_website", said, text=_web.SEARCH.match(said).group("query"), goal=said)

    site = _WEBSITE.match(said)
    if site:
        from voicepilot.skills import web

        target = site.group("target")
        if web.url_for(target) or web.BROWSER_WORDS.match(web.site_name(target)) and _BROWSER.search(target):
            return _intent("open_website", said, target=target)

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
    if page and not re.search(r"\b(folder|file|files|directory|dolphin|explorer)\b", said, re.I):
        target = page.group(2).lower()
        return _intent("open_steam", said, target=target, goal=said)

    launch = _LAUNCH.match(said)
    if launch:
        from voicepilot.skills import desktop, games

        name = re.sub(r"\s+(there|in there|in it|for me|now|please)$", "", launch.group("name"), flags=re.I)
        options = games.candidates(name)
        if options and options[0]["score"] >= 1.0:
            return _intent("open_game", said, game=options[0]["name"])
        if desktop.resolve_app(name) is not None:
            return _intent("open_app", said, app=name)

    if re.fullmatch(r"(open|show)\s+(steam\s+)?settings\.?", low):
        return _intent("steam_settings", said, target="settings", goal="open settings")
    return None
