"""One LLM call that picks a skill and its fields. The action list comes from the registry.

The system prompt is identical for every call (the running game goes in the user message),
so Ollama can reuse the evaluated prompt while the model stays loaded."""

import logging

from voicepilot.core import llm
from voicepilot.router import registry

log = logging.getLogger("voicepilot")

FIELDS = ("game", "text", "goal", "app", "target", "contact")

_HEAD = """You turn one spoken command into JSON for a gaming PC voice assistant.
Read the whole command and the current context before choosing an action.
Search is not always the web. Steam library, Steam store, and Steam's search box are steam_search.
Use open_website only for a named website, the browser, google, or an explicit web/online search.
If Steam is open and the user says search, find a game, or go to search, prefer steam_search.
Keep every field short. goal and text are a brief instruction, not an explanation.
Choose unknown only if the words are not a command or question at all.
Opening Steam settings or a Steam settings tab is steam_settings, never screen_task.
Changing a value in Steam settings is steam_setting with "goal" = the whole request.
A website or online service (LinkedIn, YouTube, reddit.com) is open_website; "the browser" is open_website.
Speech recognition is imperfect; guess the intended game, app, contact, room, or setting.
Leave "game" empty unless the user named a game or a game is running.
For change_setting, change_controls, and screen_task, "game" is the game named, or "" for the running game.
Do not use answer_me for volume, windows, Steam, Discord, screenshots, HDR, or other device commands.
Leave unused fields as "".
Actions:
"""
_TAIL = '- unknown: only if there is no usable command.'

_cache: dict = {}


def _prompt() -> tuple[str, dict]:
    if not _cache:
        actions = registry.names() + ["unknown"]
        _cache["prompt"] = _HEAD + registry.prompt_lines() + "\n" + _TAIL
        _cache["schema"] = {
            "type": "object",
            "properties": {"action": {"type": "string", "enum": actions},
                           **{name: {"type": "string"} for name in FIELDS}},
            "required": ["action", *FIELDS],
        }
    return _cache["prompt"], _cache["schema"]


def normalize(data: dict, text: str = "", running: str = "") -> dict:
    if data.get("action") not in registry.names():
        data["action"] = "unknown"
    for key in FIELDS:
        data[key] = str(data.get(key) or "").strip()
    game = data["game"]
    if game and not running:
        said = (text or "").lower()
        name = game.lower()
        mentioned = name in said or any(token in said for token in name.split() if len(token) > 3)
        if not mentioned:
            data["game"] = ""
    return data


def _steam_page() -> str:
    try:
        from voicepilot.skills import steamdom, steamui

        if steamdom.available():
            return steamui.current_route() or "open"
    except Exception:  # noqa: BLE001
        return ""
    return ""


def parse(text: str, running: str, use_gpu: bool, model: str | None = None) -> dict:
    prompt, schema = _prompt()
    data = llm.chat(
        model or llm.action_model(),
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": (
                f"Running game: {running or 'none'}\n"
                f"Steam page: {_steam_page() or 'not open'}\n"
                f"Command: {text}"
            )},
        ],
        schema,
        use_gpu,
        timeout=60,
        num_ctx=4096,
        num_predict=200,
    )
    return normalize(data, text, running)
