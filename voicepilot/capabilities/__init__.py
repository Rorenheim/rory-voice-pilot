"""One tool per capability: the only tools the agent model is offered.

Each capability has a plain name and dispatches by session (KDE desktop or Gamescope) to the existing
integration that does the work (integrations/, skills/), which stays registered but internal.
How each one ended is one of the outcomes in core/outcome.py.
"""

from __future__ import annotations

import logging
import re
import time
import urllib.parse

from voicepilot.agent import tools as registry
from voicepilot.agent.tools import Tool
from voicepilot.capabilities import needs
from voicepilot.core import outcome
from voicepilot.core.outcome import failed, unavailable

log = logging.getLogger("voicepilot.capabilities")

GROUPS = {
    "apps": "open, close, focus or minimize desktop apps and windows (browsers, Discord, file manager...)",
    "games": "launch or close a game, its in-game settings, controls, pause menu, game info, settings kept per game",
    "steam": "Steam client: library, store, downloads, friends list, chat messages, Steam settings, installs",
    "screen": "look at the screen and click, type, scroll or press keys on what is visible (buttons, popups, "
              "banners, menus, web pages), or work out a task on screen step by step",
    "typing": "type text or press keys where the focus is, or say something in a game's chat",
    "web": "open a website or search the web, and click, type or read on web pages (cookie banners, forms, "
           "results) in the browser",
    "mail": "Gmail and Google Calendar: read or draft mail, open the calendar, create events",
    "notes": "notes shown on screen, reminders and timers",
    "audio": "volume, mute, sound output device, Bluetooth headphones and devices, their battery, pairing",
    "display": "resolution, refresh rate, HDR, scaling, fps limit, VRR, night mode, performance overlay",
    "system": "PC facts (hardware, OS), why it is slow or hot, restart or shut down the PC, sleep timer",
    "assistant": "what Rory can do, what it just did, what it remembers, remember a preference, scenes (several settings under one name)",
}
CORE = ["ui_look", "ui_click", "assistant_what_happened", "memory_search"]
# Existing tools offered as they are (already one per capability), with their group.
REUSE = {"ui_look": "screen", "ui_click": "screen",
         "ui_scroll": "screen", "game_controls": "games", "game_menu": "games", "game_chat": "typing",
         "calendar_open": "mail", "calendar_create": "mail",
         "memory_search": "assistant", "memory_save_preference": "assistant",
         "assistant_help": "assistant", "assistant_what_happened": "assistant"}
CAPS: dict[str, Tool] = {}
INTERNAL = registry.SHADOWED  # internal tools that share a capability's name


def _session() -> str:
    from voicepilot.integrations import input_tools

    return "gamescope" if input_tools._session() == "gamescope" else "desktop"


def call(name: str, /, **args) -> dict:
    """Run an internal tool."""
    t = INTERNAL.get(name) or registry.TOOLS.get(name)
    if t is None or getattr(t, "cap", False) and t.name not in REUSE:
        return unavailable(f"{name.replace('_', ' ')} is not available on this PC")
    result = t.call(args)
    result.setdefault("via", name)
    return result


def cap(name: str, group: str, description: str, params: dict | None = None, required: list | None = None,
        permission: str = "read", reads: tuple = (), asks: tuple = (), **about):
    """about: if_asked, traits, wish, leave_out, open, tidy (see agent/tools.Tool)."""
    def register(fn):
        def run(**args):
            return fn(**{k: v for k, v in args.items() if k in (params or {})})
        t = Tool(name, group, description, run, params or {}, required or [], permission,
                 reads=tuple(reads), asks=tuple(asks), **about)
        t.cap = True
        CAPS[name] = t
        registry.add(t)
        return fn
    return register


# ---- tidy: what the user said wins over what a small model made of it

def _said_number(args, request, part=""):
    """"40 frames per second" must not become a limit of 1."""
    value = str(args.get("value") or "").strip().lower()
    words = part or request
    args = {**args, "setting": _tune_said(args.get("setting"), words)}
    said, planned = re.findall(r"\d+", words), re.findall(r"\d+", value)
    changed_mind = re.search(r"\d+\W+(?:(?:oh|uh+m?|no|nope|wait|actually|sorry|i mean|make (?:it|that)|rather)\W+)+(?:to )?(\d+)\D*$", words, re.I)
    if changed_mind:
        return {**args, "value": changed_mind.group(1)}
    counts = args["setting"] in _TUNE and _TUNE[args["setting"]][2] is int  # "overlay on level 2" is 2, not on
    meant_off = value in _OFF and re.search(rf"{_SAID_OFF.pattern}|\bhid(?:e|den)\b", words, re.I)  # "on level 2" is never hidden
    if len(said) == 1 and planned != said and not (meant_off if counts else value in _ON | _OFF):
        return {**args, "value": said[0]}
    kinds = {w for w in re.findall(r"[a-z]+", words.lower()) if w in _TUNE_WORDS}
    if len(kinds) == 1 and value in _TUNE_WORDS and value not in kinds:  # "pixel scaling" is not fsr
        return {**args, "value": kinds.pop()}
    if not said and re.fullmatch(r"[<>=]+ ?\d+", value):  # ">0" for "night mode on"
        return {**args, "value": "on"}
    if not planned and value not in _ON | _OFF | _TUNE_WORDS and _SAID_OFF.search(words):  # "default", "back to normal"
        return {**args, "value": "off"}
    return args


_SAID_OFF = re.compile(r"\b(off|zero|remove|stop|disable|reset|no more|get rid|back to normal|clear|without)\b", re.I)
_TUNE_WORDS = {"fsr", "nis", "sgsr", "linear", "nearest", "pixel", "always", "conditional"}


def _tune_said(setting, words: str):
    """The option the user named, when the plan has one they didn't name."""
    said = set(re.findall(r"[a-z]+", (words or "").lower()))
    named = [k for k in ("hdr", *_TUNE) if set(k.split("_")) <= said]
    planned = set(str(setting or "").split("_"))
    return named[0] if len(named) == 1 and not planned & said and setting != named[0] else setting


def _note_said(args, request, part=""):
    """"Open my note with the shopping list": which note is in the user's words, also when the plan left it out."""
    from voicepilot.agent import gaps

    if args.get("action") not in ("show", "append", "delete") or str(args.get("title") or "").strip():
        return args
    titles = [str(n.get("title")) for n in call("notes_list").get("notes") or []]
    fit = gaps.named(titles, part or request, frozenset({"note", "notes"}))
    return {**args, "title": fit[0]} if len(fit) == 1 else args


def _option_said(args, _request, part=""):
    """"set hdr mura correction to false": the value is what comes after "to", not a piece of the name."""
    if "=" in str(args.get("value") or ""):  # name "hdr", value "mura_correction=false"
        more, _, value = str(args["value"]).partition("=")
        args = {**args, "name": f"{args.get('name') or ''} {more}".strip().replace(" ", "_"), "value": value.strip()}
    name, value = set(re.findall(r"[a-z]+", str(args.get("name") or "").lower())), set(re.findall(r"[a-z]+", str(args.get("value") or "").lower()))
    last = re.search(r"\b(?:to|=|at)\s+([\w.]+)\W*$", part or _request, re.I)
    return {**args, "value": last.group(1)} if last and value and value - {"true", "false"} and value - {"true", "false"} <= name else args


def _setting_said(args, _request, part=""):
    """"startup movie" alone doesn't say which one: the user's own words do."""
    return {**args, "change": part} if len(part.split()) > len(str(args.get("change") or "").split()) else args


def _store_said(args, _request, part=""):
    """"Open the store" is Steam's store, not the store page of the game that was just talked about."""
    plain = re.fullmatch(r"\W*(?:(?:and|then|please)\W+)*(?:open|go to|show(?: me)?|take me to)\W+(?:the\W+)?(?:steam\W+)?store\W*", part, re.I)
    return {**args, "game": ""} if plain else args


def _about_said(args, _request, part=""):
    """"Is VRR on" asks about the picture, not about effects."""
    said = set(re.findall(r"[a-z]+", part.lower()))
    if args.get("about") == "effects" and not said & {"effect", "effects", "reshade", "shader", "shaders"}:
        return {**args, "about": "hdr" if "hdr" in said else "picture"}
    return args


def _value_said(args, _request, part=""):
    """The user's words, when they fit one of Steam's settings better than the plan's version of them."""
    from voicepilot.skills import steam_settings

    def fits(text):
        found = [s for s, e in steam_settings.lookup(text, 4) if e["kind"] not in ("tab", "submenu", "button")] if text else []
        return found[0] if found else 0

    return {**args, "setting": part} if fits(part) > fits(str(args.get("setting") or "")) else args


def _named_choice(choices: tuple, words: str) -> str:
    """The one choice the words name, or ""."""
    said = " " + " ".join(re.findall(r"[a-z0-9]+", (words or "").lower())) + " "
    named = [c for c in choices if f" {c} " in said]
    return named[0] if len(named) == 1 else ""


def _menu_said(args, _request, part=""):
    tab = "" if args.get("tab") or args.get("menu") == "steam" else _named_choice(_MENU_TABS, part)
    return {**args, "tab": tab} if tab else args


def _collection_said(args, _request, part=""):
    """The collection's name when the plan forgot it: "take Slay the Spire out of roguelikes"."""
    if args.get("action") == "list" or args.get("name"):
        return args
    known = call("steam_list_collections").get("collections") or []
    names = [str(c.get("name") if isinstance(c, dict) else c) for c in known]
    said = _named_choice(tuple(n.lower() for n in names), part)
    return {**args, "name": next(n for n in names if n.lower() == said)} if said else args


def _page_said(args, _request, part=""):
    """The user named a settings page or submenu exactly: that one, not the page above it or one that sounds alike."""
    from voicepilot.skills import steam_settings

    if args.get("game"):
        section = _named_choice(("properties", "achievements", "dlc", "workshop", "screenshots", "news"), part)
        return {**args, "section": section} if section and args.get("section") in (None, "", "page") else args
    if not part:
        return args
    entry = steam_settings.page_named(part)
    if entry is None or entry["kind"] == "tab" and not (args.get("page") == "settings" or args.get("tab") or "setting" in part.lower()):
        return args
    if entry["kind"] == "tab" and args.get("submenu"):
        inner = steam_settings.page_named(args["submenu"], entry["tab"])
        entry = inner if inner is not None and inner["kind"] == "submenu" else entry
    out = {k: v for k, v in args.items() if k not in ("submenu", "tab")}
    out.update(page="settings", tab=entry["tab"].lower())
    if entry["kind"] == "submenu":
        out["submenu"] = entry["name"]
    return out


def _screen_numbers(args, _request, part=""):
    """"4k 60": the number that is left over is the refresh rate."""
    alone = [int(n) for n in re.findall(r"(?<![\w.,])\d{2,3}(?![\w%])", part)]
    if args.get("resolution") and not args.get("refresh") and len(alone) == 1 and 24 <= alone[0] <= 500:
        return {**args, "refresh": alone[0]}
    return args


_LEVEL = {"low": 40, "lower": 40, "dim": 40, "dimmer": 40, "dark": 40, "darker": 40, "down": 40, "medium": 60, "normal": 100,
          "high": 90, "higher": 90, "bright": 90, "brighter": 90, "up": 90}  # a word where a percentage belongs
_POWER_WORDS = {"shutdown": r"\b(?:shut\s?down|power (?:off|down))\b", "restart": r"\b(?:restart|reboot)\b", "sleep": r"\b(?:sleep|suspend)\b"}


def _power_time(args, request, part=""):
    """The one power word that was said wins over the plan's, and a time the plan forgot must not mean now."""
    from voicepilot.core import watchers

    said = [k for k, v in _POWER_WORDS.items() if re.search(v, part or request, re.I)]
    if len(said) == 1 and args.get("action") in _POWER_WORDS:
        args = {**args, "action": said[0]}

    if args.get("action") not in ("sleep", "restart", "shutdown") or args.get("when"):
        return args
    later = watchers.said_when(request)
    return {**args, "when": later} if later else args


def _app_said(args, request, _part=""):
    """An app nobody mentioned: it is about all the sound."""
    app = {w for w in _norm(args.get("app")).split() if len(w) > 2}
    said = set(_norm(request).split())
    return args if not app or app & said or said & {"game", "games", "app"} else {**args, "app": ""}


def _which_browser(args, request, _part=""):
    """"The browser" is whichever one is installed, not the one a model thinks of first."""
    name = str(args.get("name") or "").lower()
    known = any(b in name for b in ("firefox", "chrome", "chromium", "brave", "vivaldi", "opera", "edge"))
    return {**args, "name": "browser"} if known and not any(w in request.lower() for w in name.split()) else args


S = {"type": "string"}
B = {"type": "boolean"}
I = {"type": "integer"}


def enum(*values):
    return {"type": "string", "enum": list(values)}


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


# ---- apps and windows

@cap("app_open", "apps", "Start a desktop app that is not a game (browser, Discord, file manager, ...).",
     {"name": S}, ["name"], "reversible",
     tidy=_which_browser)
def _app_open(name):
    if _session() == "gamescope":
        if not name:
            return failed("no app named")
        from voicepilot.skills import web

        there = call("gamescope_focus_app", app=name)
        return there if there.get("ok") or not web.BROWSER_WORDS.match(name) else call("app_start", name=name)
    return call("app_start", name=name)


def _window(action, name):
    if _session() == "gamescope":
        return unavailable("Game Mode shows one app at a time; it has no desktop windows to " + action)
    return call("window_action", action=action, name=name)


@cap("app_close", "apps", "Close a desktop app's window (not a game: use game_close).", {"name": S}, ["name"],
     "reversible")
def _app_close(name):
    return _window("close", name)


@cap("window_focus", "apps", "Bring an open app or window to the front (a page inside Steam: use steam_page).", {"name": S}, ["name"], "reversible")
def _window_focus(name):
    if _session() == "gamescope":
        return call("gamescope_focus_app", app=name)
    return _window("focus", name)


@cap("window_minimize", "apps", "Minimize one window, or all of them (name = \"all\").", {"name": S}, [],
     "reversible")
def _window_minimize(name=""):
    if _session() == "gamescope":  # one app fills the screen: putting it away is showing Steam again
        done = call("gamescope_focus_app", app="Steam")
        return done if done.get("ok") and done.get("verified") is not False else call("steam_open_page", page="home")
    return _window("minimize", "" if name.lower() in ("all", "everything", "") else name)


@cap("discord", "apps", "Discord voice: join a voice room, leave it, mute or unmute the microphone, deafen or undeafen.",
     {"action": enum("join", "mute", "unmute", "deafen", "undeafen", "leave"), "room": S}, ["action"], "reversible")
def _discord(action, room=""):
    if action == "join" and not room:
        return failed("which voice room?")
    return call("discord_voice", action=action, room=room)


@cap("message_draft", "apps", "Write a Telegram or Discord message to someone. It is only drafted: the user says 'send it' "
     "afterwards. (Steam friends: use steam_message.)", {"app": enum("Telegram", "Discord"), "contact": S, "text": S},
     ["app", "contact", "text"], "reversible", open=needs.message)
def _message_draft(app, contact, text):
    return call("message_compose", app=app, contact=contact, text=text)


@cap("windows", "apps", "The open windows or apps, and which one is focused.")
def _windows():
    return call("gamescope_list_apps") if _session() == "gamescope" else call("desktop_windows")


# ---- games

@cap("game_launch", "games", "Start an installed game.", {"game": S}, ["game"], "reversible",
     traits=("on_game",), open=needs.launch)
def _game_launch(game):
    return call("steam_launch", game=game)


@cap("games_list", "games", "The user's games by name: which = installed, recent (last played), unplayed, biggest (by disk "
     "space), running, all (the whole library), or suggest = up to three to play now, with the reason ('what should I play'); "
     "max_hours = only games that can be finished in that time.",
     {"which": enum("installed", "recent", "unplayed", "biggest", "running", "all", "suggest"), "max_hours": I}, ["which"])
def _games_list(which="installed", max_hours=None):
    from voicepilot.skills import games

    pick = which == "suggest" or bool(max_hours)

    sizes = games.sizes()
    out = call("steam_list_games", which={"recent": "recent", "running": "running", "all": "all"}.get(which, "installed"),
               limit=300)
    if out.get("ok"):
        rows = [{"name": g.get("name"), "hours": round((g.get("minutes") or 0) / 60, 1), "last": g.get("last_played") or 0,
                 "gb": sizes.get(str(g.get("appid")))} for g in out.get("games") or [] if g.get("name")]
    elif which in ("installed", "biggest"):  # Steam is closed: its files still say what is installed
        rows = [{"name": g["name"], "gb": sizes.get(str(g["appid"]))} for g in games.installed()]
    else:
        return out
    if pick:
        from voicepilot.skills import pick as picker

        rows = [r for r in rows if r.get("hours") is not None and (which != "unplayed" or not r["hours"])]
        return picker.suggest(rows, max_hours, lambda name: call("game_hours", game=name).get("hours")) if rows else \
            unavailable("I need Steam running to see what you have played")
    if which == "unplayed":
        rows = [r for r in rows if not r.get("hours")]
    if which == "biggest":
        rows = sorted(rows, key=lambda r: -(r.get("gb") or 0))[:10]
    if which == "recent":
        rows = [r for r in rows if r.get("last")][:10]
    count = len(rows)
    if which in ("installed", "all", "unplayed", "running"):  # names only: a long list has to fit the model
        return {"ok": True, "which": which, "count": count, "names": [r["name"] for r in rows[:80]]}
    for r in rows:
        last = r.pop("last", 0)
        if last:
            r["last_played"] = time.strftime("%Y-%m-%d", time.localtime(last))
    return {"ok": True, "which": which, "count": count, "games": rows}


@cap("game_details", "games", "Facts Steam has about one of the user's games: which Proton version it uses, size on disk, "
     "install folder, launch options, cloud saves, whether it is running.", {"game": S}, ["game"], open=needs.game)
def _game_details(game):
    d = call("steam_get_game", game=game)
    if not d.get("ok"):
        return d
    size = d.pop("size_bytes", None)
    proton = d.pop("compat_tool_name", None) or d.pop("compat_tool", None)
    out = {"ok": True, "game": d.get("name") or game, "proton_version": proton or "Steam's default",
           "size_gb": round(int(size) / 1e9, 1) if size else None}
    out.update({k: d.get(k) for k in ("running", "launch_options", "install_folder", "cloud_enabled", "auto_update")})
    return {k: v for k, v in out.items() if v not in (None, "")}


@cap("game_close", "games", "Quit, exit or close a running game (game empty = the one running now).", {"game": S}, [],
     "reversible",
     traits=("on_game",), open=needs.close)
def _game_close(game=""):
    return call("steam_close", game=game) if game else call("game_close_current")


@cap("game_info", "games", "Facts about a game: will it run (ProtonDB), how long to beat, patch notes, status.",
     {"game": S, "question": S}, ["game"])
def _game_info(game, question=""):
    if re.search(r"achiev|troph|play ?time|hours played|last played|my progress", question or "", re.I):
        return failed("game_info knows only what the web says about a game; game_progress has the user's achievements and hours")
    return call("game_facts", game=game, question=question)


@cap("game_setting", "games", "Change a setting inside a game (graphics, vsync, resolution, in-game audio, fps...).",
     {"game": S, "setting": S, "value": S}, ["setting"], "reversible", open=needs.game_value)
def _game_setting(setting, value="", game=""):
    goal = f"set {setting} to {value}" if value else setting
    return call("game_change", goal=goal, game=game)


@cap("game_rebind", "games", "Change a key or button binding in a game. goal = e.g. 'bind jump to B'.",
     {"goal": S}, ["goal"], "reversible",
     wish="goal")
def _game_rebind(goal):
    return call("game_change", goal=goal)


# ---- steam

_MENU_TABS = ("notifications", "friends", "voice chat", "quick settings", "performance", "music", "help")
_TABS = ("system", "internet", "storage", "bluetooth", "display", "power", "audio", "controller", "keyboard", "customization",
         "accessibility", "notifications", "friends & chat", "downloads", "cloud", "in game", "compatibility", "remote play",
         "game recording", "home", "library", "store")


@cap("steam_page", "steam", "Open a page of Steam. For settings: tab = one of the settings tabs, submenu = a page on that tab, "
     "by name. media = the user's screenshots and recordings. For a game's own page in Steam: game, section.",
     {"page": enum("home", "library", "store", "wishlist", "downloads", "friends", "media", "news", "profile", "search", "settings", "game"),
      "tab": enum(*_TABS), "submenu": S, "game": S,
      "section": enum("page", "properties", "controller", "achievements", "dlc", "workshop", "screenshots", "news", "store")}, ["page"],
     traits=("opens",), tidy=_page_said)
def _steam_page(page="", tab="", submenu="", game="", section=""):
    if game:
        if "store" in (page.lower().strip(), section.lower().strip()):
            return _steam_store(game)
        return call("steam_open_game_page", game=game, section=section or "page")
    if page == "game":
        return failed("which game?")
    more = {"submenu": submenu} if submenu and _norm(submenu) != _norm(tab) else {}
    return call("steam_open_page", page="settings" if tab or submenu else page or "library", tab=tab, **more)


@cap("steam_back", "steam", "Go back to the page Steam showed before, or close the menu that is open (\"close this menu\").", traits=("opens", "looks"))
def _steam_back():
    return call("steam_back")


@cap("steam_side_menu", "steam", "Open a menu at the side of the TV: quick_access (the ... menu, with a tab) or steam (the Steam menu).",
     {"menu": enum("quick_access", "steam"), "tab": enum(*_MENU_TABS)},
     ["menu"], traits=("opens",), tidy=_menu_said)
def _steam_side_menu(menu="quick_access", tab=""):
    return call("steam_open_menu", which="main" if menu == "steam" else "quick_access", **({"tab": tab} if tab and menu != "steam" else {}))


@cap("steam_notifications", "steam", "What the notifications in Steam say.")
def _steam_notifications():
    return call("steam_get_notifications")


@cap("steam_search", "steam", "Search Steam for games by words: in the library or in the store.",
     {"text": S, "where": enum("library", "store")}, ["text", "where"], traits=("opens",))
def _steam_search(text, where="library"):
    return call("steam_search", text=text, where=where or "library")


@cap("steam_library_view", "steam", "Show part of the library (screenshots and recordings: steam_page media): show = all games, installed, favorites, collections, great on deck, "
     "non-steam, or the name of a collection.", {"show": S}, ["show"], traits=("opens",), open=needs.library_part)
def _steam_library_view(show="all games"):
    return call("steam_library_view", tab=show)


@cap("steam_collection", "steam", "The collections in the Steam library: list them, add a game to one or remove it, create or delete one. "
     "(Opening one: steam_library_view.)",
     {"action": enum("list", "add", "remove", "create", "delete"), "name": S, "game": S}, ["action"], "reversible",
     reads=("list",), asks=("delete",), tidy=_collection_said, open=needs.collection)
def _steam_collection(action, name="", game=""):
    if action == "list":
        return call("steam_list_collections")
    if not name:
        return failed("which collection?")
    if action in ("add", "remove") and not game:
        return failed("which game?")
    return call("steam_edit_collection", name=name, game=game, action=action)


@cap("steam_store", "steam", "Open a game's page in the Steam store and tell its price. It never buys. A game's own page in the library: steam_page game.",
     {"game": S}, ["game"],
     traits=("opens", "shows"), tidy=_store_said, open=needs.store)
def _steam_store(game):
    from voicepilot.integrations import steam_store

    if not str(game or "").strip():
        opened = call("steam_open_page", page="store")
        return {**opened, "message": "Steam's store is open."} if opened.get("ok") else opened
    found = steam_store.find(game)
    if not found.get("ok"):
        return found
    opened = call("steam_open_store_page", appid=found["appid"])
    if not opened.get("ok"):
        return opened
    return {**found, "message": f"{found['game']} is open in the store" + (f": {found['price']}." if found.get("price") else ".")}


@cap("steam_storage", "steam", "Steam library folders: list them with free space, or move a game to another folder or drive "
     "(folder = its number, or part of its path).",
     {"action": enum("list", "move"), "game": S, "folder": S}, ["action"], "reversible", reads=("list",), asks=("move",), open=needs.folder)
def _steam_storage(action, game="", folder=""):
    out = call("steam_list_install_folders")
    if action == "list" or not out.get("ok"):
        return out
    if not game:
        return failed("say which game to move")
    said = str(folder).strip().lower()
    hits = [f for f in out["folders"] if said == str(f["index"]) or (not said.isdigit() and said in str(f["path"]).lower())]
    if not said or len(hits) != 1:  # with the choices in view, it can be planned again
        return failed("which folder? " + ", ".join(f"{f['index']} = {f['path']}" for f in out["folders"]))
    return call("steam_move_install", game=game, folder_index=hits[0]["index"])


@cap("steam_cloud", "steam", "Steam Cloud saves of a game: status, retry a failed sync, or settle a conflict by keeping this "
     "PC's saves (keep_local) or the cloud's (keep_cloud).",
     {"action": enum("status", "retry", "keep_local", "keep_cloud"), "game": S}, ["action", "game"], "reversible",
     reads=("status",), asks=("keep_local", "keep_cloud"))
def _steam_cloud(action, game):
    if action == "status":
        return call("steam_get_cloud_state", game=game)
    if action == "retry":
        return call("steam_retry_cloud_sync", game=game)
    return call("steam_resolve_cloud_conflict", game=game, keep=action.removeprefix("keep_"))


@cap("steam_setting_value", "steam", "Tell what one of Steam's own settings is set to: setting = its name or what it is about.",
     {"setting": S}, ["setting"], wish="setting", tidy=_value_said)
def _steam_setting_value(setting):
    return call("steam_read_setting", name=setting)


@cap("steam_setting", "steam", "Change one of Steam's own settings, in words: startup movie, Reduce Motion, UI sounds, screensaver, "
     "sleep time, download limits, notifications, controller rumble, game recording, language... It opens the right page itself. "
     "(Volume: audio_volume. HDR, night mode, fps limit: display_tune.)",
     {"change": S}, ["change"], "reversible",
     if_asked="names a setting of Steam to change, and not only wants the settings opened", wish="change", tidy=_setting_said, open=needs.steam_value)
def _steam_setting(change):
    return call("steam_set_setting", request=change)


@cap("steam_download", "steam", "Downloads and updates: list, pause, resume, queue, sooner or later (its place in the queue), remove. "
     "game = only that game's; empty = all of them.",
     {"action": enum("list", "pause", "resume", "queue", "sooner", "later", "remove"), "game": S}, ["action"], "reversible",
     reads=("list",),
     if_asked={"remove": "wants a download removed or cancelled"}, open=needs.pause)
def _steam_download(action, game=""):
    if str(game).strip().lower() in ("all", "everything", "all of them", "downloads", "all downloads"):
        game = ""
    if action == "list":
        return call("steam_get_downloads")
    if not game:
        if action in ("pause", "resume"):
            return call("steam_pause_all_downloads", paused=action == "pause")
        return failed(f"which game's download should I {action}?")
    if action in ("sooner", "later"):
        return call("steam_move_download", game=game, direction="up" if action == "sooner" else "down")
    return call(f"steam_{action}_download", game=game)


@cap("steam_install", "steam", "Open Steam's install dialog for a game the user owns.", {"game": S}, ["game"],
     "sensitive",
     if_asked="says to install or download this game, not just to open it", traits=("on_game",))
def _steam_install(game):
    return call("steam_install", game=game)


@cap("steam_uninstall", "steam", "Uninstall a game.", {"game": S}, ["game"], "sensitive",
     if_asked="says to uninstall or delete this game, not just to close it", traits=("on_game",), open=needs.game)
def _steam_uninstall(game):
    return call("steam_uninstall", game=game)


@cap("steam_verify", "steam", "Verify a game's files (repairs broken ones).", {"game": S}, ["game"], "sensitive", open=needs.game)
def _steam_verify(game):
    return call("steam_verify_files", game=game)


@cap("steam_launch_options", "steam", "Set a game's launch options ('' clears them).",
     {"game": S, "options": S}, ["game", "options"], "reversible",
     if_asked="names launch options, arguments or a command line", traits=("on_game",))
def _steam_launch_options(game, options):
    return call("steam_set_launch_options", game=game, options=options)


@cap("steam_proton", "steam", "Choose the Proton version (compatibility tool) a game runs with, e.g. 'Proton Experimental' "
     "or 'GE-Proton'. version 'default' = Steam's choice. (Which one it uses now: game_details.)", {"game": S, "version": S}, ["game", "version"], "reversible",
     if_asked="names a Proton or compatibility version to use", traits=("on_game",))
def _steam_proton(game, version):
    if not str(version).strip():  # a question that landed here: look, never clear the user's choice
        return _game_details(game)
    if str(version).strip().lower() in ("default", "none", "steam's choice", "automatic"):
        return call("steam_clear_compat_tool", game=game)
    return call("steam_set_compat_tool", game=game, tool=version)


_CLIENT = {"go_offline": ("steam_set_offline", {"offline": True}), "go_online": ("steam_set_offline", {"offline": False}),
           "check_updates": ("steam_check_for_updates", {}), "restart_steam": ("steam_restart_steam", {}),
           "open_big_picture": ("steam_open_big_picture", {}), "exit_big_picture": ("steam_exit_big_picture", {})}


@cap("steam_client", "steam", "The Steam client itself: go offline or online, check for client updates, restart Steam, "
     "open or leave Big Picture.", {"action": enum(*_CLIENT)}, ["action"], "reversible",
     if_asked={"go_offline": "wants to go offline on Steam, or not be seen there", "go_online": "wants Steam back online",
               "check_updates": "asks about an update of Steam itself, not of a game", "restart_steam": "wants Steam restarted",
               "open_big_picture": "wants Big Picture or the TV interface opened",
               "exit_big_picture": "wants to leave Big Picture"})
def _steam_client(action):
    tool, args = _CLIENT[action]
    return call(tool, **args)


@cap("steam_friends", "steam", "Say which Steam friends are online and what they play. It shows nothing: to open or show the friends list, steam_page friends.", {"online_only": B})
def _steam_friends(online_only=True):
    return call("steam_list_friends", online_only=online_only)


@cap("steam_friend", "steam", "Open one friend in Steam by name (\"open my friend X\", \"open the chat with X\"). Writes nothing.", {"friend": S}, ["friend"],
     traits=("opens",), open=needs.friend)
def _steam_friend(friend):
    return call("steam_open_chat", friend=friend)


@cap("steam_message", "steam", "Send a Steam chat message to a friend.", {"friend": S, "text": S},
     ["friend", "text"], "sensitive", open=needs.message)
def _steam_message(friend, text):
    return call("steam_send_message", friend=friend, text=text)


@cap("steam_state", "steam", "Only about the Steam client, not the internet: mode (desktop or Big Picture), online, which page is open.")
def _steam_state():
    state = call("steam_get_client_state")
    page = call("steam_get_current_page")
    return {"ok": bool(state.get("ok", True)), "client": state, "page": page}


@cap("game_library", "steam", "Where a game sits in the Steam library: favorite, unfavorite, hide, unhide; or when Steam "
     "updates it: update_always, update_on_launch (only when the game is started), update_first (before others).",
     {"game": S, "action": enum("favorite", "unfavorite", "hide", "unhide", "update_always", "update_on_launch",
                                "update_first")}, ["game", "action"], "reversible",
     traits=("on_game",), open=needs.updates)
def _game_library(game, action):
    if action.startswith("update_"):
        return call("steam_set_auto_update", game=game, when=action.removeprefix("update_"))
    if action in ("hide", "unhide"):
        return call("steam_set_hidden", game=game, hidden=action == "hide")
    return call("steam_set_favorite", game=game, favorite=action == "favorite")


@cap("game_progress", "games", "The user's own progress in a game: hours played, last played, achievements.",
     {"game": S}, ["game"], open=needs.game)
def _game_progress(game):
    return call("steam_get_progress", game=game)


@cap("steam_add_app", "steam", "Add an installed Linux app (not a Steam game) to the Steam library.", {"app": S}, ["app"],
     "reversible")
def _steam_add_app(app):
    return call("steam_add_shortcut", app=app)


@cap("steam_invite", "steam", "Invite a Steam friend to the running game.", {"friend": S}, ["friend"], "sensitive", open=needs.friend)
def _steam_invite(friend):
    return call("steam_invite_to_game", friend=friend)


@cap("controller", "steam", "The gamepad: list = which are connected and their battery, turn_off, identify (it rumbles). "
     "It presses nothing: 'pick X with the gamepad' is about X.",
     {"action": enum("list", "turn_off", "identify")}, ["action"], "reversible", reads=("list",), traits=("silent",),
     if_asked={"identify": "wants to know which controller is which, by making it rumble"})
def _controller(action):
    if action != "list":
        return call(f"steam_{action}_controller")
    out = call("steam_get_controllers")
    if out.get("ok") and out.get("controllers"):
        rows = call("bluetooth_battery").get("devices") or []
        out["battery"] = {r["name"]: r["percent"] if r["percent"] is not None else "unknown" for r in rows
                          if r["name"] in out["controllers"] or r.get("kind") == "gaming-input"}
    return out


@cap("media", "audio", "Music or video that is playing in any player (Spotify, browser, VLC, Steam music): play, pause, next, "
     "previous, seek (seconds, negative = back), louder, quieter, or playing = what is on now. player = only that one.",
     {"action": enum("play", "pause", "next", "previous", "seek", "louder", "quieter", "shuffle_on", "shuffle_off", "playing"),
      "player": S, "seconds": I}, ["action"], "reversible", reads=("playing",), traits=("silent",), open=needs.pause)
def _media(action, player="", seconds=0):
    steam = "steam" in str(player).lower()
    if not steam and not action.startswith("shuffle"):
        out = call("media_control", action=action, player=player, seconds=int(seconds or 0))
        if out.get("ok") or player or not out.get("no_player") or action in ("playing", "seek"):
            return out
    if action in ("louder", "quieter"):
        return call("steam_music_volume", direction="up" if action == "louder" else "down")
    if action.startswith("shuffle"):
        return call("steam_music_shuffle", on=action == "shuffle_on")
    if action in ("playing", "seek"):
        return unavailable("Steam's music player doesn't say what it plays" if action == "playing" else "Steam's music player can't skip")
    return call("steam_music_play_pause" if action in ("play", "pause") else f"steam_music_{action}")


@cap("scene", "assistant", "Scenes: several settings under one name. run = do it, list, delete, save (steps = what it should do "
     "in words; empty = what the last request did).",
     {"action": enum("run", "save", "list", "delete"), "name": S, "steps": S}, ["action"], "reversible", reads=("list",),
     if_asked={"save": "wants settings saved under a name", "delete": "wants a saved scene deleted"})
def _scene(action, name="", steps=""):
    from voicepilot.agent import scenes

    if action == "save":
        return scenes.save(name, steps)
    if action == "delete":
        return scenes.delete(name)
    if action == "run":
        return scenes._unknown(name)  # a known one was replaced by its steps before this could run
    known = scenes.every()
    return {"ok": True, "scenes": [{"name": s["name"], "steps": [scenes.describe(*x) for x in s["steps"]]} for s in known],
            "message": ("Your scenes: " + ", ".join(s["name"] for s in known) + ".") if known else "You have no scenes yet."}


@cap("undo", "assistant", "Undo what the last request changed: put the old volume, sound output, display setting or text back. "
     "Only when the user says undo, revert or put it back.", {}, [], "reversible",
     if_asked="wants the last change undone or put back")
def _undo():
    from voicepilot.agent import undo

    return undo.undo()


# ---- screen, typing, web

@cap("screen_task", "screen", "Work out a task on screen by looking and using mouse and keyboard, step by step. "
     "Use when no other tool fits.", {"goal": S}, ["goal"], "reversible",
     wish="goal", traits=("screen",), open=needs.on_screen)
def _screen_task(goal):
    return call("screen_operate", goal=goal)


@cap("type_text", "typing", "Finds the text field on the page or app in front (search box, comment box, form, chat) and types the "
     "user's words into it: one step, it finds the field by itself. \"type / write / put in X\" and \"add X at the end\" = type; \"make it say X\" = "
     "replace; clear or \"empty the search\" = clear; delete_word = the last word goes. submit = press Enter after, only when the user "
     "says so or wants to search with it. field = a field's name, only when the user says one.",
     {"text": S, "mode": enum("type", "replace", "clear", "delete_word"), "submit": B, "field": S}, ["mode"], "reversible")
def _type_text(text="", mode="type", submit=False, field=""):
    return call("text_edit", text=text, mode=mode or "type", submit=submit, field=field)


@cap("press_keys", "typing", "Press the keys the user names, in order: 'enter', 'esc', 'tab', 'ctrl+s', 'down x3'. Not for changing or clearing text.", {"keys": S}, ["keys"],
     "reversible")
def _press_keys(keys):
    return call("ui_key", keys=keys)


def _cdp():
    from voicepilot.integrations import browser_cdp

    return browser_cdp


def _url(site: str) -> str:
    from voicepilot.skills import web

    site = (site or "").strip()
    if site.startswith(("http://", "https://")):
        return site
    return web.url_for(site) or (("https://" + site) if "." in site and " " not in site else
                                 "https://www.google.com/search?q=" + urllib.parse.quote(site))


def _signed_out(result: dict) -> dict:
    if "accounts.google.com" in str(result.get("url") or ""):
        result.update(ok=False, reason="Rory's browser is not signed in to Google yet: sign in once in the "
                      "Rory browser window, then ask again")
    return result


def _own_browser() -> bool:
    """config browser = "rory": Rory's own DevTools-driven Chrome profile; default: the user's regular,
    signed-in browser, operated through the screen (KWin / gamescope) tools."""
    from voicepilot.core import config

    return str(config.load().get("browser") or "regular") == "rory"


def _cdp_or(fallback, action):
    if not _own_browser():
        return fallback()
    try:
        return action()
    except Exception as exc:  # noqa: BLE001 - DevTools unavailable: the regular browser path
        log.warning("browser (DevTools) failed: %s", exc)
        return fallback()


@cap("web_open", "web", "Only open a website, by its name or address, when the user names one. To look something up there: search_web.", {"site": S, "new_tab": B}, ["site"],
     "reversible")
def _web_open(site, new_tab=False):
    return _cdp_or(lambda: call("browser_go", url=site, new_tab=new_tab),
                   lambda: _cdp().open_url(_url(site), new_tab=new_tab))


def _page_in_front() -> str | None:
    """The title of the web page in front, None when no browser is."""
    from voicepilot.agent import priority, state

    snap = state.snapshot()
    if priority.front(snap) != "web":
        return None
    focused = snap.get("focused")
    return str(focused.get("title") or "") if isinstance(focused, dict) else ""


_ENGINE = re.compile(r"\b(google|bing|duckduckgo|startpage|ecosia|new tab|neuer tab)\b(?!.*(youtube|maps|play|docs|drive))|^\W*$", re.I)


def _where_said(args, request, part=""):
    """With a site open, "search for X" means that site, unless the web is named."""
    if str(args.get("where") or "web").strip().lower() not in ("web", "internet", "google", ""):
        return args
    title = _page_in_front()
    named = re.search(r"\b(web|internet|online|google|browser)\b", part or request, re.I)
    site = re.sub(r"\s*[-–—]\s*(google chrome|chromium|mozilla firefox|brave|vivaldi|microsoft.? edge)\s*$", "", title or "", flags=re.I)
    return {**args, "where": "web" if title is None or named or _ENGINE.search(site) else "here"}


@cap("search_web", "web", "Search for something in the browser (\"google X\", \"look up X\", \"search for X on YouTube\"). where = here (the site that is open now, in its own search field), the "
     "name of the site the user said (YouTube, Amazon, ...; it is opened when needed), or web (the whole internet).",
     {"query": S, "where": S}, ["query", "where"], "reversible", tidy=_where_said)
def _search_web(query, where="web"):
    where = str(where or "web").strip()
    low = where.lower()
    if low in ("web", "internet", "the web", "google", "online", "browser"):
        out = _cdp_or(lambda: call("web_search", query=query),
                      lambda: _cdp().open_url("https://www.google.com/search?q=" + urllib.parse.quote(query)))
        return {**out, "message": f"Here are the results for {query}."} if out.get("ok") else out
    if low not in ("here", "this page", "this site", "page") and _norm(where).replace(" ", "") not in _norm(_page_in_front()).replace(" ", ""):
        opened = _web_open(where)
        if not opened.get("ok"):
            return opened
    out = call("text_edit", text=query, mode="replace", submit=True)
    return {**out, "message": f"Searched {'this page' if low in ('here', 'this page', 'this site', 'page') else where} for {query}."} if out.get("ok") else out


@cap("web_look", "web", "What the browser page shows now: its buttons, links, fields and text, by name "
     "(popups and cookie banners included).",
     traits=("looks",))
def _web_look():
    return _cdp_or(lambda: call("ui_look"), lambda: _cdp().look())


@cap("web_click", "web", "Click a button or link on the web page: target = its visible text. "
     "Reports whether the page changed.", {"target": S}, ["target"], "reversible",
     traits=("screen",))
def _web_click(target):
    return _cdp_or(lambda: call("ui_click", target=target), lambda: _cdp().click(target))


@cap("web_read", "web", "Read the text of the web page open in the browser (articles, results, mail lists).",
     traits=("looks",))
def _web_read():
    return _cdp_or(lambda: call("ui_look"), lambda: _cdp().read())


# ---- mail

@cap("mail_open", "mail", "Open Gmail in the browser: the inbox, or a search (query). Returns what it shows.",
     {"query": S},
     traits=("opens", "shows"))
def _mail_open(query=""):
    url = "https://mail.google.com/mail/u/0/#" + ("search/" + urllib.parse.quote(query) if query else "inbox")
    return _cdp_or(lambda: call("gmail_open", query=query), lambda: _signed_out(_cdp().open_url(url)))


@cap("mail_draft", "mail", "Start an email with recipient, subject and body filled in (not sent).",
     {"to": S, "subject": S, "body": S}, ["to"], "reversible")
def _mail_draft(to, subject="", body=""):
    return call("gmail_compose", to=to, subject=subject, body=body)


@cap("mail_send", "mail", "Send the email open in Gmail's compose window.", {"to": S, "subject": S}, [],
     "sensitive",
     if_asked="says to send the email, not only to write, compose or draft one")
def _mail_send(to="", subject=""):
    return call("gmail_send", to=to, subject=subject)


# ---- notes and reminders

@cap("note", "notes", "Notes: create (title, text), append (title, text), show on screen (title; empty = the newest, \"all\" = the list), hide (take it off the screen), list "
     "(tells which there are; query in text), delete (title).", {"action": enum("create", "append", "show", "hide", "list", "delete"),
                                           "title": S, "text": S}, ["action"], "reversible",
     reads=("list", "show"), asks=("delete",),
     if_asked={"delete": "wants a note deleted",
               "create": "wants something noted down; not added to a note they already have, not typed into an app"}, tidy=_note_said)
def _note(action, title="", text=""):
    if action == "create":
        if not text:
            title, text = "", title  # a note with only a title: those words are the note
        return call("notes_create", title=title, body=text)
    if action == "append":
        if not text.strip() or not title.strip():
            return failed("append needs title (which note) and text (what to add to it), as two arguments")
        return call("notes_append", title=title, text=text)
    if action == "show":
        return call("notes_show", title=title)
    if action == "hide":
        return call("notes_hide")
    if action == "list":
        return call("notes_list", query=text or title)
    return call("notes_delete", title=title)


@cap("reminder", "notes", "Reminders and timers, only for \"remind me\", \"wake me\" or a timer (\"take a note\" is note): set (text, when as said), "
     "list, cancel (text = words in it).",
     {"action": enum("set", "list", "cancel"), "text": S, "when": S}, ["action"], "reversible",
     reads=("list",), if_asked={"set": "wants to be reminded or woken, or wants a timer; not just a note taken"}, open=needs.reminder)
def _reminder(action, text="", when=""):
    if action == "set":
        return call("reminder_set", text=text or "reminder", when=when or text)  # "a timer for 20 minutes" says when
    if action == "list":
        return call("reminder_list")
    return call("reminder_cancel", words=text)


# ---- audio

@cap("audio_state", "audio", "Sound devices, the default output, volumes, what is muted and which apps are playing. First step for "
     "\"why is there no sound\" or \"I can't hear anything\"; not the screen.")
def _audio_state():
    return {"ok": True, "devices": call("audio_get_devices"), "apps": call("audio_get_app_streams")}


@cap("audio_volume", "audio", "Set or change the volume: percent = the level to end at (0-100, 'to 30'), or change = up / down, by = "
     "how much ('by 10'); app = one app only (empty = the whole PC).",
     {"percent": I, "change": enum("", "up", "down"), "by": I, "app": S}, [], "reversible")
def _audio_volume(percent=None, change="", app="", by=None):
    if app and any(app.strip().lower() in (str(s.get("description")).lower(), str(s.get("name")).lower())
                   for s in call("audio_get_devices").get("sinks") or []):
        app = ""  # a speaker or headset is not an app: its volume is the PC's
    if app and percent is None and change:
        streams = call("audio_get_app_streams", app=app).get("streams") or []
        if not streams:
            return failed(f"{app} isn't playing any sound right now")
        step = int(by or 10)
        percent = max(0, min(100, int(streams[0].get("volume") or 0) + (step if change == "up" else -step)))
    if app and percent is not None:
        return call("audio_set_app_volume", app=app, percent=int(percent))
    if percent is not None:
        return call("volume_set", percent=int(percent))
    if change:
        return call("volume_set", change=change, **({"by": int(by)} if by else {}))
    return failed("say a volume level or up / down")


@cap("audio_mute", "audio", "Mute or unmute: app = one app, empty = the PC's output.", {"app": S, "mute": B},
     ["mute"], "reversible")
def _audio_mute(mute, app=""):
    if app:
        return call("audio_set_app_mute", app=app, mute=bool(mute))
    return call("audio_set_device_mute", sink="", mute=bool(mute))


@cap("audio_output", "audio", "Switch the sound to another output device (TV/HDMI, speakers, headset, "
     "Bluetooth headphones). app = the app or game whose sound it is, when one is named; empty = all sound.",
     {"device": S, "app": S}, ["device"], "reversible", open=needs.output, tidy=_app_said)
def _audio_output(device, app=""):
    if app:
        return call("audio_route_app", app=app, sink=device)
    return call("audio_switch_output", device=device)


@cap("bluetooth", "audio", "Bluetooth: list devices, connect or disconnect one, battery level, scan = find new devices, "
     "pair = add a new one by name.",
     {"action": enum("list", "connect", "disconnect", "battery", "scan", "pair"), "device": S}, ["action"], "reversible",
     reads=("list", "battery", "scan"), asks=("pair",),
     if_asked={"pair": "says to pair or add a new device, not just to connect one they already have"}, open=needs.bluetooth)
def _bluetooth(action, device=""):
    if action == "battery":
        return call("bluetooth_battery", device=device)
    if action == "scan" or action == "pair" and not device:
        return call("bluetooth_scan")
    if action == "list" or not device:
        return call("bluetooth_devices")
    return call(f"bluetooth_{action}", device=device)


# ---- display

@cap("display_state", "display", "What the screen is set to right now (\"is VRR on\", \"is there an fps limit\"): about = picture (resolution, refresh rate, HDR, VRR, FPS limit, night mode and every other "
     "picture option), modes (what the screen can do), hdr (brightness and support), performance (fps), effects (ReShade), app (what is in front).",
     {"about": enum("picture", "modes", "hdr", "performance", "effects", "app")}, tidy=_about_said)
def _display_state(about="picture"):
    if _session() != "gamescope":
        return call("display_get")
    return call({"modes": "gamescope_get_modes", "hdr": "gamescope_get_hdr_state", "performance": "gamescope_get_performance",
                 "effects": "gamescope_list_reshade_effects", "app": "gamescope_get_focus"}.get(about, "gamescope_get_display_state"))


@cap("display_option", "display", "Gamescope's own technical options by name, for what display_tune doesn't have: list them, or set one (\"the gamescope option X\").",
     {"action": enum("list", "set"), "name": S, "value": S}, ["action"], "reversible", reads=("list",),
     available=lambda: _session() == "gamescope", if_asked={"set": "names an option of gamescope to set"}, tidy=_option_said)
def _display_option(action, name="", value=""):
    options = call("gamescope_list_convars")
    if action == "list" or not options.get("ok"):
        return options
    known = options.get("convars") or {}
    want = _norm(name).replace("option", "").split()
    fit = [k for k in known if want and all(w in _norm(k) for w in want)]
    key = name if name in known else fit[0] if len(fit) == 1 else ""
    if not key:
        return failed(f"gamescope has no option {name}" + (f"; it has {', '.join(fit[:6])}" if fit else ""))
    text = str(value).strip().lower()
    return call("gamescope_set_convar", name=key, value="true" if text in ("on", "yes") else "false" if text in ("off", "no") else text)


@cap("display_set", "display", "Change the screen: resolution ('1080p', '4k', '2560x1440'), refresh (Hz), "
     "hdr (turn HDR on or off), scale (desktop only).", {"resolution": S, "refresh": I, "hdr": B, "scale": {"type": "number"}},
     [], "reversible", tidy=_screen_numbers, traits=("device",), open=needs.resolution)
def _display_set(resolution="", refresh=None, hdr=None, scale=None):
    if _session() != "gamescope":
        args = {k: v for k, v in (("resolution", resolution), ("refresh", refresh), ("hdr", hdr),
                                  ("scale", scale)) if v not in (None, "")}
        return call("display_set", **args) if args else failed("nothing to change was given")
    results = []
    if resolution:
        from voicepilot.skills import games

        running = games.running()
        app = running[0]["name"] if running else ""
        results.append(call("gamescope_set_game_resolution", app=app, resolution=resolution))
    if refresh:
        results.append(call("gamescope_set_refresh_rate", hz=int(refresh)))
    if hdr is not None:
        results.append(call("gamescope_set_hdr", enabled=bool(hdr)))
    if scale:
        results.append(unavailable("scale is a desktop setting; Game Mode scales each game instead"))
    if not results:
        return failed("nothing to change was given")
    out = {"ok": all(r.get("ok") for r in results), "results": results}
    marks = [r["verified"] for r in results if "verified" in r]
    if marks:
        out["verified"] = False if False in marks else None if None in marks else True
    bad = next((r for r in results if not r.get("ok")), None)
    if bad:
        out["reason"] = outcome.reason(bad)
        out["outcome"] = outcome.of(bad)
    return out


_TUNE = {"fps_limit": ("gamescope_set_fps_limit", "fps", int), "vrr": ("gamescope_set_vrr", "enabled", bool),
         "night_mode": ("gamescope_set_night_mode", "strength", int),
         "brightness": ("gamescope_set_brightness", "percent", int),
         "low_latency": ("gamescope_set_low_latency", "enabled", bool),
         "tearing": ("gamescope_set_tearing", "allowed", bool), "scaling": ("gamescope_set_scaling", "filter", str),
         "sharpness": ("gamescope_set_scaling", "sharpness", int),
         "vibrance": ("gamescope_set_color_vibrance", "percent", int), "underscan": ("gamescope_set_underscan", "level", int),
         "fake_hdr": ("gamescope_set_hdr_itm", "enabled", bool),
         "sdr_brightness": ("gamescope_set_sdr_brightness_in_hdr", "nits", int), "blur": ("gamescope_set_blur", "mode", str),
         "reshade": ("gamescope_set_reshade", "effect", str), "composite": ("gamescope_set_composite_force", "enabled", bool),
         "overlay": ("steam_set_performance_overlay", "level", int)}
_ON = {"1", "true", "on", "yes", "enable", "enabled", "allow", "allowed"}
_OFF = {"hidden", "hide", "0", "false", "off", "no", "none", "disable", "disabled", "unlimited", "remove"}


@cap("display_tune", "display", "Picture options: hdr (on/off), and in Game Mode fps_limit (0 = none), vrr (variable refresh rate; a game's vsync is game_setting), night_mode (0-100), "
     "brightness (%), low_latency, tearing, scaling (fsr, nis, sgsr, linear, nearest, pixel), sharpness (0-20, 0 = sharpest), "
     "vibrance (0-100), underscan (0-50, when a TV cuts off the edges), fake_hdr (on/off: HDR look for SDR games), "
     "sdr_brightness (nits, in HDR), blur, composite (on = force composition, off = stop forcing it), reshade (an effect's name or off), overlay (performance overlay: 0 = hidden, to 4 = everything).",
     {"setting": enum("hdr", *_TUNE), "value": S}, ["setting", "value"], "reversible",
     leave_out=lambda: {} if _session() == "gamescope" else {"setting": ("fake_hdr",)}, tidy=_said_number, traits=("device",), open=needs.picture)
def _display_tune(setting, value):
    value = str(value).strip(" \t.,:;!'\"")
    if setting == "hdr":
        return _display_set(hdr=value.lower() in _ON) if value.lower() in _ON | _OFF else failed(f"hdr needs on or off, not '{value[:30]}'")
    if setting == "vrr" and _session() != "gamescope" and str(value).strip().lower() in _ON | _OFF:
        return call("display_vrr", enabled=str(value).strip().lower() in _ON)
    if _session() != "gamescope":
        return unavailable(f"{setting.replace('_', ' ')} is a Game Mode (gamescope) option; on the desktop it "
                           "is set in the game or in KDE's display settings")
    tool, arg, kind = _TUNE[setting]
    text = str(value).strip().lower()
    if setting == "underscan":
        text = text.lstrip("-+ ")  # how far to shrink: a sign means nothing here
    number = re.fullmatch(r"(\d{1,4})(?:\.\d+)?\s*(%|percent|fps|hz|frames?.*)?", text)
    if kind is int and not number:  # "capped at 60", "fps_limit(60)": one number can only mean that one
        found = re.findall(r"-?\d{1,4}", text)
        number = re.fullmatch(r"(\d+)", found[0]) if len(found) == 1 else None
    if kind is bool:
        v = True if text in _ON else False if text in _OFF else None
    elif kind is int:  # "on" has a sensible meaning only for a few; never guess any other number
        v = int(number.group(1)) if number else 0 if text in _OFF and setting != "brightness" else \
            {"night_mode": 50, "overlay": 1, "underscan": 5}.get(setting) if text in _ON or text == setting or text.endswith(f" {setting}") else \
            _LEVEL.get(text) if setting in ("brightness", "vibrance", "night_mode") else None
    else:
        v = text or None
        if setting == "blur" and text in _ON | _OFF:
            v = "always" if text in _ON else "off"
        if setting == "reshade":
            v = "" if text in _OFF or not text else value
    if v is None:
        return {"ok": False, "error": f"{setting} needs " + ("on or off" if kind is bool else "a number")
                + f", not '{text[:30]}'"}
    return call(tool, **{arg: v})


@cap("screenshot", "display", "Take a screenshot: in Game Mode Steam's own, on the desktop a file in Pictures.", {}, [], "reversible")
def _screenshot():
    if _session() == "gamescope":
        return call("steam_take_screenshot")
    return call("display_screenshot")


# ---- system

@cap("network", "system", "The PC's internet and Wi-Fi: status (am I online? which network?), connect to a known network, "
     "wifi_on, wifi_off.", {"action": enum("status", "connect", "wifi_on", "wifi_off"), "network": S}, ["action"],
     "reversible", reads=("status",), asks=("connect", "wifi_on", "wifi_off"))
def _network(action, network=""):
    if action == "status":
        return call("network_status")
    if action == "connect":
        return call("network_connect", network=network) if network else failed("which network?")
    return call("network_wifi", on=action == "wifi_on")


@cap("session_mode", "system", "Switch the PC to Game Mode or to the desktop (closes all apps).",
     {"to": enum("game_mode", "desktop")}, ["to"], "sensitive", traits=("silent",),
     if_asked="wants to switch the whole PC between Game Mode and the desktop")
def _session_mode(to):
    return call("session_switch", to=to)


@cap("system_info", "system", "Facts about this PC: free disk space, memory, uptime, hardware, OS, drivers.")
def _system_info():
    from voicepilot.integrations import system

    return {"ok": True, "now": system.now(), **{k: v for k, v in call("system_facts").items() if k != "ok"}}


@cap("performance", "system", "Why the PC or a game is slow, stutters or is hot: checks load, temperatures, memory and busy "
     "programs and names the likely cause.")
def _performance():
    return call("performance_check")


@cap("power", "system", "Put the PC to sleep, restart it or shut it down. when = later, as said ('in 30 minutes', 'at 11 pm', "
     "'downloads finished'); empty = now. status = is a sleep timer set, cancel_timer = call it off. "
     "gpu_limit = read the graphics card's power limit, set_gpu_limit = change it (watts).",
     {"action": enum("sleep", "restart", "shutdown", "status", "cancel_timer", "gpu_limit", "set_gpu_limit"), "when": S,
      "watts": I}, ["action"], "reversible", reads=("status", "gpu_limit"), traits=("silent",),
     asks=("sleep", "restart", "shutdown", "set_gpu_limit"),
     if_asked={"sleep": "wants the PC to go to sleep, now or later", "restart": "wants the PC restarted", "shutdown": "wants the PC turned off",
               "set_gpu_limit": "wants the graphics card's power limit changed"}, tidy=_power_time)
def _power(action, when="", watts=None):
    from voicepilot.core import watchers

    if action == "gpu_limit":
        return call("gpu_power")
    if action == "set_gpu_limit":
        return call("gpu_power", watts=int(watts)) if watts else failed("how many watts?")
    if action == "status":
        return watchers.status()
    if action == "cancel_timer":
        had = watchers.cancel_timer()
        return {"ok": True, "message": "The sleep timer is off." if had else "No sleep timer was set."}
    if when and str(when).strip().lower() not in ("now", "right now", "immediately"):
        return watchers.set_timer(action, str(when))
    return call(watchers.TOOL[action])


@cap("game_profile", "games", "Settings one game always gets while it runs: fps_limit (Game Mode), hdr, output (sound device). "
     "Set when it starts, put back when it ends. No game = the running one. (What is set right now: display_state.)",
     {"action": enum("set", "list", "delete"), "game": S, "fps_limit": I, "hdr": B, "output": S}, ["action"], "reversible",
     reads=("list",), if_asked={"set": "wants a setting for one game every time it runs, not just now", "delete": "wants a game's own settings removed"})
def _game_profile(action, game="", fps_limit=None, hdr=None, output=""):
    from voicepilot.core import watchers
    from voicepilot.skills import games

    if action == "list":
        return {"ok": True, "profiles": [{k: v for k, v in p.items() if k != "appid"} for p in watchers.profiles()]}
    if game:
        found = games.resolve(game).get("game")
    else:
        found = next(iter(games.running()), None)
    if not found:
        return failed("which game? none is running")
    appid, name = str(found["appid"]), found["name"]
    if action == "delete":
        had = watchers.delete_profile(appid)
        return {"ok": had, **({"message": f"{name} has no settings of its own any more."} if had else
                              {"error": f"{name} has no settings of its own"})}
    want = {k: v for k, v in (("fps_limit", fps_limit), ("hdr", hdr), ("output", output)) if v not in (None, "")}
    if not want:
        return failed("say an FPS limit, HDR on or off, or a sound output")
    if want.get("fps_limit", 0) < 0:
        return failed("the FPS limit can't be negative")
    now = watchers.set_profile(appid, name, want)
    parts = [f"an FPS limit of {now['fps_limit']}" if now.get("fps_limit") else "no FPS limit"] if "fps_limit" in now else []
    parts += [f"HDR {'on' if now['hdr'] else 'off'}"] if "hdr" in now else []
    parts += [f"sound on {now['output']}"] if now.get("output") else []
    note = " The FPS limit works in Game Mode only." if "fps_limit" in want and _session() != "gamescope" else ""
    return {"ok": True, "message": f"From now on {name} runs with {', '.join(parts)}.{note}"}


# ---- registry hooks

# Capabilities that act on their own (Rory's DevTools browser), not through an internal tool.
_BROWSER_CAPS = {"web_open", "search_web", "web_look", "web_click", "web_read", "mail_open"}


def direct() -> set[str]:
    return set(_BROWSER_CAPS) if _own_browser() else set()


def install() -> None:
    """Mark reused tools as capabilities, everything else internal. Called by tools.load()."""
    for name, group in REUSE.items():
        t = registry.TOOLS.get(name)
        if t is not None:
            t.cap = True
            t.domain = group
            CAPS[name] = t
    try:  # tools of remote MCP services the user connected are offered as they are, in one group
        from voicepilot.integrations import mcp_bridge

        names = sorted(mcp_bridge.bridge().remote)
    except Exception:  # noqa: BLE001
        names = []
    if names:
        GROUPS["services"] = "the user's connected online services: " + ", ".join(names)
        for t in registry.TOOLS.values():
            if t.domain == "services":
                t.cap = True
                CAPS[t.name] = t


def for_groups(groups: list[str]) -> list[Tool]:
    """The capability tools of these groups plus the core that can be used now, in a stable order."""
    registry.load()
    names = [n for n, t in CAPS.items() if t.domain in groups]
    out = []
    for n in CORE + names:
        t = CAPS.get(n)
        if t is not None and t not in out and t.permission != "blocked" and t.usable():
            out.append(t)
    return out
