"""Which tools fit a step best, from the context: one table of weights, no routing.

Every tool stays available. The scores do two things: the best ones are named to the planner, and a planned step that
scores clearly lower than another tool is questioned once. The planner may keep its choice.
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

W = {
    "place": 2.0,       # the tool belongs to what is in front
    "named": 4.0,       # the user named the place: outweighs what is in front
    "exact": 6.0,       # a known Steam page or setting has exactly this name (times how well it fits)
    "words": 3.0,       # the step's words are in the tool's own name, options or description
    "sets": 1.0,        # sets the value and reads it back
    "opens": 0.5,       # only opens the page
    "by_hand": -1.5,    # looks and clicks
    "continues": 1.0,   # works on the page the last step opened
    "free_form": 6.0,   # clicking, typing, searching: that is work on the screen
    "failed": -5.0,     # did not work in this task
}
CLEARLY = 4.0           # how much better another tool must fit before a step is questioned

PLACES = {"steam": ("steam", "display"), "game": ("games", "display"), "web": ("web", "typing"), "app": ("apps", "typing", "screen")}
_BY_HAND = {"screen_task", "ui_click", "ui_look"}
_TYPING = {"type_text", "press_keys", "ui_type"}
_FREE = re.compile(r"\b(click|tap|press|type|enter|write|clear|erase|scroll|select|pick|choose|search (?:for|box|field|bar))\b", re.I)
_OPEN = re.compile(r"\b(open|go(?: back)? to|show|bring up|take me|pull up|get (?:me )?(?:in)?to|head|jump|switch to|check|settings|page|menu|tab)\b", re.I)
_BROWSERS = re.compile(r"firefox|chrom|brave|browser|vivaldi|edge", re.I)
_STOP = {"the", "and", "for", "with", "this", "that", "can", "you", "please", "make", "turn", "put", "set", "get", "what", "from",
         "one", "its", "just", "now", "then", "back", "game", "games", "steam", "open", "show", "user", "only", "when"}


_SETS = re.compile(r"^\W*(?:(?:and|then|please|just|can you|could you|uh+m?)\W+)*(set|turn|switch|change|make|enable|disable|put|don'?t|never|stop|allow|use)\b", re.I)


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(w) > 2 and w not in _STOP:
            out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return out


def front(snap: dict) -> str:
    """What is in front: "steam", "game", "web" or "app"."""
    focused = snap.get("focused")
    app = str(focused.get("app") or focused.get("title") or focused.get("name") or "") if isinstance(focused, dict) else str(focused or "")
    if _BROWSERS.search(app):
        return "web"
    if snap.get("session") == "gamescope":
        if snap.get("running_game") and "steam" not in app.lower():
            return "game"
        return "steam" if "steam" in app.lower() or not app else "app"
    return "game" if snap.get("running_game") and str(snap["running_game"]).lower() in app.lower() else \
        "steam" if "steam" in app.lower() else "app"


def _named(text: str, snap: dict) -> str:
    said = (text or "").lower()
    game = str(snap.get("running_game") or "").lower()
    if re.search(r"\b(in|of|on) steam\b|\bsteam'?s?\b.*\bsettings?\b", said):
        return "steam"
    if re.search(r"\bin[- ]?(the )?game\b|\bthe game'?s\b", said) and "in game page" not in said or game and game in said:
        return "game"
    return "web" if re.search(r"\b(website|web ?page|browser)\b", said) else ""


def _catalog(text: str) -> dict[str, tuple[float, dict, str]]:
    """What Steam itself calls these words: tool -> (0..1, its arguments, the name on screen)."""
    from voicepilot.skills import steam_settings

    out: dict = {}
    try:
        page = steam_settings.page_named(text) if _OPEN.search(text) else None
        if page is not None:
            args = {"page": "settings", "tab": page["tab"].lower()}
            if page["kind"] == "submenu":
                args["submenu"] = page["name"]
            out["steam_page"] = (1.0, args, steam_settings.where(page))
        best = steam_settings.lookup(text, 1)
        if best and best[0][1]["kind"] not in ("tab", "submenu"):
            score, entry = best[0]
            if not settings_named(text):  # "volume to 30" is the TV's volume, not the slider in Steam's settings
                score /= 2
            out["steam_setting"] = (score, {"change": text}, steam_settings.where(entry))
            out["steam_setting_value"] = (score, {"setting": entry["name"]}, steam_settings.where(entry))
    except Exception:  # noqa: BLE001 - no catalog: the other signals still count
        log.exception("priority: could not look into Steam's settings")
    return out


_OURS = set("hdr sdr vrr fps limit night mode brightness low latency tearing scaling sharpness vibrance color underscan blur reshade "
            "composite overlay performance volume".split())


def settings_named(text: str) -> list[dict]:
    """The settings of Steam the words name, at most three. Names of one everyday word ("Volume", "Start") and what
    Gamescope has a tool for ("Color Vibrance") prove nothing by themselves."""
    from voicepilot.skills import steam_settings as catalog

    try:
        said = catalog._content(text)
        out = []
        for score, e in catalog.lookup(text, 8):
            own = set(catalog._content(e["name"]))
            whole = set(catalog._words(e["name"])) - {"enable"}
            by_name = len(whole) > 1 and whole <= set(catalog._words(text))  # "Steam Cloud", "Sleep after"
            if e["kind"] in ("tab", "submenu", "button") or score < 0.75 or len(own) < 2 and not by_name:
                continue
            if any(catalog._same(w, s) for w in own - _OURS for s in said) and e["name"] not in [o["name"] for o in out]:
                out.append(e)
        return out[:3]
    except Exception:  # noqa: BLE001 - no catalog: the other signals still count
        log.exception("priority: could not look into Steam's settings")
        return []


_LEAVES = re.compile(r"\b(close|quit|exit|kill|leave|stop)\b", re.I)


def _place(text: str, snap: dict) -> str:
    """What is in front when this gets done: once the game is closed, that is Steam."""
    here = front(snap)
    return "steam" if here == "game" and _LEAVES.search(text) else here


def is_ours(text: str) -> bool:
    """Volume, HDR, the FPS limit and so on belong to the TV's own tools, unless Steam's settings are meant."""
    from voicepilot.skills import steam_settings as catalog

    said = set(catalog._words(text))
    return bool(said & {"volume", "hdr", "fps", "vrr"}) and not said & {"steam", "setting", "microphone"} and not settings_named(text)


def scores(text: str, tools: list, snap: dict, outcomes: list = ()) -> dict[str, float]:
    """How well each tool fits this step, by name."""
    here, named = _place(text, snap), _named(text, snap)
    words, known = _words(text), _catalog(text)
    free = bool(_FREE.search(text)) and not known.get("steam_page")
    on_settings = str(snap.get("steam_page") or "").startswith("settings")
    failed = {o["tool"] for o in outcomes if not o["ok"]}
    common: dict[str, int] = {}
    own = {}
    for t in tools:
        choices = " ".join(str(v) for spec in (t.params or {}).values() for v in spec.get("enum") or [])
        own[t.name] = _words(f"{t.name.replace('_', ' ')} {choices.replace('_', ' ')} {t.description}")
        for w in own[t.name]:
            common[w] = common.get(w, 0) + 1
    out = {}
    for t in tools:
        traits = t.traits or ()
        by_hand = t.name in _BY_HAND or "screen" in traits
        score = 0.0
        if t.domain in PLACES.get(here, ()):
            score += W["place"]
        if named and t.domain in PLACES[named]:
            score += W["named"]
        if t.name in known and not (named == "game" or here == "game" and named != "steam"):
            score += W["exact"] * max(0.0, 2 * known[t.name][0] - 1)  # half of the name proves nothing
        hits = words & own[t.name]
        if hits:
            score += W["words"] * sum(1 / common[w] ** 0.5 for w in hits) / max(1, len(words)) ** 0.5
        score += W["by_hand"] if by_hand else W["opens"] if "opens" in traits else W["sets"] if t.permission != "read" else 0
        if free and (by_hand or t.name in _TYPING):
            score += W["free_form"]
        if on_settings and t.name in ("steam_setting", "steam_setting_value"):
            score += W["continues"]
        if t.name in failed:
            score += W["failed"]
        out[t.name] = round(score, 2)
    return out


def best(found: dict[str, float], n: int = 3) -> list[tuple[str, float]]:
    return sorted(found.items(), key=lambda row: -row[1])[:n]


def hint(text: str, tools: list, snap: dict, outcomes: list = ()) -> str:
    """One line for the planner. It goes with the request, not into the tool list: reordering that list for every
    request would make the local model read all of it again each time."""
    known = {k: v for k, v in _catalog(text).items() if v[0] >= 0.75 and any(t.name == k for t in tools)}
    found = scores(text, tools, snap, outcomes)
    top = best(found)
    log.info("priority: %s", ", ".join(f"{n} {s}" for n, s in top))
    where = {"steam": "Steam", "game": f"the game {snap.get('running_game') or ''}".strip(), "web": "a web page", "app": "an app"}[front(snap)]
    fit = [n for n, s in top if s >= 4]
    line = f"In front: {where}." + (f" Tools that fit the words best: {', '.join(fit)}." if fit else "")
    if "steam_page" in known and found.get("steam_page", 0) > W["exact"]:
        line += f" Steam has a settings page {known['steam_page'][2]}."
    at, named = _place(text, snap), _named(text, snap)
    if named != "game" and (at != "game" or named == "steam"):
        own = settings_named(text)
        if own:
            line += (" Steam itself has " + ", ".join(f'"{e["name"]}" ({e["tab"]} settings)' for e in own)
                     + ": steam_setting changes it, steam_setting_value tells it.")
    return line + "\n"


_JUST_SETTINGS = re.compile(r"^\W*(?:\w+\W+){0,4}?(?:open|go(?: back)? to|show|bring up|take me to|pull up|into)\W+(?:(?:the|my|me|steam|steam's)\W+)*settings\W*$", re.I)


_LEAD = r"^\W*(?:(?:and|then|now|please|just|can you|could you|uh+m?)\W+)*"
_GO = r"(?:open|(?:go )?back to|go to|take me back to|show|bring up|take me to|pull up|check|head to|jump to|switch to|get (?:me )?(?:in)?to)\W+"
_PAGES = ("home", "library", "store", "wishlist", "downloads", "friends", "media", "news", "profile")


def asked_page(text: str) -> dict | None:
    """The page of Steam these words ask for and nothing else: "go back to Display", "then library settings", "open the
    store". One more word that isn't its name, and it is the planner's business."""
    from voicepilot.skills import steam_settings as catalog

    lead = re.match(_LEAD + f"({_GO})?" + r"(?:(?:up|the|my|me|steam|steam's)\W+)*", text or "", re.I)
    rest = (text or "")[lead.end():].strip(" .,!?")
    name = re.sub(r"\W*\b(?:settings?|page|menu|tab)$", "", rest, flags=re.I)
    settings = bool(re.search(r"\bsettings?$", rest, re.I))
    if not lead.group(1) and not settings:
        return None
    if not name:
        return {"page": "settings"} if settings else None
    if not settings and name.lower() in _PAGES:
        return {"page": name.lower()}
    said = catalog._words(name)
    fit = [e for e in catalog.entries() if e["kind"] in ("tab", "submenu") and catalog._words(e["name"]) == said]
    fit = [e for e in fit if e["kind"] == "tab"] or fit
    if len(fit) != 1:
        return None
    out = {"page": "settings", "tab": fit[0]["tab"].lower()}
    return out if fit[0]["kind"] == "tab" else {**out, "submenu": fit[0]["name"]}


_LASTS = re.compile(r"\bto (?:about |around )?(?:\d+|an?|one|two|three|five|ten|fifteen|twenty|thirty|half an) (?:min|hour|sec)", re.I)  # "to 2 hours", not "in 2 hours"
_CAP = re.compile(r"\b(?:cap|limit)\w*\b.*?\b(\d{2,3})\b|\b(\d{2,3}) ?fps\b", re.I)


_TO_GAME = re.compile(_LEAD + r"(?:switch|go|take me|bring me|get me|get|jump)\W+(?:back )?(?:in)?to (?:the|my) game\W*$", re.I)


def _in_game_mode(name: str, args: dict, text: str, snap: dict, names: set) -> tuple:
    """What the words say about the TV itself, with a game in front or not."""
    if name == "display_tune":
        setting, value = str(args.get("setting") or ""), str(args.get("value") or "")
        if "=" in value and "display_option" in names:  # hdr, "mura_correction=false": an option with a longer name
            more, _, value = value.partition("=")
            return "display_option", {"action": "set", "name": f"{setting}_{more.strip()}", "value": value.strip()}
        if setting != "composite" and re.search(r"\bcomposit(?:e|ion|ing)\b", text, re.I):
            return name, {"setting": "composite", "value": "off" if re.search(r"\b(stop|don'?t|no|off|disable|without)\b", text, re.I) else "on"}
    if name in ("game_controls", "ui_click", "screen_task"):
        from voicepilot.capabilities import needs

        return needs.on_screen(args, text) or (name, args)
    running = str(snap.get("running_game") or "")
    if running and "window_focus" in names and name != "window_focus" and _TO_GAME.search(text) and front(snap) != "game":
        return "window_focus", {"name": running}
    if name == "game_launch" and running and _words(str(args.get("game"))) == _words(running) and "window_focus" in names \
            and re.search(r"\b(switch|back|go|return|show|bring)\b", text, re.I) and not re.search(r"\b(re)?(start|launch)", text, re.I):
        return "window_focus", {"name": running}  # it runs already: to the front, not started again
    cap = _CAP.search(f"{text} ")
    if name == "game_setting" and cap and "display_tune" in names and _named(text, {}) != "game" \
            and re.search(r"fps|frame|cap", f"{args.get('setting')} {text}", re.I):
        return "display_tune", {"setting": "fps_limit", "value": cap.group(1) or cap.group(2)}
    if name in ("steam_friends", "steam_notifications", "steam_side_menu") and "steam_page" in names \
            and re.match(_LEAD + r"(?:open|show|pull up|bring up)\W+(?:(?:me|up|the|my|steam)\W+)*friends?(?: list)?\W*$", text, re.I):
        return "steam_page", {"page": "friends"}
    if name == "steam_notifications" and "steam_side_menu" in names and re.match(_LEAD + r"(?:open|show|pull up|bring up)\b.*\bnotif", text, re.I):
        return "steam_side_menu", {"menu": "quick_access", "tab": "notifications"}  # to see them, not to be told
    return name, args


def ordered(text: str) -> bool:
    """The words set one of Steam's own settings, by its name: "never dim the display", "set sleep to 2 hours"."""
    from voicepilot.skills import steam_settings as catalog

    best = catalog.lookup(text, 1)
    if not best or best[0][1]["kind"] in ("tab", "submenu"):
        return False
    if _LASTS.search(text) and best[0][0] >= 0.6 and best[0][1]["name"].endswith("after"):
        return True  # "the dimming to 15 minutes": only a setting that takes a time can be meant
    if best[0][1]["kind"] == "toggle" and re.match(_LEAD + r"(?:show|display|hide)\b(?!\W+me\b)", text, re.I):
        own = [w for w in catalog._content(best[0][1]["name"]) if w not in ("display", "show")]  # "show download rates in bits per second" is that switch
        return len(own) > 2 and all(any(catalog._same(w, s) for s in catalog._words(text)) for w in own)
    return best[0][0] >= 0.9 and bool(_SETS.search(text)) and bool(settings_named(text))


def _in_steam(name: str, args: dict, text: str, names: set, reads: bool, domain: str = "") -> tuple:
    """A page or a setting of Steam that is named outright."""
    if name == "steam_page" and args.get("page") == "settings" and not re.search(r"\b(settings?|options?|menu|tab)\b", text, re.I) \
            and re.match(_LEAD + _GO, text, re.I) and re.search(r"\b(screenshots|recordings|clips)\b", text, re.I):
        return "steam_page", {"page": "media"}  # the pictures themselves, not what is set about them
    page = asked_page(text)
    if page is not None and (name in _ON_THE_WAY - {"steam_side_menu"} or name in ("steam_setting_value", "steam_back", "steam_state")
                             or name == "steam_side_menu" and page["page"] == "settings" and re.search(r"\bsettings?\b", text, re.I)):
        return "steam_page", page
    if "steam_setting" in names and not name.startswith("steam_setting"):
        if (reads and name != "steam_setting_value" or domain == "audio" or name in _ON_THE_WAY or name in ("power", "display_tune") and _LASTS.search(text)) and ordered(text):
            return "steam_setting", {"change": text}
    return name, args


def settle(steps: list, words: list[str], tools: list, snap: dict, request: str) -> list:
    """Where the words leave no choice, the step follows them: a settings page that is asked for by its name gets
    opened, and a value that is to be set gets set. Everything else stays the planner's decision."""
    names = {t.name for t in tools}
    by_name = {t.name: t for t in tools}
    if snap.get("session") == "gamescope":
        for i, ((name, args), text) in enumerate(zip(steps, words)):
            new = _in_game_mode(name, args, text or request, snap, names)
            if new != (name, args):
                log.info("priority: %s became %s for %r", name, new, text)
                steps = [*steps[:i], new, *steps[i + 1:]]
    if "steam_page" not in names or _place(request, snap) == "game" and _named(request, snap) != "steam":
        return steps
    out = []
    for (name, args), text in zip(steps, words):
        new = _in_steam(name, args, text or "", names, name in by_name and by_name[name].only_reads(args),
                        by_name[name].domain if name in by_name else "")
        if new != (name, args):
            log.info("priority: %s became %s for %r", name, new, text)
            out.append(new)
            continue
        page = _catalog(text).get("steam_page") if text and re.search(r"\bsettings?\b", text, re.I) else None
        if name.startswith("steam_setting"):
            if name == "steam_setting_value" and "steam_setting" in names and ordered(text or ""):
                new = ("steam_setting", {"change": text})
            elif name == "steam_setting_value" and (_SETS.search(text or "") or text and _SETS.search(request)) \
                    and "steam_setting" in names and settings_named(text):
                new = ("steam_setting", {"change": text})
        elif name == "display_tune" and text and "steam_setting" in names and settings_named(text) \
                and not set(str(args.get("setting")).split("_")) & set(re.findall(r"[a-z]+", text.lower())):
            new = ("steam_setting", {"change": text})  # "turn on reduce motion" is not night mode
        elif name == "game_profile" and args.get("action") == "list" and "display_state" in names \
                and not re.search(r"\b(profiles?|always|every time|whenever|each time)\b", text or request, re.I):
            new = ("display_state", {"about": "picture"})  # what is set now, not what a game always gets
        elif name in _ON_THE_WAY and page is not None and not _named(text, snap) == "game":
            new = ("steam_page", page[1])
        elif name in _ON_THE_WAY and _JUST_SETTINGS.search(text or ""):
            new = ("steam_page", {"page": "settings"})
        if new != (name, args):
            log.info("priority: %s became %s for %r", name, new, text)
        out.append(new)
    return _with_submenu(out, request)


def _with_submenu(steps: list, request: str) -> list:
    """"Go to internet and open other network": the page inside the tab is part of what was asked."""
    from voicepilot.skills import steam_settings as catalog

    said = set(catalog._words(request))
    inner = [e for e in catalog.entries() if e["kind"] == "submenu" and len(own := set(catalog._words(e["name"]))) > 1 and own <= said]
    if len(inner) != 1 or not _OPEN.search(request) or any(a.get("submenu") for _n, a in steps):
        return steps
    tab = inner[0]["tab"].lower()
    at = [i for i, (n, a) in enumerate(steps) if n == "steam_page" and a.get("page") == "settings" and a.get("tab") == tab]
    return [(n, {**a, "submenu": inner[0]["name"]}) if at and i == at[-1] else (n, a) for i, (n, a) in enumerate(steps)]


# Tools a small model takes for "open the ... settings" although they do something else.
_ON_THE_WAY = {"steam_side_menu", "ui_click", "ui_look", "screen_task", "display_option", "display_state", "window_focus", "app_open"}


def objection(steps: list, words: list[str], tools: list, snap: dict, outcomes: list = (), kind: str = "") -> str:
    """Why another tool fits a planned step clearly better, or "". Only steps done by hand are questioned: between two
    direct tools the planner knows better than a table."""
    for (name, args), text in zip(steps, words):
        if name == "steam_setting_value" and (_SETS.search(text) or kind == "do") and any(t.name == "steam_setting" for t in tools):
            log.info("priority: %s questioned, %r wants a change", name, text)
            return f'For "{text}" your last plan only told the value of {args.get("setting")}. steam_setting changes it.'
        if name not in _BY_HAND or not text:
            continue
        found = scores(text, tools, snap, outcomes)
        other = next(((n, s) for n, s in best(found, 6) if n not in _BY_HAND | _TYPING), None)
        if other and other[1] <= W["place"] + W["sets"]:
            continue  # it only belongs to what is in front: nothing in the words asks for it
        if other and other[1] - found.get(name, 0) >= CLEARLY:
            known = _catalog(text).get(other[0])
            how = f"{other[0]}({known[1]}), which opens {known[2]}" if known and other[0] == "steam_page" else other[0]
            log.info("priority: %s (%.1f) questioned, %s fits better (%.1f) for %r", name, found.get(name, 0), other[0], other[1], text)
            return (f'For "{text}" your last plan used {name}. {how} does that directly and is checked afterwards. '
                    f"Use it, or keep {name} if the words really ask to click something on the screen.")
    return ""
