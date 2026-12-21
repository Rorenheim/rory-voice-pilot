"""Misheard names: "open the lock" -> "open Deadlock". One agent-model call, used only when a
request reached a dead end (unknown intent, or no game/app/room matched)."""

from __future__ import annotations

import logging
import re

from voicepilot.core import llm

log = logging.getLogger("voicepilot")

DEAD_END = re.compile(r"\b(no (installed )?(game|app)s? (matches|named)|couldn't find|not found|"
                      r"didn't understand|don't know how|no skill)\b", re.I)

SCHEMA = {"type": "object", "properties": {"meant": {"type": "string"}, "changed": {"type": "boolean"}},
          "required": ["meant", "changed"]}

SYSTEM = """Speech recognition misheard a voice command for a gaming PC assistant.
Using the known names below, rewrite the command as the user most likely said it. Fix only
misheard names or words (e.g. "the lock" -> "Deadlock", "this cord" -> "Discord"); keep the rest.
If nothing looks misheard, return it unchanged with changed = false. JSON only."""


def _names() -> str:
    from voicepilot.skills import desktop, games

    try:
        game_names = [g["name"] for g in games.installed()]
    except Exception:  # noqa: BLE001
        game_names = []
    try:
        app_names = [a["name"] for a in desktop.installed_apps()][:80]
    except Exception:  # noqa: BLE001
        app_names = []
    return (f"Games: {', '.join(game_names)}\nApps: {', '.join(app_names)}\n"
            "Other: Steam, Big Picture, Discord, Telegram, Deadlock lobby, Hey Rory")


def fix(text: str, use_gpu: bool) -> str | None:
    """The corrected command, or None if it doesn't look misheard."""
    try:
        data = llm.chat(llm.action_model(), [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": f"{_names()}\n\nHeard: {text}"},
        ], SCHEMA, use_gpu, timeout=60, num_ctx=4096, num_predict=120)
    except Exception:  # noqa: BLE001
        log.exception("repair failed")
        return None
    meant = str(data.get("meant") or "").strip()
    if not data.get("changed") or not meant or meant.lower().strip(" .") == text.lower().strip(" ."):
        return None
    log.info("repair: %r -> %r", text, meant)
    return meant
