"""Context Manager: what each model call gets, and nothing more.

  environment()  session, active game, focused window, audio summary (cheap, structured)
  domains()      which tool domains a request needs; decided before any tool is offered, so a
                 Steam-settings request never sees game-config tools and the reverse
"""

from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("voicepilot")

_KEYWORDS = {
    "audio": r"\b(sound|audio|volume|mute[ds]?|unmute|hear|silent|quiet|loud|speakers?|headsets?|headphones?|"
             r"bluetooth|earbuds|buds|tv speakers|hdmi|"
             r"output device|pipewire|crackl\w*)\b",
    "steam": r"\b(steam|library|downloads?|launch options?|proton|verify|integrity|game files|uninstall|install|compatibility|big picture|store|friends?|"
             r"achievements?|screenshots?|steam input|controller (layout|config\w*)|cloud|startup movie|boot "
             r"(screen|video|movie)|go (offline|online)|music|song|track|install|uninstall|update steam|"
             r"quick access|notifications?|reduce motion|screensaver|messages?|chat|invite|"
             r"proton|sleep|suspend|shut ?down|reboot|restart (the )?(pc|computer))\b",
    "gamescope": r"\b(fps (limit|cap)|frame ?(limit|cap|rate limit)|fsr|nis|scaling|upscal\w*|hdr|vrr|"
                 r"tearing|sharpness|night mode|game mode display|refresh rate|integer scaling|composit\w*)\b",
    "desktop": r"\b(windows?|minimi[sz]e|maximi[sz]e|desktop|kde|focus|browser|website|site|web|google|"
               r"search for|firefox|chrome|linkedin|youtube|reddit|twitch|discord|telegram|spotify|dolphin|"
               r"apps?|type|write|click|mouse|press|screenshot|hdr|folder|file manager|terminal|open \w+\.\w+|"
               r"e-?mails?|gmail|inbox|mail|calendar|meeting|appointment|schedule|agenda|event)\b",
    "system": r"\b(resolution|refresh rate|display|monitor|screen scale|scaling|1080p|1440p|4k|"
              r"crash\w*|logs?|process\w*|cpu|gpu|driver|kernel|error|why|broken|not working|doesn'?t work|"
              r"fix|diagnos\w*|investigate|find out|troubleshoot\w*)\b",
    "memory": r"\b(remember|from now on|always|never|don'?t|do not|prefer|forget|instead)\b",
    "notes": r"\b(notes?|jot|write (it |this )?down|checklist|notepad)\b",
}


def environment() -> dict:
    from voicepilot.control import session
    from voicepilot.skills import games

    env = {"session": session.session()}
    try:
        from voicepilot.discovery import onboarding

        user = onboarding.profile()
        if user:
            env["user"] = user
    except Exception:  # noqa: BLE001 - not set up yet
        pass
    try:
        running = games.running()
        env["running_games"] = [g["name"] for g in running]
    except Exception:  # noqa: BLE001
        running, env["running_games"] = [], []
    if running:  # the game is what the user is doing: it comes first, with its controls
        game = running[0]
        env["active_game"] = {"name": game["name"], "appid": str(game["appid"]),
                              "note": "Settings, menus, chat and controls mean this game's own unless Steam is named."}
        try:
            from voicepilot.integrations import controller_layout

            controls = controller_layout.summary_text(str(game["appid"]), max_lines=8)
            if controls:
                env["active_game"]["controls"] = controls
        except Exception:  # noqa: BLE001 - no Steam Input layout for this game
            pass
    try:
        from voicepilot.integrations import audio

        snap = audio.snapshot()
        default = next((s for s in snap["sinks"] if s["default"]), {})
        env["audio"] = {"default_output": default.get("description"), "default_muted": default.get("muted"),
                        "default_volume": default.get("volume"),
                        "apps_playing": sorted({s["app"] for s in snap["streams"] if s.get("app")})}
    except Exception:  # noqa: BLE001
        env["audio"] = {"error": "audio server not answering"}
    if env["session"] != "gamescope":
        try:
            from voicepilot.skills import desktop

            focused = next((w for w in desktop.list_windows() if w.get("active")), None)
            env["focused_window"] = focused.get("caption") if focused else None
        except Exception:  # noqa: BLE001
            pass
    return env


def named_games(text: str) -> list[dict]:
    """Installed games the request names (whole words; short names need an exact word)."""
    from voicepilot.integrations import steam

    low = f" {re.sub(r'[^a-z0-9]+', ' ', text.lower())} "
    found = []
    for game in steam.installed():
        name = re.sub(r"[^a-z0-9]+", " ", game["name"].lower()).strip()
        if name and f" {name} " in low:
            found.append(game)
    return found


def domains(text: str, env: dict) -> list[str]:
    """Tool domains for this request. Deterministic first; the model only breaks a tie."""
    picked = [d for d, pattern in _KEYWORDS.items() if re.search(pattern, text, re.I)]
    # "the Downloads folder" is a place on disk, not Steam's download queue
    if "steam" in picked and re.search(r"\bdownloads? (folder|directory|dir)\b", text, re.I) \
            and not re.search(r"\bsteam\b", text, re.I):
        picked.remove("steam")
        picked.append("desktop")
    games = named_games(text)
    if games:
        picked.append("game")
    if re.search(r"\b(in[- ]game|game'?s? (settings|options|config)|graphics)\b", text, re.I):
        picked.append("game")
    playing = bool(env.get("active_game")) and not re.search(r"\bsteam\b", text, re.I)
    if playing and re.search(r"\b(settings?|options?|menu|pause|controls?|map|chat|graphics|resolution|"
                             r"audio|volume|sound|keybind\w*|button)\b", text, re.I):
        picked.append("game")  # while a game runs, its own menus and settings come first
    # "settings" alone: Steam's unless a game is named, a game is running, or it says in-game
    if re.search(r"\bsettings?\b", text, re.I) and "game" not in picked and "gamescope" not in picked:
        picked.append("steam")
    if "game" in picked or games:
        picked.append("game")              # game_status is how anything learns a game is running
    if "audio" in picked and (games or "system" in picked):
        picked += ["system", "game"]
    if not picked:
        picked = _model_domains(text, env)
    picked += ["memory", "assistant", "input"]  # help mid-task; typing and looking are always useful
    return list(dict.fromkeys(picked))


def _model_domains(text: str, env: dict) -> list[str]:
    from voicepilot.agent import model
    from voicepilot.agent.tools import DOMAINS

    schema = {"type": "object", "properties": {"domains": {"type": "array", "items": {
        "type": "string", "enum": [d for d in DOMAINS if d != "memory"]}}}, "required": ["domains"]}
    listing = "\n".join(f"- {d}: {why}" for d, why in DOMAINS.items() if d != "memory")
    try:
        data = model.json_call([
            {"role": "system", "content": "Pick the areas a gaming-PC assistant needs for this request. "
                                          "JSON only.\n" + listing},
            {"role": "user", "content": f"Environment: {json.dumps(env)}\nRequest: {text}"}], schema, 120)
    except Exception:  # noqa: BLE001
        log.exception("domain pick failed")
        data = {}
    return [d for d in data.get("domains") or [] if d in DOMAINS] or ["system", "steam"]


# ---------------------------------------------------------------- tool narrowing
# A large domain (Steam has ~57 tools) would fill an 8B model's context, so only the tools that
# match the request are offered, plus a few anchors that most Steam tasks need.

_SYNONYMS = {
    "song": "music", "track": "music", "playlist": "music", "tune": "music",
    "email": "gmail", "emails": "gmail", "mail": "gmail", "inbox": "gmail", "unread": "gmail",
    "meeting": "calendar", "meetings": "calendar", "appointment": "calendar", "agenda": "calendar",
    "schedule": "calendar", "event": "calendar", "events": "calendar",
    "proton": "compat", "wine": "compat", "compatibility": "compat",
    "boot": "startup", "intro": "startup", "movie": "startup",
    "update": "download", "updates": "download", "queue": "download",
    "text": "message", "dm": "message", "chat": "message", "tell": "message", "write": "message",
    "buddy": "friend", "friends": "friend", "invite": "invite",
    "save": "cloud", "saves": "cloud", "sync": "cloud", "synced": "cloud",
    "gamepad": "controller", "layout": "controller", "buttons": "controller", "bindings": "controller",
    "sleep": "suspend", "reboot": "restart", "power": "shutdown",
    "start": "launch", "play": "launch", "run": "launch", "quit": "close", "stop": "close", "kill": "close",
    "options": "launch_options", "arguments": "launch_options", "args": "launch_options",
    "screenshot": "screenshot", "screenshots": "screenshot", "pictures": "screenshot",
    "files": "verify", "integrity": "verify", "repair": "verify",
    "disk": "install", "drive": "install", "library": "list",
}
_ANCHORS = {"steam": ("steam_get_game", "steam_get_current_page", "steam_open_page", "steam_set_setting",
                      "steam_list_settings"),
            # Seeing and operating the screen is always on offer in these big domains.
            "desktop": ("kwin_find_ui_elements", "kwin_invoke_ui_action", "kwin_mouse_click", "kwin_keyboard_type",
                        "kwin_keyboard_key", "kwin_screenshot", "kwin_active_window", "kwin_launch_app"),
            "gamescope": ("gamescope_get_focus", "gamescope_capture_screenshot", "gamescope_press",
                          "gamescope_click", "gamescope_key", "gamescope_get_display_state")}
BIG_DOMAIN = 15
KEEP = 12


_STOP = {"steam", "game", "games", "the", "and", "for", "with", "that", "this", "your", "you", "from", "into",
         "one", "all", "can", "are", "its", "has", "was", "not", "but", "what", "how"}


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", (text or "").lower()):
        if w in _STOP:
            continue
        for v in (w, w[:-1] if w.endswith("s") and len(w) > 3 else w, _SYNONYMS.get(w, "")):
            if v and len(v) > 2:
                out.add(v)
                out.update(v.split("_"))
    return out


def _score(want: set, t) -> int:
    name = set(t.name.lower().split("_")[1:])
    joined = {t.name.lower().split("_", 1)[-1]}  # "launch_options" style synonyms match the joined name too
    return 3 * len(want & (name | joined)) + len(want & _words(t.description))


def best_match(request: str, tools: list, n: int = 3) -> list:
    """The tools whose name matches the request's own words: the likely final action."""
    want = _words(request)
    # a tool named after the game the request mentions (deadlock_*) is that game's own setting
    scored = [(_score(want, t) + (3 if t.name.split("_")[0] in want else 0), t) for t in tools
              if t.domain != "memory"]
    scored = [(sc, t) for sc, t in scored
              if sc >= 6 or (sc >= 3 and want & set(t.name.lower().split("_")[1:]) - {"get", "list", "set"})]
    return [t for _, t in sorted(scored, key=lambda x: -x[0])[:n]]


def narrow_tools(request: str, tools: list) -> list:
    """Keep every tool of small domains; for big ones keep the anchors plus the best-matching tools."""
    want = _words(request)
    by_domain: dict[str, list] = {}
    for t in tools:
        by_domain.setdefault(t.domain, []).append(t)
    kept = []
    for domain, group in by_domain.items():
        if len(group) <= BIG_DOMAIN:
            kept.extend(group)
            continue

        def score(t):
            return _score(want, t)
        ranked = sorted(group, key=score, reverse=True)
        chosen = [t for t in ranked[:KEEP] if score(t) > 0]
        names = {t.name for t in chosen}
        chosen += [t for t in group if t.name in _ANCHORS.get(domain, ()) and t.name not in names]
        kept.extend(chosen)
    return gate_lifecycle(request, prefer_kwin(kept))


def prefer_kwin(tools: list) -> list:
    """With kwin-mcp on the KDE desktop, apps are operated through their real buttons and menus;
    the older screenshot-guessing skill would only compete with it (and grab whatever window is
    in front), so it is left out. It stays where kwin-mcp is missing and in Game Mode."""
    if not any(t.name.startswith("kwin_") for t in tools):
        return tools
    return [t for t in tools if t.name != "do_screen_task"]


# Tools that start or stop things, offered only when the request asks for that.
_LIFECYCLE = {"do_open_game", "do_close_game", "do_pause_game", "do_resume_game", "steam_launch", "steam_close",
              "steam_cancel_launch", "steam_restart_steam", "steam_suspend", "steam_restart_pc", "steam_shutdown_pc",
              "steam_apply_updates", "steam_set_offline", "audio_restart_services",
              "game_launch", "game_close", "power"}
_LIFECYCLE_ASKED = re.compile(r"\b(open|launch(?! options?)|start|play|run|boot( up)?|fire up|load( up)?|close|quit|"
                              r"exit|kill|stop|end|shut|pause|resume|unpause|continue|restart|reboot|sleep|suspend|"
                              r"offline|online|update steam|apply updates?)\b", re.I)
_REPAIR_ASKED = re.compile(r"\b(fix|repair|troubleshoot|restart)\b", re.I)
_REPAIR_TOOLS = {"audio_restart_services"}
_TEACH = re.compile(r"^\W*(please )?(remember( that)?|from now on|always|never|don'?t ever|forget( that| about)?|"
                    r"i prefer|next time|in (the )?future)\b", re.I)


def is_teaching(text: str) -> bool:
    return bool(_TEACH.search(text or ""))


def gate_lifecycle(request: str, tools: list) -> list:
    if is_teaching(request):
        return [t for t in tools if t.name not in _LIFECYCLE]
    # Saving a preference or procedure needs explicit teaching words; complaints and corrections
    # ("you didn't press enter, do that") are requests to act, never things to remember.
    tools = [t for t in tools if not ((t.domain == "memory" or t.name.startswith("memory_save"))
                                      and t.permission != "read")]
    allowed = set()
    if _LIFECYCLE_ASKED.search(request or ""):
        allowed |= _LIFECYCLE - _REPAIR_TOOLS
    if _REPAIR_ASKED.search(request or ""):
        allowed |= _REPAIR_TOOLS
    tools = [t for t in tools if t.name not in _LIFECYCLE or t.name in allowed]
    # Installing and going to the web are offered only when the request asks for them, so a failed
    # launch or a misheard name never turns into an install dialog or a web search.
    if not _INSTALL_ASKED.search(request or ""):
        tools = [t for t in tools if t.name not in ("steam_install", "steam_move_install")]
    if _LIFECYCLE_ASKED.search(request or "") and not _WEB_ASKED.search(request or ""):
        tools = [t for t in tools if t.name not in ("web_search", "browser_go", "web_open")]
    return tools


_INSTALL_ASKED = re.compile(r"\b(install|download|reinstall|move)\b", re.I)
_WEB_ASKED = re.compile(r"\b(web|internet|online|google|search|look (it )?up|browser|website|site|url|link)\b|"
                        r"\.[a-z]{2,4}\b", re.I)
