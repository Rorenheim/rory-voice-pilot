"""What each capability must know before it runs (agent/gaps.py): one small function per kind of thing.

(args, the user's words) -> None: all is known; a Gap: ask; or another step that fits better.
Names come from this PC's own lists, never from here.
"""

from __future__ import annotations

import re

from voicepilot.agent.gaps import Gap, named, tokens, which


def _call(name: str, /, **args) -> dict:
    from voicepilot import capabilities

    return capabilities.call(name, **args)


def _digits(words: str) -> bool:
    return bool(re.search(r"\d", words))


# ---- games and people

def game(args, words):
    """The plan says "The Witcher 3" where the user said "the witcher" and there are two of them."""
    from voicepilot.skills import games

    planned = str(args.get("game") or "")
    if not planned:
        return None
    names = [g["name"] for g in games.installed()]
    fit = named(names, words)
    if len(fit) < 2 or named(fit, planned) == [] or len({frozenset(tokens(n) & tokens(words)) for n in fit}) > 1:
        return None  # clear, not said (it, a nickname, a misheard name), or two different games are talked about
    running = [r["name"] for r in games.running() if r["name"] in fit]
    if running:
        return None if named([planned], running[0]) and tokens(planned) == tokens(running[0]) else ("", {"game": running[0]})
    return Gap(which("Which one", fit), "game", {n: n for n in fit})


def launch(args, words):
    """"What should I play": naming a game is an answer, starting it is not."""
    planned = str(args.get("game") or "")
    if not planned or named([planned], words):
        return game(args, words)
    return Gap(f"Start {planned}?", "game", {"yes": planned}, unless="gives an order to start, launch or resume a game now; asking what to play is not an order")


def _friend(args, words):
    rows = _call("steam_list_friends", online_only=False).get("friends") or []
    names = [str(f.get("name")) for f in rows if isinstance(f, dict)]
    fit = named(names, words)
    return Gap(which("Which one", fit), "friend", {n: n for n in fit}) if len(fit) > 1 and named(fit, str(args.get("friend") or "")) else None


def friend(args, words):
    return _friend(args, words)


def on_screen(args, words):
    """Work on the screen that has a tool of its own."""
    from voicepilot.skills import games

    if re.search(r"\b(?:delete|erase|remove|take out|scratch)\s+(?:the|that|my)?\s*last word\b", words, re.I):
        return "type_text", {"mode": "delete_word"}
    if re.search(r"\b(?:open|show|go to|pull up|bring up)\b.*\b(?:controller|button|gamepad)\s+(?:layout|configuration|settings)\b", words, re.I):
        fit = named([g["name"] for g in games.installed()], words)
        if len(fit) == 1:
            return "steam_page", {"page": "game", "game": fit[0], "section": "controller"}
    return None


def clicked(args, words):
    """"Click on Alex" in Game Mode: a friend is opened by name, whether or not the list is on screen yet."""
    from voicepilot import capabilities

    direct = on_screen(args, words)
    if direct is not None:
        return direct

    said = tokens(args.get("target"))
    if not said or capabilities._session() != "gamescope":
        return None
    rows = _call("steam_list_friends", online_only=False).get("friends") or []
    fit = [str(f.get("name")) for f in rows if isinstance(f, dict) and tokens(f.get("name")) == said]
    if len(fit) == 1:
        return "steam_friend", {"friend": fit[0]}
    from voicepilot.skills import steam_settings

    # "the advanced controller settings": a page of the settings whose tab the user named as well
    pages = [e for e in steam_settings.entries() if e["kind"] == "submenu" and tokens(e["name"]) == said
             and tokens(e["tab"]) <= tokens(words)]
    return ("steam_page", {"page": "settings", "tab": pages[0]["tab"].lower(), "submenu": pages[0]["name"]}) if len(pages) == 1 else None


def library_part(args, words):
    """Screenshots and recordings have a page of their own; they are no part of the library."""
    from voicepilot.skills import games

    show = str(args.get("show") or "")
    if tokens(f"{show} {words}") & {"screenshots", "screenshot", "recordings", "media"}:
        return "steam_page", {"page": "media"}
    game = [g["name"] for g in games.installed() if tokens(g["name"]) and tokens(g["name"]) == tokens(show)]
    return ("steam_page", {"page": "game", "game": game[0]}) if len(game) == 1 else None  # "find Hades in my library"


def store(args, words):
    """"The page of Hades" is its page in the library when it is installed; the store is for buying and prices."""
    from voicepilot.skills import games

    if not args.get("game") or tokens(words) & {"store", "shop", "price", "cost", "costs", "buy", "much", "cheaper", "sale", "wishlist"}:
        return None
    fit = named([g["name"] for g in games.installed()], str(args["game"]))
    return ("steam_page", {"page": "game", "game": fit[0]}) if len(fit) == 1 else None


def message(args, words):
    who = args.get("friend") or args.get("contact") or "them"
    return _friend(args, words) if "friend" in args and _friend(args, words) else \
        None if tokens(args.get("text")) & tokens(words) - tokens(who) else \
        Gap(f"What should I write to {who}?", "text", how="written", unless=f"says what the message to {who} should say")


def close(args, words):
    """"Turn it off", with a game on the screen: the game, or the PC?"""
    return game(args, words) or Gap("The game, or the whole PC?", "", {"the game": ("game_close", {}), "the PC": ("power", {"action": "shutdown"})},
                                    unless="says to close, quit, exit, end or stop a game or an app, or names it; \"turn it off\" alone does not")


# ---- sound and Bluetooth

def output(args, words):
    sinks = _call("audio_get_devices").get("sinks") or []
    names = {str(s.get("description") or s.get("name")): bool(s.get("default")) for s in sinks}
    fit = named(names, words)
    if len(fit) == 1:
        return None
    if len(fit) > 1:
        return Gap(which("Which one", fit), "device", {n: n for n in fit}, loose=True)
    pairs = _headphones(args.get("device"), words)
    if len(pairs) > 1:
        return Gap(which("Which ones", pairs), "device", {n: n for n in pairs})
    others = [n for n, now in names.items() if not now]
    if len(others) < 2:
        return None
    return Gap(which("Where should the sound go", others), "device", {n: n for n in others}, loose=True,
               unless="says or describes the device the sound should go to (TV, headset, speakers, monitor, a brand)")


_KINDS = frozenset(("controller", "gamepad", "pad", "wireless", "bluetooth", "device", "headset", "headphones", "speaker", "keyboard", "mouse", "new"))
_WORN = {"headphones", "headphone", "headset", "earbuds", "buds", "earphones", "cans"}


def _headphones(device, words) -> list[str]:
    """Paired sound devices that are off, when the words only say headphones. One that is on is the one meant."""
    if not tokens(words) & _WORN:
        return []
    rows = [d for d in _call("bluetooth_devices").get("devices") or [] if d.get("audio")]
    return [] if any(d.get("connected") for d in rows) else [str(d["name"]) for d in rows]


def bluetooth(args, words):
    action, device = args.get("action"), str(args.get("device") or "")
    if action == "pair":
        near = [str(d.get("name") if isinstance(d, dict) else d) for d in _call("bluetooth_scan").get("devices") or []]
        fit = named(near, words, _KINDS)
        if len(fit) == 1:
            return ("", {"device": fit[0]})
        fit = fit or near
        return Gap(which("Which one", fit), "device", {n: n for n in fit}) if len(fit) > 1 else \
            ("", {"device": fit[0]}) if fit else ("", {"action": "scan", "device": ""})
    if action not in ("connect", "disconnect"):
        return None
    rows = _call("bluetooth_devices").get("devices") or []
    able = [d for d in rows if bool(d.get("connected")) == (action == "disconnect")]
    fit = named([str(d["name"]) for d in able], words, _KINDS)
    if len(fit) == 1:
        return None if named([device], fit[0]) else ("", {"device": fit[0]})
    if not fit:
        worn = [str(d["name"]) for d in able if d.get("audio")] if tokens(words) & _WORN else []
        if len(worn) == 1:
            return ("", {"device": worn[0]})
        fit = worn or [str(d["name"]) for d in able]
        if not worn:
            return Gap(which("Which device", fit), "device", {n: n for n in fit}, unless="says or describes which device") if len(fit) > 1 else None
    return Gap(which("Which one", fit), "device", {n: n for n in fit})


def pause(args, words):
    """Music plays and something downloads: "pause it" can be either."""
    if args.get("action") == "list" and not args.get("game") and re.match(r"\W*(?:show(?: me)?|open|pull up|bring up|go to)\b", words, re.I):
        return "steam_page", {"page": "downloads"}  # to see them, not to be told
    if args.get("action") != "pause" or args.get("game") or args.get("player"):
        return None
    plays = _call("media_control", action="playing")
    if not plays.get("ok") or "paus" in str(plays.get("message")).lower():
        return None
    if not _call("steam_get_downloads").get("active"):
        return None
    return Gap("The music, or the download?", "", {"the music": ("media", {"action": "pause"}), "the download": ("steam_download", {"action": "pause"})},
               unless="says whether music, a video or a download should pause")


# ---- Steam

def folder(args, words):
    if args.get("action") != "move" or not args.get("game"):
        return None
    rows = _call("steam_list_install_folders").get("folders") or []
    paths = {str(f.get("path")): str(f.get("index")) for f in rows}
    if str(args.get("folder") or "").strip() and (named(paths, words) or _digits(words)):
        return None
    return Gap(which(f"Which drive should {args.get('game') or 'it'} go to", paths), "folder", paths,
               unless="says which drive or folder it should go to" if args.get("folder") else "")


def collection(args, words):
    if args.get("action") not in ("add", "remove", "delete"):
        return None
    rows = _call("steam_list_collections").get("collections") or []
    names = [str(c.get("name") if isinstance(c, dict) else c) for c in rows]
    fit = named(names, words)
    if len(fit) == 1:
        return None if args.get("name") == fit[0] else ("", {"name": fit[0]})
    if not names:
        return None
    fit = fit or names
    return Gap(which("Which collection", fit), "name", {n: n for n in fit},
               unless="names or describes the collection" if args.get("name") else "")


def updates(args, words):
    if not str(args.get("action") or "").startswith("update_"):
        return game(args, words)
    return Gap(f"When should {args.get('game') or 'it'} update: always, only when you start it, or before other games?", "action",
               {"always": "update_always", "only when you start it": "update_on_launch", "before other games": "update_first"},
               unless="says when the game should be updated (always, automatically, only when it is started, or first)")


# What is left of "change the language of Steam" without the setting's name: nothing that says to what.
_NO_VALUE = {"change", "set", "switch", "adjust", "setting", "settings", "steam", "option", "please", "can", "could", "you", "i", "want", "need", "would",
             "like", "different", "another", "other", "new", "else", "something", "go", "me"}


def steam_value(args, words):
    from voicepilot.skills import steam_settings

    if _digits(words):
        return None
    found = [e for _score, e in steam_settings.lookup(words, 1)]
    bare = bool(found) and found[0]["kind"] not in ("tab", "submenu", "button", "toggle") and tokens(found[0]["name"]) & tokens(words) \
        and not tokens(words) - tokens(found[0]["name"]) - _NO_VALUE
    return Gap(f"What should {found[0]['name']} be set to?" if bare else "What should I set it to?", "change", how="added", unless="" if bare else
               "says what should be different or what the setting should be (on, off, a choice, more, less, gone), not only which setting")


# ---- the picture, a game's settings, reminders

def game_value(args, words):
    if str(args.get("value") or "").strip() and tokens(args["value"]) & tokens(words):
        return None
    return Gap("What exactly should I change, and to what?", "", how="planned",
               unless="names a setting or thing in the game (graphics, difficulty, subtitles, frame rate, ...) and also says how it should be "
                      "(on, off, higher, lower, a value)")


def resolution(args, words):
    if not args.get("resolution") or _digits(words):
        return None
    return Gap("Which resolution would you like?", "resolution", unless="says which resolution (4K, Full HD, the highest, the normal one)")


def picture(args, words):
    if _digits(words):
        return None
    label = str(args.get("setting") or "").replace("_", " ")
    if tokens(label) & tokens(words):  # it is named; a number nobody said is a guess
        return Gap(f"What should the {label.replace('fps', 'FPS')} be?", "value", unless="says how high, how strong, or on, off, or none") \
            if _digits(str(args.get("value"))) else None
    return Gap("What exactly should be different about the picture?", "", how="planned",
               unless="mentions something particular that bothers them or should change (brightness, colours, sharpness, edges, delay, stutter, "
                      "tearing, noise, frames, a named option), and not only that it should be better, faster, less or different")


def reminder(args, words):
    from voicepilot.core import watchers

    if args.get("action") != "set" or watchers.said_when(words):
        return None
    return Gap("When should I remind you?", "when", unless="says when or after how long they want to be reminded")
