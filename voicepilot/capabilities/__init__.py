"""One tool per capability: the only tools the agent model is offered.

Each capability has a plain name and dispatches by session (KDE desktop or Gamescope) to the existing
implementations (MCP servers, v2 skills, kwin, gamescope), which stay registered but internal.
A capability that cannot work here returns unsupported with the reason, so Rory can explain it.
"""

from __future__ import annotations

import logging
import re
import urllib.parse

from voicepilot.agent import tools as registry
from voicepilot.agent.tools import Tool

log = logging.getLogger("voicepilot.capabilities")

GROUPS = {
    "apps": "open, close, focus or minimize desktop apps and windows (browsers, Discord, file manager...)",
    "games": "launch or close a game, its in-game settings, controls, pause menu, game info",
    "steam": "Steam client: library, store, downloads, friends list, chat messages, Steam settings, installs",
    "screen": "look at the screen and click, type, scroll or press keys on what is visible (buttons, popups, "
              "banners, menus, web pages), or work out a task on screen step by step",
    "typing": "type text or press keys where the focus is, or say something in a game's chat",
    "web": "open a website or search the web, and click, type or read on web pages (cookie banners, forms, "
           "results) in the browser",
    "mail": "Gmail and Google Calendar: read or draft mail, open the calendar, create events",
    "notes": "notes shown on screen, reminders and timers",
    "audio": "volume, mute, sound output device, Bluetooth headphones and devices",
    "display": "resolution, refresh rate, HDR, scaling, fps limit, VRR, night mode",
    "system": "PC facts (hardware, OS), restart or shut down the PC",
    "assistant": "what Rory can do, what it just did, what it remembers, remember a preference",
}
CORE = ["ui_look", "ui_click", "assistant_what_happened", "memory_search"]
# Existing tools offered as they are (already one per capability), with their group.
REUSE = {"ui_look": "screen", "ui_click": "screen", "ui_type": "screen", "ui_key": "screen",
         "ui_scroll": "screen", "game_controls": "games", "game_menu": "games", "game_chat": "typing",
         "calendar_open": "mail", "calendar_create": "mail",
         "memory_search": "assistant", "memory_save_preference": "assistant",
         "assistant_help": "assistant", "assistant_what_happened": "assistant"}
CAPS: dict[str, Tool] = {}
INTERNAL = registry.SHADOWED  # internal tools that share a capability's name


def _session() -> str:
    from voicepilot.integrations import input_tools

    return "gamescope" if input_tools._session() == "gamescope" else "desktop"


def unsupported(reason: str) -> dict:
    return {"ok": False, "unsupported": True, "reason": reason}


def call(name: str, **args) -> dict:
    """Run an internal tool, with its own verify folded into the result."""
    t = INTERNAL.get(name) or registry.TOOLS.get(name)
    if t is None or getattr(t, "cap", False) and t.name not in REUSE:
        return unsupported(f"{name} is not available on this PC")
    try:
        if t.available is not None and not t.available():
            return unsupported(f"{name} is not available right now")
    except Exception:  # noqa: BLE001
        pass
    result = t.run(**args)
    if not isinstance(result, dict):
        result = {"ok": bool(result), "result": result}
    if t.verify is not None and result.get("ok"):
        try:
            good, why = t.verify(args, result)
            result.setdefault("verified", None if good is None else bool(good))  # None: nothing reports it
            if good is not None and not good:
                result.update(ok=False, why=why)
        except Exception:  # noqa: BLE001 - a verify probe never breaks the action
            log.exception("verify of %s failed", name)
    result.setdefault("via", name)
    return result


def cap(name: str, group: str, description: str, params: dict | None = None, required: list | None = None,
        permission: str = "read", reads: tuple = (), asks: tuple = ()):
    def register(fn):
        def run(**args):
            return fn(**{k: v for k, v in args.items() if k in (params or {})})
        t = Tool(name, group, description, run, params or {}, required or [], permission,
                 reads=tuple(reads), asks=tuple(asks))
        t.cap = True
        CAPS[name] = t
        registry.add(t)
        return fn
    return register


S = {"type": "string"}
B = {"type": "boolean"}
I = {"type": "integer"}


def enum(*values):
    return {"type": "string", "enum": list(values)}


# ---- apps and windows

@cap("app_open", "apps", "Start a desktop app that is not a game (browser, Discord, file manager, ...).",
     {"name": S}, ["name"], "reversible")
def _app_open(name):
    if _session() == "gamescope":
        return call("gamescope_focus_app", app=name) if name else unsupported("no app named")
    return call("do_open_app", app=name)


def _window(goal, name):
    if _session() == "gamescope":
        return unsupported("Game Mode shows one app at a time; it has no desktop windows to " + goal)
    return call("do_window", goal=goal, app=name)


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
    return _window("minimize", "" if name.lower() in ("all", "everything", "") else name)


@cap("windows", "apps", "The open windows or apps, and which one is focused.")
def _windows():
    return call("gamescope_list_apps") if _session() == "gamescope" else call("desktop_windows")


# ---- games

@cap("game_launch", "games", "Start an installed game.", {"game": S}, ["game"], "reversible")
def _game_launch(game):
    return call("steam_launch", game=game)


@cap("game_close", "games", "Quit, exit or close a running game (game empty = the one running now).", {"game": S}, [],
     "reversible")
def _game_close(game=""):
    return call("steam_close", game=game) if game else call("do_close_game", game="")


@cap("game_info", "games", "Facts about a game: will it run (ProtonDB), how long to beat, patch notes, status.",
     {"game": S, "question": S}, ["game"])
def _game_info(game, question=""):
    return call("do_game_info", game=game, goal=question)


@cap("game_setting", "games", "Change a setting inside a game (graphics, resolution, in-game audio, fps...).",
     {"game": S, "setting": S, "value": S}, ["setting"], "reversible")
def _game_setting(setting, value="", game=""):
    goal = f"set {setting} to {value}" if value else setting
    return call("do_change_setting", goal=goal + (f" in {game}" if game else ""))


@cap("game_rebind", "games", "Change a key or button binding in a game. goal = e.g. 'bind jump to B'.",
     {"goal": S}, ["goal"], "reversible")
def _game_rebind(goal):
    return call("do_change_controls", goal=goal)


# ---- steam

@cap("steam_page", "steam", "Open a Steam client page: library, store, downloads, friends (the friends list), "
     "profile, news, screenshots, settings (tab = a settings tab), or a game's page (game, section = page, "
     "properties, controller, achievements, ...).", {"page": S, "tab": S, "game": S, "section": S}, [])
def _steam_page(page="", tab="", game="", section=""):
    if game:
        return call("steam_open_game_page", game=game, section=section or "page")
    return call("steam_open_page", page=page or "library", tab=tab)


@cap("steam_setting", "steam", "Change one of Steam's own settings, in words: startup movie, overlay, "
     "Reduce Motion, download limits, notifications, language...",
     {"change": S}, ["change"], "reversible")
def _steam_setting(change):
    return call("steam_set_setting", request=change)


@cap("steam_download", "steam", "Downloads and updates: list, pause, resume, queue or remove. "
     "game = only that game's; empty = all of them.",
     {"action": enum("list", "pause", "resume", "queue", "remove"), "game": S}, ["action"], "reversible",
     reads=("list",))
def _steam_download(action, game=""):
    if str(game).strip().lower() in ("all", "everything", "all of them", "downloads", "all downloads"):
        game = ""
    if action == "list":
        return call("steam_get_downloads")
    if not game:
        if action in ("pause", "resume"):
            return call("steam_pause_all_downloads", paused=action == "pause")
        return unsupported(f"which game's download should I {action}?")
    return call(f"steam_{action}_download", game=game)


@cap("steam_install", "steam", "Open Steam's install dialog for a game the user owns.", {"game": S}, ["game"],
     "sensitive")
def _steam_install(game):
    return call("steam_install", game=game)


@cap("steam_uninstall", "steam", "Uninstall a game.", {"game": S}, ["game"], "sensitive")
def _steam_uninstall(game):
    return call("steam_uninstall", game=game)


@cap("steam_verify", "steam", "Verify a game's files (repairs broken ones).", {"game": S}, ["game"], "sensitive")
def _steam_verify(game):
    return call("steam_verify_files", game=game)


@cap("steam_launch_options", "steam", "Set a game's launch options ('' clears them).",
     {"game": S, "options": S}, ["game", "options"], "reversible")
def _steam_launch_options(game, options):
    return call("steam_set_launch_options", game=game, options=options)


@cap("steam_proton", "steam", "Choose the Proton version (compatibility tool) a game runs with, e.g. 'Proton Experimental' "
     "or 'GE-Proton'. version 'default' = Steam's choice.", {"game": S, "version": S}, ["game", "version"], "reversible")
def _steam_proton(game, version):
    if str(version).strip().lower() in ("", "default", "none", "steam's choice", "automatic"):
        return call("steam_clear_compat_tool", game=game)
    return call("steam_set_compat_tool", game=game, tool=version)


_CLIENT = {"go_offline": ("steam_set_offline", {"offline": True}), "go_online": ("steam_set_offline", {"offline": False}),
           "check_updates": ("steam_check_for_updates", {}), "restart_steam": ("steam_restart_steam", {}),
           "open_big_picture": ("steam_open_big_picture", {}), "exit_big_picture": ("steam_exit_big_picture", {})}


@cap("steam_client", "steam", "The Steam client itself: go offline or online, check for client updates, restart Steam, "
     "open or leave Big Picture.", {"action": enum(*_CLIENT)}, ["action"], "reversible")
def _steam_client(action):
    tool, args = _CLIENT[action]
    return call(tool, **args)


@cap("steam_friends", "steam", "The user's Steam friends and what they're playing.", {"online_only": B})
def _steam_friends(online_only=True):
    return call("steam_list_friends", online_only=online_only)


@cap("steam_message", "steam", "Send a Steam chat message to a friend.", {"friend": S, "text": S},
     ["friend", "text"], "sensitive")
def _steam_message(friend, text):
    return call("steam_send_message", friend=friend, text=text)


@cap("steam_state", "steam", "Steam's state: mode (desktop or Big Picture), online, which page is open.")
def _steam_state():
    state = call("steam_get_client_state")
    page = call("steam_get_current_page")
    return {"ok": bool(state.get("ok", True)), "client": state, "page": page}


@cap("game_library", "steam", "Where a game sits in the Steam library: favorite, unfavorite, hide, unhide; or when Steam "
     "updates it: update_always, update_on_launch, update_first.",
     {"game": S, "action": enum("favorite", "unfavorite", "hide", "unhide", "update_always", "update_on_launch",
                                "update_first")}, ["game", "action"], "reversible")
def _game_library(game, action):
    if action.startswith("update_"):
        return call("steam_set_auto_update", game=game, when=action.removeprefix("update_"))
    if action in ("hide", "unhide"):
        return call("steam_set_hidden", game=game, hidden=action == "hide")
    return call("steam_set_favorite", game=game, favorite=action == "favorite")


@cap("game_progress", "games", "The user's own progress in a game: hours played, last played, achievements.",
     {"game": S}, ["game"])
def _game_progress(game):
    return call("steam_get_progress", game=game)


@cap("steam_add_app", "steam", "Add an installed Linux app (not a Steam game) to the Steam library.", {"app": S}, ["app"],
     "reversible")
def _steam_add_app(app):
    return call("steam_add_shortcut", app=app)


@cap("steam_invite", "steam", "Invite a Steam friend to the running game.", {"friend": S}, ["friend"], "sensitive")
def _steam_invite(friend):
    return call("steam_invite_to_game", friend=friend)


@cap("controller", "steam", "The gamepad: list = which are connected, turn_off, identify (it rumbles).",
     {"action": enum("list", "turn_off", "identify")}, ["action"], "reversible", reads=("list",))
def _controller(action):
    return call("steam_get_controllers" if action == "list" else f"steam_{action}_controller")


@cap("steam_music", "steam", "Steam music: play or pause, next or previous track, louder, quieter, shuffle on or off.",
     {"action": enum("play_pause", "next", "previous", "louder", "quieter", "shuffle_on", "shuffle_off")}, ["action"],
     "reversible")
def _steam_music(action):
    if action in ("louder", "quieter"):
        return call("steam_music_volume", direction="up" if action == "louder" else "down")
    if action.startswith("shuffle"):
        return call("steam_music_shuffle", on=action == "shuffle_on")
    return call(f"steam_music_{action}")


# ---- screen, typing, web

@cap("screen_task", "screen", "Work out a task on screen by looking and using mouse and keyboard, step by step. "
     "Use when no other tool fits.", {"goal": S}, ["goal"], "reversible")
def _screen_task(goal):
    return call("do_screen_task", goal=goal)


@cap("type_text", "typing", "Type text where the focus is now; submit = press Enter after.",
     {"text": S, "submit": B}, ["text"], "reversible")
def _type_text(text, submit=False):
    return call("keyboard_type", text=text, submit=submit)


@cap("press_keys", "typing", "Press keys in order: 'enter', 'esc', 'tab', 'ctrl+l', ...", {"keys": S}, ["keys"],
     "reversible")
def _press_keys(keys):
    return call("keyboard_press", keys=keys)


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


@cap("web_open", "web", "Open a website by name or address in the browser.", {"site": S, "new_tab": B}, ["site"],
     "reversible")
def _web_open(site, new_tab=False):
    return _cdp_or(lambda: call("browser_go", url=site, new_tab=new_tab),
                   lambda: _cdp().open_url(_url(site), new_tab=new_tab))


@cap("search_web", "web", "Search the web for something in the browser.", {"query": S}, ["query"], "reversible")
def _search_web(query):
    return _cdp_or(lambda: call("web_search", query=query),
                   lambda: _cdp().open_url("https://www.google.com/search?q=" + urllib.parse.quote(query)))


@cap("web_look", "web", "What the browser page shows now: its buttons, links, fields and text, each with a #id "
     "(popups and cookie banners included).")
def _web_look():
    return _cdp_or(lambda: call("ui_look"), lambda: _cdp().look())


@cap("web_click", "web", "Click a button or link on the web page: target = its visible text or #id from web_look. "
     "Reports whether the page changed.", {"target": S}, ["target"], "reversible")
def _web_click(target):
    return _cdp_or(lambda: call("ui_click", target=target), lambda: _cdp().click(target))


@cap("web_type", "web", "Type into a field on the web page: field = its label or #id (empty = the focused one); "
     "submit = press Enter after.", {"text": S, "field": S, "submit": B}, ["text"], "reversible")
def _web_type(text, field="", submit=False):
    return _cdp_or(lambda: call("ui_type", text=text, field=field, submit=submit),
                   lambda: _cdp().type_text(text, field=field, submit=submit))


@cap("web_read", "web", "Read the text of the web page open in the browser (articles, results, mail lists).")
def _web_read():
    return _cdp_or(lambda: call("ui_look"), lambda: _cdp().read())


# ---- mail

@cap("mail_open", "mail", "Open Gmail in the browser: the inbox, or a search (query). Returns what it shows.",
     {"query": S})
def _mail_open(query=""):
    url = "https://mail.google.com/mail/u/0/#" + ("search/" + urllib.parse.quote(query) if query else "inbox")
    return _cdp_or(lambda: call("gmail_open", query=query), lambda: _signed_out(_cdp().open_url(url)))


@cap("mail_draft", "mail", "Start an email with recipient, subject and body filled in (not sent).",
     {"to": S, "subject": S, "body": S}, ["to"], "reversible")
def _mail_draft(to, subject="", body=""):
    return call("gmail_compose", to=to, subject=subject, body=body)


@cap("mail_send", "mail", "Send the email open in Gmail's compose window.", {"to": S, "subject": S}, [],
     "sensitive")
def _mail_send(to="", subject=""):
    return call("gmail_send", to=to, subject=subject)


# ---- notes and reminders

@cap("note", "notes", "Notes: create (title, text), append (title, text), show on screen (title), hide, list "
     "(query in text), delete (title).", {"action": enum("create", "append", "show", "hide", "list", "delete"),
                                           "title": S, "text": S}, ["action"], "reversible",
     reads=("list", "show"), asks=("delete",))
def _note(action, title="", text=""):
    if action == "create":
        if not text:
            title, text = "", title  # a note with only a title: those words are the note
        return call("notes_create", title=title, body=text)
    if action == "append":
        if not text.strip() or not title.strip():
            return {"ok": False, "error": "append needs title (which note) and text (what to add to it), as two arguments"}
        return call("notes_append", title=title, text=text)
    if action == "show":
        return call("notes_show", title=title)
    if action == "hide":
        return call("notes_hide")
    if action == "list":
        return call("notes_list", query=text or title)
    return call("notes_delete", title=title)


@cap("reminder", "notes", "Reminders and timers: set (text, when as said), list, cancel (text = words in it).",
     {"action": enum("set", "list", "cancel"), "text": S, "when": S}, ["action"], "reversible",
     reads=("list",))
def _reminder(action, text="", when=""):
    if action == "set":
        return call("reminder_set", text=text or "reminder", when=when or text)  # "a timer for 20 minutes" says when
    if action == "list":
        return call("reminder_list")
    return call("reminder_cancel", words=text)


# ---- audio

@cap("audio_state", "audio", "Sound devices, the default output, volumes and which apps are playing.")
def _audio_state():
    return {"ok": True, "devices": call("audio_get_devices"), "apps": call("audio_get_app_streams")}


@cap("audio_volume", "audio", "Set or change the volume: percent (0-100) when a number is said, or change = up / down; app = one "
     "app only (empty = the whole PC).", {"percent": I, "change": enum("", "up", "down"), "app": S}, [], "reversible")
def _audio_volume(percent=None, change="", app=""):
    if app and percent is not None:
        return call("audio_set_app_volume", app=app, percent=int(percent))
    if percent is not None:
        return call("do_set_volume", goal="set", text=f"{int(percent)}%")
    if change:
        return call("do_set_volume", goal="increase" if change == "up" else "decrease", text="")
    return unsupported("say a volume level or up / down")


@cap("audio_mute", "audio", "Mute or unmute: app = one app, empty = the PC's output.", {"app": S, "mute": B},
     ["mute"], "reversible")
def _audio_mute(mute, app=""):
    if app:
        return call("audio_set_app_mute", app=app, mute=bool(mute))
    return call("audio_set_device_mute", sink="", mute=bool(mute))


@cap("audio_output", "audio", "Switch the sound to another output device (TV/HDMI, speakers, headset, "
     "Bluetooth headphones).", {"device": S}, ["device"], "reversible")
def _audio_output(device):
    return call("audio_switch_output", device=device)


@cap("bluetooth", "audio", "Bluetooth: list devices, connect or disconnect one.",
     {"action": enum("list", "connect", "disconnect"), "device": S}, ["action"], "reversible", reads=("list",))
def _bluetooth(action, device=""):
    if action == "list" or not device:
        return call("bluetooth_devices")
    return call(f"bluetooth_{action}", device=device)


# ---- display

@cap("display_state", "display", "The screen's current resolution, refresh rate, HDR and scale.")
def _display_state():
    return call("gamescope_get_display_state") if _session() == "gamescope" else call("display_get")


@cap("display_set", "display", "Change the screen: resolution ('1080p', '4k', '2560x1440'), refresh (Hz), "
     "hdr (turn HDR on or off), scale (desktop only).", {"resolution": S, "refresh": I, "hdr": B, "scale": {"type": "number"}},
     [], "reversible")
def _display_set(resolution="", refresh=None, hdr=None, scale=None):
    if _session() != "gamescope":
        args = {k: v for k, v in (("resolution", resolution), ("refresh", refresh), ("hdr", hdr),
                                  ("scale", scale)) if v not in (None, "")}
        return call("display_set", **args) if args else unsupported("nothing to change was given")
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
        results.append(unsupported("scale is a desktop setting; Game Mode scales each game instead"))
    if not results:
        return unsupported("nothing to change was given")
    out = {"ok": all(r.get("ok") for r in results), "results": results}
    marks = [r["verified"] for r in results if "verified" in r]
    if marks:
        out["verified"] = False if False in marks else None if None in marks else True
    bad = next((r for r in results if not r.get("ok")), None)
    if bad:
        out["reason"] = str(bad.get("reason") or bad.get("error") or "")
        out["unsupported"] = bool(bad.get("unsupported") or bad.get("status") == "unsupported")
    return out


_TUNE = {"fps_limit": ("gamescope_set_fps_limit", "fps", int), "vrr": ("gamescope_set_vrr", "enabled", bool),
         "night_mode": ("gamescope_set_night_mode", "strength", int),
         "brightness": ("gamescope_set_brightness", "percent", int),
         "low_latency": ("gamescope_set_low_latency", "enabled", bool),
         "tearing": ("gamescope_set_tearing", "allowed", bool), "scaling": ("gamescope_set_scaling", "filter", str)}
_ON = {"1", "true", "on", "yes", "enable", "enabled", "allow", "allowed"}
_OFF = {"0", "false", "off", "no", "none", "disable", "disabled", "unlimited", "remove"}


@cap("display_tune", "display", "Picture options: hdr (on/off), and in Game Mode fps_limit (0 = none), vrr, night_mode (0-100), "
     "brightness (%), low_latency, tearing, scaling (fsr, nis, sgsr, linear, nearest, pixel).",
     {"setting": enum("hdr", *_TUNE), "value": S}, ["setting", "value"], "reversible")
def _display_tune(setting, value):
    if setting == "vrr" and _session() != "gamescope" and str(value).strip().lower() in _ON | _OFF:
        return call("display_vrr", enabled=str(value).strip().lower() in _ON)
    if setting == "hdr":
        text = str(value).strip().lower()
        return _display_set(hdr=text in _ON) if text in _ON | _OFF else {"ok": False, "error": "hdr needs on or off"}
    if _session() != "gamescope":
        return unsupported(f"{setting.replace('_', ' ')} is a Game Mode (gamescope) option; on the desktop it "
                           "is set in the game or in KDE's display settings")
    tool, arg, kind = _TUNE[setting]
    text = str(value).strip().lower()
    number = re.fullmatch(r"(\d{1,4})(?:\.\d+)?\s*(%|percent|fps|hz|frames?.*)?", text)
    if kind is int and not number:  # "capped at 60", "fps_limit(60)": one number can only mean that one
        found = re.findall(r"\d{1,4}", text)
        number = re.fullmatch(r"(\d+)", found[0]) if len(found) == 1 else None
    if kind is bool:
        v = True if text in _ON else False if text in _OFF else None
    elif kind is int:  # "on" has a sensible meaning only for night mode; never guess a number
        v = int(number.group(1)) if number else 0 if text in _OFF and setting != "brightness" else \
            50 if text in _ON and setting == "night_mode" else None
    else:
        v = text or None
    if v is None:
        return {"ok": False, "error": f"{setting} needs " + ("on or off" if kind is bool else "a number")
                + f", not '{text[:30]}'"}
    return call(tool, **{arg: v})


@cap("screenshot", "display", "Take a screenshot of the screen and save it in Pictures.", {}, [], "reversible")
def _screenshot():
    return call("display_screenshot")


# ---- system

@cap("network", "system", "Internet and Wi-Fi: status (online? which network?), connect to a known network, "
     "wifi_on, wifi_off.", {"action": enum("status", "connect", "wifi_on", "wifi_off"), "network": S}, ["action"],
     "reversible", reads=("status",), asks=("connect", "wifi_on", "wifi_off"))
def _network(action, network=""):
    if action == "status":
        return call("network_status")
    if action == "connect":
        return call("network_connect", network=network) if network else unsupported("which network?")
    return call("network_wifi", on=action == "wifi_on")


@cap("session_mode", "system", "Switch the PC to Game Mode or to the desktop (closes all apps).",
     {"to": enum("game_mode", "desktop")}, ["to"], "sensitive")
def _session_mode(to):
    return call("session_switch", to=to)


@cap("system_info", "system", "Facts about this PC: hardware, OS, drivers, uptime.")
def _system_info():
    return call("system_facts")


@cap("power", "system", "Put the PC to sleep, restart it or shut it down.", {"action": enum("sleep", "restart", "shutdown")},
     ["action"], "sensitive")
def _power(action):
    return call({"sleep": "steam_suspend", "restart": "steam_restart_pc"}.get(action, "steam_shutdown_pc"))


# ---- registry hooks

# Capabilities that act on their own (Rory's DevTools browser), not through an internal tool.
_BROWSER_CAPS = {"web_open", "search_web", "web_look", "web_click", "web_type", "web_read", "mail_open"}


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
    """The capability tools of these groups plus the core, in a stable order."""
    registry.load()
    names = [n for n, t in CAPS.items() if t.domain in groups]
    out = []
    for n in CORE + names:
        t = CAPS.get(n)
        if t is not None and t not in out and t.permission != "blocked":
            out.append(t)
    return out
