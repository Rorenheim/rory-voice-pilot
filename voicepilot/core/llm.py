"""Ollama calls. keep_alive=0 on every call, so the model unloads right after it answers."""

import json
import logging
import re
import urllib.request

from voicepilot.core import config
from voicepilot.skills import games
from voicepilot.control import session

log = logging.getLogger("voicepilot")

ACTIONS = [
    "type_text", "open_game", "close_game", "change_setting", "change_controls",
    "set_volume", "window", "open_steam", "open_app", "steam_settings",
    "discord_join", "discord_leave", "discord_mute", "discord_deafen",
    "send_message", "confirm_send",
    "screen_task", "answer_me", "game_info", "open_game_page",
    "steam_input", "hdr", "power_limit", "screenshot", "game_status",
    "pause_game", "resume_game", "plugin_status",
    "gamepad", "mouse",
    "unknown",
]

INTENT_FIELDS = ("game", "text", "goal", "app", "target", "contact")

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ACTIONS},
        "game": {"type": "string"},
        "text": {"type": "string"},
        "goal": {"type": "string"},
        "app": {"type": "string"},
        "target": {"type": "string"},
        "contact": {"type": "string"},
    },
    "required": ["action", "game", "text", "goal", "app", "target", "contact"],
}

INTENT_PROMPT = """You turn one spoken command into JSON for a gaming PC voice assistant.
Be decisive. Always choose the closest matching action and fill the fields needed to carry it out.
Keep every field short. goal and text must be a brief instruction, not an explanation.
Do not choose unknown unless the words are empty or not a command at all.
If the user wants something done in a game, Discord, or an unlabeled screen, use screen_task or the matching device action and act.
Opening Steam settings or a Steam settings tab is open_steam or steam_settings, never screen_task.
Speech recognition is imperfect; guess the intended game, app, contact, room, or setting and proceed.
Leave "game" empty unless the user named a game or a game is running.
Actions:
- type_text: the user wants text typed. "text" = exactly the words to type, without the command words ("type", "write", "say in chat").
- open_game: start a game. "game" = the game name as said.
- close_game: quit a game. "game" = the name, or "" for the game running now.
- change_setting: change an in-game setting (resolution, graphics, fps, in-game audio...). "goal" = a short, precise instruction, e.g. "set resolution to 1920x1080". Use this for volume only when the user names a game or says in-game.
- change_controls: change key or button bindings. "goal" = a short instruction, e.g. "bind jump to space".
- set_volume: change the PC/system volume. "goal" = "increase", "decrease", "mute", "unmute", or "set". "text" = the amount if said, e.g. "5%" or "40". Bare "increase volume" is system volume. If the user asked to open Settings or change Steam settings, do not use set_volume.
- window: minimize, maximize, restore, focus, or close a desktop window. "goal" = the verb. "app" = the app name, or "" / "all" for every window.
- open_steam: open a Steam page. "target" = settings, friends, library, downloads, store, big picture, screenshots, news, or a settings tab such as controller, audio, display, or downloads. "Open settings" is open_steam with target settings. "Show my controllers" is the Controller settings tab, not a game page. If the user also asks to change or show something on that page, put that request in "goal".
- steam_settings: open Steam settings or one settings tab. "target" = settings, controller, audio, display, downloads, account, friends, interface, or another settings tab. "goal" = the short request, e.g. "show connected controllers".
- open_app: start a desktop app that is not a game. "app" = Discord, Telegram, Firefox, Steam, Spotify, etc.
- discord_join: start Discord and join a voice room. "target" = the room as said, e.g. "Deadlock", "lock room", "lobby".
- discord_leave: leave the current Discord voice room.
- discord_mute: mute or unmute the Discord microphone. "goal" = mute or unmute.
- discord_deafen: deafen or undeafen Discord. "goal" = deafen or undeafen.
- send_message: open a messenger, find a contact, and draft a message. Do not treat this as already sent. "app" = Telegram or Discord. "contact" = the person. "text" = the message body.
- confirm_send: the user is confirming a drafted message, e.g. "send it", "yes send", "confirm".
- screen_task: look at the current screen and use mouse, keyboard, or gamepad. Use this for in-game menus, Discord, and unlabeled screens: "go back", "apply", "click join", "turn motion blur off". Do not use this for "open settings", Steam settings tabs, volume, screenshots, or pressing a named controller button. "goal" = the instruction.
- gamepad: press a controller button or move a stick right now, without looking at the screen. "goal" = press a, press start, dpad up, left stick up, hold b.
- mouse: move or click the mouse. "goal" = click, right click, or move. "text" = optional target name. Use screen_task if the target must be found on screen.
- answer_me: a general question that is not a device command. "text" = the user's question copied briefly, never the answer itself. Triggered by "answer me", "what is", "who is", "how do I" when it is not about controlling this PC.
- game_info: ProtonDB, HowLongToBeat, "will this run", patch notes. "game" = the game or "" for the running game. "goal" = protondb, hltb, will it run, or patch notes.
- open_game_page: open ProtonDB, SteamGridDB, or the current game's Steam page/properties/controller layout. "target" = protondb, steamgriddb, steam, properties, or controller. "game" = the game or "". Do not use this for Steam Settings or "show my controllers".
- steam_input: open Steam Input / controller layout. "game" = the game or "" for the running game. "goal" = apply if the user wants the layout applied.
- hdr: turn HDR on or off, or report HDR. "goal" = on, off, or status.
- power_limit: GPU power limit in watts, or report it. "text" = watts if said. "goal" = set or status.
- screenshot: take a screenshot.
- game_status: what is running, FPS overlay, Gamescope status.
- pause_game: pause the current game.
- resume_game: resume the current game.
- plugin_status: LSFG/Framegen installed, or a Deck plugin the user asked about. "target" = lsfg, framegen, css loader, storage cleaner, etc.
- unknown: only if there is no usable command.
For change_setting, change_controls, and screen_task, "game" is the game named, or "" for the running game or current Steam/desktop UI.
Do not use answer_me for volume, windows, Steam, Discord, screenshots, HDR, or other device commands.
Leave unused fields as "".
"lock room" or "lock lobby" means the Deadlock Discord room.
Running game: {running}"""


def _post(path: str, body: dict, timeout: float) -> dict:
    cfg = config.load()
    request = urllib.request.Request(
        cfg["ollama_url"].rstrip("/") + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _json_from_text(text: str) -> str:
    """Pull the last JSON object out of leftover thinking, if the model hid the answer there."""
    blob = re.sub(r"</?think>", "", text or "", flags=re.I)
    start = blob.rfind("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        return ""
    candidate = blob[start:end + 1].strip()
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return ""
    return candidate if isinstance(data, dict) else ""


def chat(model: str, messages: list[dict], schema: dict, use_gpu: bool, timeout: float = 120,
         keep_alive: int | str = 0, num_ctx: int = 2048, num_predict: int = 1536,
         attempts: int = 3) -> dict:
    body = {
        "model": model,
        "messages": messages,
        "format": schema,
        "stream": False,
        "think": False,
        "keep_alive": keep_alive,
        "options": {"temperature": 0, "num_ctx": num_ctx},
    }
    if not use_gpu:
        body["options"]["num_gpu"] = 0  # every layer on the CPU; VRAM untouched
        body["options"]["num_thread"] = int(config.load()["cpu_threads_in_game"])
    body["options"]["num_predict"] = int(num_predict)  # some models still "think" first; keep that bounded
    log.info("llm: model=%s gpu=%s keep_alive=%s", model, use_gpu, keep_alive)
    content = ""
    for _attempt in range(max(1, int(attempts))):
        reply = _post("/api/chat", body, timeout)
        message = reply.get("message") or {}
        raw = (message.get("content") or "").strip()
        thinking = (message.get("thinking") or "").strip()
        content = re.sub(r"<think>.*?</think>", "", raw, flags=re.S | re.I).strip()
        if not content or content == "{}":
            content = _json_from_text(raw) or _json_from_text(thinking) or _json_from_text(raw + "\n" + thinking)
        if content and content != "{}":
            break
        log.warning("llm gave an empty answer (%s); retrying", reply.get("done_reason"))
    if not content or content == "{}":
        raise RuntimeError("the language model gave an empty answer")
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        log.warning("llm returned bad JSON: %s", content[:300])
        recovered = {}
        for key in ("action", "game", "text", "goal", "app", "target", "contact", "key", "scene", "reason"):
            found = re.search(rf'"{key}"\s*:\s*"([^"]*)"', content)
            if found:
                recovered[key] = found.group(1)
        for key in ("x", "y", "x2", "y2", "amount"):
            found = re.search(rf'"{key}"\s*:\s*(-?\d+)', content)
            if found:
                recovered[key] = int(found.group(1))
        if recovered.get("action"):
            return recovered
        summary = re.search(r'"summary"\s*:\s*"(.*)', content, re.S)
        if summary:
            text = summary.group(1)
            text = text.rsplit('"', 1)[0] if text.endswith('"') or '",' in text[-4:] else text
            text = text.replace('\\"', '"').replace("\\n", " ").strip()
            if text:
                return {"summary": text}
        raise RuntimeError("the language model gave an unreadable answer")
    return data if isinstance(data, dict) else {}


def unload(model: str) -> None:
    """Make sure a model is out of memory (used when a run is cancelled mid-way)."""
    if not model:
        return
    try:
        _post("/api/generate", {"model": model, "keep_alive": 0}, 10)
    except Exception:
        pass


def unload_all() -> None:
    """Drop every Voice Pilot Ollama model so Game Mode VRAM is free."""
    cfg = config.load()
    for model in (cfg.get("llm_model"), cfg.get("llm_fallback_model"), cfg.get("vision_model")):
        unload(str(model or "").strip())


def constrained() -> bool:
    """True while a game is running or Game Mode (Gamescope) is the live session."""
    if games.game_running():
        return True
    try:
        return session.session() == "gamescope"
    except Exception:
        return False


def _normalize(data: dict, text: str = "", running: str = "") -> dict:
    if data.get("action") not in ACTIONS:
        data["action"] = "unknown"
    for key in INTENT_FIELDS:
        data[key] = str(data.get(key) or "").strip()
    game = data["game"]
    if game and not running:
        said = (text or "").lower()
        name = game.lower()
        mentioned = name in said or any(token in said for token in name.split() if len(token) > 3)
        if not mentioned:
            data["game"] = ""
    return data


def action_model() -> str:
    """Intent and planning stay on the small model."""
    cfg = config.load()
    return str(cfg.get("llm_model") or "qwen3:4b")


def _parse(model: str, text: str, running: str, use_gpu: bool) -> dict:
    keep = 0  # unload after the answer so idle Game Mode keeps VRAM free
    data = chat(
        model,
        [
            {"role": "system", "content": INTENT_PROMPT.replace("{running}", running or "none")},
            {"role": "user", "content": text},
        ],
        INTENT_SCHEMA,
        use_gpu,
        timeout=120,
        keep_alive=keep,
        num_ctx=4096,
        num_predict=400,
    )
    return _normalize(data, text, running)


def intent(text: str, running: str, use_gpu: bool) -> dict:
    cfg = config.load()
    primary = action_model()
    stronger = str(cfg.get("llm_fallback_model") or "").strip()
    if constrained() and stronger and stronger != primary:
        unload(stronger)
    data = _parse(primary, text, running, use_gpu)
    if data["action"] == "unknown" and stronger and stronger != primary and not constrained():
        log.info("intent unknown from %s; retrying with %s", primary, stronger)
        try:
            retry = _parse(stronger, text, running, use_gpu)
        except Exception:
            log.exception("backup intent model failed")
            unload(stronger)
            return data
        unload(stronger)
        if retry["action"] != "unknown":
            return retry
    return data


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["steps"],
}


def plan(goal: str, running: str, use_gpu: bool) -> list[str]:
    """Write a short action list before any screenshot."""
    data = chat(
        action_model(),
        [
            {"role": "system", "content":
             "Write a short action list for a PC voice assistant. "
             "Return JSON {\"steps\": [\"...\", \"...\"]}. "
             "Use 2 to 6 short steps. Last step is done. "
             "Known Steam menus do not need screenshots: open settings, select Controller, open Library. "
             "In a game, a step can be open the pause menu or select Options. "
             f"Running game: {running or 'none'}"},
            {"role": "user", "content": goal},
        ],
        PLAN_SCHEMA,
        use_gpu,
        timeout=45,
        keep_alive=0,
        num_ctx=2048,
        num_predict=200,
        attempts=2,
    )
    steps = []
    for item in data.get("steps") or []:
        text = str(item or "").strip()
        if text:
            steps.append(text)
    return steps[:6]


PICK_SCHEMA = {
    "type": "object",
    "properties": {"index": {"type": "integer"}},
    "required": ["index"],
}


def pick_game(said: str, options: list[dict], use_gpu: bool) -> int:
    """Index into options of the game the user meant, or -1."""
    cfg = config.load()
    listing = "\n".join(f"{i}: {g['name']}" for i, g in enumerate(options))
    data = chat(
        cfg["llm_model"],
        [
            {"role": "system", "content": "Pick the game the user meant from the numbered list. "
             "Speech recognition may have misheard the name. Choose the closest match. "
             "Answer -1 only if none of the names are related."},
            {"role": "user", "content": f"User said: {said}\n\n{listing}"},
        ],
        PICK_SCHEMA,
        use_gpu,
        timeout=60,
    )
    try:
        index = int(data.get("index", -1))
    except (TypeError, ValueError):
        return -1
    return index if 0 <= index < len(options) else -1
