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
_CONTROLLER = re.compile(r"\b(controllers?|gamepads?)\b", re.I)
_SHOW = re.compile(r"\b(show|list|see|select|open|go to)\b", re.I)
_IN_GAME = re.compile(r"\b(in[- ]game|game settings|pause menu)\b", re.I)
_CHANGE = re.compile(r"\b(change|set|turn|enable|disable|switch|pick|choose|toggle|make|select|use|increase|"
                     r"decrease|raise|lower|different|another)\b", re.I)
_CLOSE = re.compile(r"\b(close|leave|exit|dismiss|hide)\b.+\bsettings?\b|\bsettings?\b.+\b(close|leave|exit)\b", re.I)
_NOT_STEAM = re.compile(r"\b(game|graphics|resolution|discord|telegram|windows|kde|system settings)\b", re.I)
_GAMESCOPE = re.compile(
    r"\b(fps(?:\s*limit)?|frame(?:\s*rate)?\s*limit|scaling filter|upscal(?:e|ing)|fsr|nis|"
    r"sharpness|vrr|variable refresh|tearing|night mode|force composition)\b",
    re.I,
)
_STEAM_HINT = re.compile(
    r"\b(customi[sz]ation|startup movie|wake(?:\s*up)? movie|boot screen|splash screen|screen\s*saver|"
    r"bluetooth|steam input|overlay|notification toasts?|steam cloud|remote play|game recording)\b",
    re.I,
)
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

    if _CLOSE.search(said) and not re.search(r"\b(game|discord|app)\b", said, re.I):
        return _intent("steam_settings", said, target="close", goal="close settings")

    gamescope = _gamescope_intent(said)
    if gamescope:
        return gamescope

    from voicepilot.skills import steam_settings as steam_catalog

    matched = None if "layout" in low else steam_catalog.match_request(said)
    catalog_hit = bool(matched) or (steam_catalog.looks_like_setting(said) and "layout" not in low)
    follow = bool(re.search(r"\b(change|set|select|pick|choose|use|switch)\b.+\b(it|that|this)\b|"
                            r"\b(it|that|this)\b.+\b(to|as)\b|\bnot to\b|\binstead\b", low))
    if matched and matched.get("kind") not in ("", "open") and not _NOT_STEAM.search(said) and (
            _CHANGE.search(said) or follow or re.search(r"\b(to|as)\b", low)):
        return _intent("steam_setting", said, goal=said)
    if (_SETTINGS.search(said) or catalog_hit or _STEAM_HINT.search(said)) and _CHANGE.search(said) \
            and not _NOT_STEAM.search(said):
        return _intent("steam_setting", said, goal=said)
    if catalog_hit and not _NOT_STEAM.search(said):
        tab = steamui.settings_tab(said) or steamui.tab_key(said)
        page_tab = tab in steamui.PAGE_TABS and not _SETTINGS.search(said)
        asked_open = bool(_SHOW.search(said) or _SETTINGS.search(said)
                          or re.search(r"\b(tab|menu|options?|page)\b", low))
        if page_tab:
            pass
        elif _CHANGE.search(said) or follow or re.search(r"\bas my\b", low):
            return _intent("steam_setting", said, goal=said)
        elif tab and asked_open:
            return _intent("steam_settings", said, target=tab, goal=f"open {tab} settings")
        elif matched and matched.get("kind") not in ("", "open"):
            return _intent("steam_setting", said, goal=said)

    from voicepilot.skills import steam_search
    from voicepilot.skills import web as _web

    steam_find = steam_search.parse_request(said)
    if steam_find and not _SETTINGS.search(said):
        return _intent("steam_search", said, target=steam_find["where"], text=steam_find["query"], goal=said)

    web_query = _web.web_query(said)
    if web_query and not _SETTINGS.search(said):
        return _intent("open_website", said, text=web_query, goal=said)

    site = _WEBSITE.match(said)
    if site:
        from voicepilot.skills import web

        target = site.group("target")
        if web.url_for(target) or web.BROWSER_WORDS.match(web.site_name(target)) and _BROWSER.search(target):
            return _intent("open_website", said, target=target)

    tab = steamui.settings_tab(said) or (steamui.tab_key(said) if _SETTINGS.search(said) else "")
    asked_settings = bool(_SETTINGS.search(said) or _STEAM.search(said) and tab)
    asked_controllers = bool(_CONTROLLER.search(said) and "layout" not in low
                             and (_SHOW.search(said) or _SETTINGS.search(said)
                                  or "my controller" in low or "my gamepad" in low))
    if "layout" in low:
        tab = "" if tab == "controller" else tab
    asked_bluetooth = bool(re.search(r"\bbluetooth\b", low) and (_SHOW.search(said) or _SETTINGS.search(said)
                                                                or "devices" in low))
    if asked_bluetooth:
        return _intent("steam_settings", said, target="bluetooth", goal="show bluetooth devices")
    if "layout" not in low and (asked_controllers or (
            tab == "controller" and (_SETTINGS.search(said) or _SHOW.search(said) or _STEAM.search(said)))):
        goal = "show connected controllers" if re.search(r"\b(show|list|connected)\b", low) else "open controller settings"
        return _intent("steam_settings", said, target="controller", goal=goal)
    if tab and (_SHOW.search(said) or _SETTINGS.search(said) or re.search(r"\b(tab|menu|options?|page)\b", low)):
        return _intent("steam_settings", said, target=tab, goal=f"open {tab} settings")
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


def _gamescope_intent(said: str) -> dict | None:
    if not _GAMESCOPE.search(said):
        return None
    if re.search(r"\b(game settings|in[- ]game graphics|resolution)\b", said, re.I):
        return None
    low = said.lower()
    target = ""
    if re.search(r"\b(fps|frame(?:\s*rate)?\s*limit)\b", low):
        target = "fps limit"
    elif re.search(r"\b(scaling filter|upscal(?:e|ing)|fsr|nis|linear|nearest|pixel)\b", low):
        target = "scaling filter"
    elif re.search(r"\b(scaler|integer scaling|fit|fill|stretch)\b", low) and "filter" not in low:
        target = "scaler"
    elif "sharpness" in low:
        target = "sharpness"
    elif re.search(r"\b(vrr|variable refresh)\b", low):
        target = "vrr"
    elif "tearing" in low:
        target = "tearing"
    elif "night mode" in low:
        target = "night mode"
    elif "force composition" in low:
        target = "force composition"
    elif re.search(r"\bhdr\b", low) and re.search(r"\b(game mode|gamescope)\b", low):
        target = "hdr"
    if not target:
        return None
    value = said
    if re.search(r"\b(off|disable|disabled|unlimited|no limit)\b", low):
        value = "off"
    elif re.search(r"\b(on|enable|enabled)\b", low):
        value = "on"
    number = re.search(r"(\d+(?:\.\d+)?)", said)
    if number and target in ("fps limit", "sharpness"):
        value = number.group(1)
    for name in ("fsr", "nis", "linear", "nearest", "pixel", "auto", "integer", "fit", "fill", "stretch"):
        if re.search(rf"\b{name}\b", low):
            value = name
            break
    return _intent("gamescope", said, target=target, text=value, goal=said)
