"""Answers "what can you do?" from what is actually available here, never from the model's general knowledge.

Each feature names the tools it needs; it is listed only when at least one of them is registered,
not blocked, and not marked unsupported by discovery. Answers are built without the LLM (< 100 ms).
"""

from __future__ import annotations

import re

from voicepilot.agent import tools as registry

# (section, topic words, [(what, example phrase, tools that provide it)])
FEATURES = [
    ("Voice", ("voice", "talk", "listen", "wake", "speak"), [
        ("Press the talk button or say “Hey Rory”, then speak; a new command replaces the one running",
         "Hey Rory, open {game}", ()),
        ("Chain steps with “and”, “then”, “after that”", "Open Steam settings and then go to Customization", ()),
        ("Asks before anything risky and waits for your yes or no", "Uninstall {game2}", ()),
        ("Stop whatever is running", "Stop", ()),
        ("Undo the last change to volume, sound output, display or text", "Undo that", ("undo",)),
        ("Save several settings under one name and run them together", "Save this as movie night", ("scene",)),
    ]),
    ("Games", ("game", "games", "launch", "play"), [
        ("Your library: what you played last, what you never played, the biggest games", "What did I play last?",
         ("steam_list_games",)),
        ("Facts about a game: hours, achievements, size, Proton version", "Which Proton version does {game} use?",
         ("steam_get_game",)),
        ("Start, close, pause and resume games", "Open {game2}", ("do_open_game", "steam_launch")),
        ("Settings a game always gets while it runs: FPS limit, HDR, sound output", "Always run {game} with HDR on", ()),
        ("Suggest what to play from your installed games, also by how long they take", "What should I play tonight?",
         ("steam_list_games",)),
        ("Tell you what it can do with a game", "What can you do with {game}?", ()),
        ("Change in-game settings through the game's menus", "Set the resolution in Hades to 1440p",
         ("do_change_setting",)),
    ]),
    ("Steam", ("steam", "library", "store", "downloads", "proton", "friends", "settings", "big picture"), [
        ("Open any Steam page or settings tab", "Open Steam downloads", ("steam_open_page",)),
        ("Change Steam settings", "Turn on Reduce Motion in Steam", ("steam_set_setting",)),
        ("Open any game in the store and tell its price (it never buys)", "How much is Hades?", ("steam_open_store_page",)),
        ("Free space, and moving games between drives (asks first)", "How much space is left for games?",
         ("steam_list_install_folders",)),
        ("Launch options and Proton version per game", "Use Proton Experimental for {game2}",
         ("steam_set_launch_options", "steam_set_compat_tool")),
        ("Pause, resume and reorder downloads", "Pause my downloads", ("steam_pause_all_downloads",)),
        ("Install, uninstall, move and verify games (asks first)", "Verify {game}'s game files",
         ("steam_verify_files", "steam_uninstall")),
        ("Friends: who's online, invite, message (asks first)", "Who's online?", ("steam_list_friends",)),
        ("Go offline, check for updates, restart Steam", "Check for Steam updates",
         ("steam_check_for_updates", "steam_set_offline")),
        ("Cloud saves and sync conflicts", "Is {game} synced to the cloud?", ("steam_get_cloud_state",)),
        ("Sleep, restart or shut down the PC, now, later or when downloads finish (asks first, warns a minute before)",
         "Shut down when the downloads are finished", ("power",)),
    ]),
    ("Game Mode display", ("gamescope", "game mode", "fps", "hdr", "vrr", "scaling", "display", "refresh"), [
        ("FPS limit, HDR, VRR, tearing and upscaling while in Game Mode", "Limit the FPS to 60",
         ("gamescope_set_fps_limit", "gamescope_set_hdr")),
        ("Refresh rate, a game's resolution, brightness and TV underscan", "Run the screen at 120 hertz",
         ("gamescope_set_refresh_rate", "gamescope_set_game_resolution")),
        ("Night mode, colour vibrance and fake HDR for SDR games", "Turn on night mode",
         ("gamescope_set_night_mode", "gamescope_set_hdr_itm")),
        ("Steam's performance overlay, level 0 to 4", "Show the performance overlay", ("steam_set_performance_overlay",)),
        ("Switch between running apps", "Switch to Steam", ("gamescope_focus_app",)),
        ("Click and press through menus in Game Mode when there's no direct way", "Open the quick access menu",
         ("ui_click", "ui_key")),
        ("Report what is running and the display state", "What's my refresh rate?", ("gamescope_get_display_state",)),
    ]),
    ("Sound", ("sound", "audio", "volume", "mute", "headset", "speakers", "output"), [
        ("Tell you which sound output is in use and what is playing", "Which speakers are in use?", ("audio_get_devices",)),
        ("Move a game or app to another output", "Play {game} on my headset", ("audio_route_app",)),
        ("Pair a new Bluetooth device (asks first) and tell battery levels", "How much battery does my controller have?",
         ("bluetooth_battery",)),
        ("Volume and mute per app or for the whole PC", "Turn the volume down to 30 percent",
         ("audio_set_app_volume", "do_set_volume")),
    ]),
    ("Desktop", ("desktop", "app", "apps", "browser", "window", "type", "discord", "website"), [
        ("Open apps and websites", "Open the browser and go to LinkedIn", ("do_open_app", "do_open_website")),
        ("Type text where the cursor is", "Type hello everyone", ("type_text",)),
        ("Minimize, close and switch windows", "Minimize all windows", ("do_window",)),
        ("Discord voice: join, leave, mute, deafen", "Join the {game} room", ("do_discord_join",)),
        ("Press buttons and menus in desktop apps by name", "In Dolphin, open the Downloads folder",
         ("ui_click",)),
        ("Find out why a game or the PC is slow: heat, memory, load, busy programs", "Why is it stuttering?",
         ("performance_check",)),
        ("Look at the screen and click through menus when there's no direct way",
         "Turn on subtitles in the game menu", ("screen_task",)),
    ]),
    ("Notes", ("note", "notes", "jot", "write down", "checklist"), [
        ("Take a note by voice; it's kept word for word", "Take a note: buy Bebop first, then Haze",
         ("notes_create",)),
        ("Show a note on screen over the game until you hide it", "Show my {game} note", ("notes_show",)),
        ("Add to a note, list or delete notes; they're also in the panel", "Add go mid to my {game} note",
         ("notes_append", "notes_list")),
    ]),
    ("Memory", ("memory", "remember", "learn", "prefer", "preference"), [
        ("Remember your preferences and rules", "Remember that I prefer 120 FPS in {game}",
         ("memory_save_preference",)),
    ]),
]

_HELP = re.compile(
    r"^\W*(?:hey\W+rory\W+)?(?:so\W+)?(what(?:'s| is| are)? (?:can|could) (?:you|i|rory) (?:do|ask)\b|"
    r"what (?:do|can) you (?:support|know how to do|help with)\b|what are your (?:features|skills|commands)\b|"
    r"how (?:do|can) i use you\b|what commands\b|help\W*$|help me with rory\b|list (?:your )?(?:features|commands)\b)",
    re.I)
_TOPIC = re.compile(r"\b(?:with|in|for|about|on)\s+(.+?)\W*$", re.I)


def is_help(text: str) -> bool:
    return bool(_HELP.search(text or ""))


def _available(names) -> bool:
    if not names:
        return True
    from voicepilot.discovery import scan

    for name in names:
        t = registry.TOOLS.get(name)
        if t is None or t.permission == "blocked":
            continue
        if t.available is not None:
            try:
                if not t.available():
                    continue
            except Exception:  # noqa: BLE001
                continue
        if scan.unsupported(t.domain, t.name):
            continue
        return True
    return False


def _games() -> tuple[str, str]:
    """Two of the user's own installed games for example phrases (never this developer's PC)."""
    try:
        from voicepilot.skills import games
        names = [re.split(r"\s*[:\u2013\u2014-]\s+", g["name"])[0].strip() for g in games.installed()]
        names = [n for n in names if n and not re.search(r"proton|runtime|redistributable|steamworks", n, re.I)]
    except Exception:
        names = []
    names = names or ["your game"]
    return names[0], names[1] if len(names) > 1 else names[0]


def _fill(text: str) -> str:
    if "{game" not in text:
        return text
    g1, g2 = _games()
    return text.replace("{game2}", g2).replace("{game}", g1)


def _sections(topic: str = "") -> list[dict]:
    registry.load()
    words = (topic or "").lower()
    out = []
    for title, keys, items in FEATURES:
        hit = max((len(k) for k in keys if re.search(rf"\b{re.escape(k)}\b", words)), default=0)
        if words and not hit:
            continue
        listed = [{"what": _fill(what), "say": _fill(say)} for what, say, names in items if _available(names)]
        if listed:
            out.append({"title": title, "items": listed, "hit": hit})
    best = max((sec["hit"] for sec in out), default=0)
    return [{"title": sec["title"], "items": sec["items"]} for sec in out if not words or sec["hit"] == best]


_GAME_CAPS = {  # capability path part -> what to say; generic ones are listed for every game anyway
    "audio_settings": ("change its own sound settings", "Set {g}'s music volume to 30 percent"),
    "logs": ("read its logs to find errors", "Why did {g} crash?"),
    "config_files": ("find and read its config files", "Where are {g}'s config files?"),
    "in_game_settings": ("change in-game settings through its menus", "Turn on subtitles in {g}"),
    "graphics_settings": ("change its graphics settings", "Set {g}'s graphics to high"),
}


def _game_topic(topic: str) -> dict | None:
    if not topic:
        return None
    from voicepilot.integrations import steam

    found = steam.find_game(topic)
    if not found or not set(re.findall(r"[a-z0-9]+", found["name"].lower())) & \
            set(re.findall(r"[a-z0-9]+", topic.lower())):
        return None
    g = found["name"]
    t = registry.TOOLS.get("game_capabilities")
    data = t.run(game=g) if t else {}
    adapter = data.get("adapter") if isinstance(data.get("adapter"), dict) else {}
    items = [{"what": "start, close, pause and resume it", "say": f"Open {g}"},
             {"what": "set its launch options and Proton version", "say": f"Set {g}'s launch options to -novid"},
             {"what": "fix its sound routing, mute and volume", "say": f"Play {g} on my headset"}]
    seen = set()
    for path, status in adapter.items():
        part = path.split("/")[2] if path.count("/") >= 2 else ""
        if part in _GAME_CAPS and part not in seen and status in ("supported", "available", "limited"):
            seen.add(part)
            what, say = _GAME_CAPS[part]
            items.append({"what": what + (" (partly)" if status == "limited" else ""), "say": say.format(g=g)})
    if not seen:
        items.append({"what": "change in-game settings through its menus", "say": f"Turn on subtitles in {g}"})
    return {"game": g, "sections": [{"title": g, "items": items}]}


def _lower_first(text: str) -> str:
    return text if text[:2].isupper() else text[:1].lower() + text[1:]


def summary(topic: str | None = None) -> dict:
    """{"spoken": short answer, "sections": [{"title", "items": [{"what", "say"}]}], "topic"}."""
    topic = (topic or "").strip().rstrip("?.! ")
    sections = _sections(topic) if topic else []
    game = _game_topic(topic) if topic and not sections else None
    if game:
        lines = [i["what"] for i in game["sections"][0]["items"]]
        return {"topic": game["game"], "sections": game["sections"],
                "spoken": f"With {game['game']} I can " + ", ".join(lines[:-1]) + f", and {lines[-1]}."}
    sections = sections or _sections(topic)
    if topic and not sections:
        sections = _sections()
    titles = [s["title"].lower() for s in sections]
    if topic and len(sections) == 1:
        items = sections[0]["items"]
        spoken = (f"{sections[0]['title']}: " + "; ".join(_lower_first(i["what"]) for i in items[:3])
                  + f". For example, say “{items[0]['say']}”.")
    else:
        spoken = ("I can help with " + ", ".join(titles[:-1]) + f" and {titles[-1]}. "
                  "For example: “Open Steam downloads”, " + _fill("“{game} has no sound, fix it”, ")
                  + "or “Take a note”. The full list is in the panel under What can Rory do.")
    return {"topic": topic, "sections": sections, "spoken": spoken}


def answer(text: str) -> str:
    m = _TOPIC.search(re.sub(_HELP, "", text or "", count=1))
    return summary(m.group(1) if m else "")["spoken"]


@registry.tool("assistant_help", "assistant", "Answers “what can you do?” / “what can you do with X?”: "
               "what Rory supports on this machine, with example phrases. topic = a game or area, or empty.",
               {"topic": {"type": "string"}}, [])
def assistant_help(topic: str = "") -> dict:
    data = summary(topic)
    return {"ok": True, "answer": data["spoken"],
            "features": [f"{s['title']}: " + "; ".join(i["what"] for i in s["items"]) for s in data["sections"]]}
