"""Helpers shared by skills: GPU policy, game name resolution, typing, Steam settings."""

import logging
import re

from voicepilot.control.uinput import devices, typeable
from voicepilot.core import config, llm
from voicepilot.skills import games

log = logging.getLogger("voicepilot")

SETTINGS = re.compile(r"\bsettings?\b", re.I)


def use_gpu(for_vision: bool = False) -> bool:
    mode = config.load()["inference"]
    if mode == "gpu":
        return True
    if mode == "cpu":
        return False
    if not games.game_running():
        return True
    return bool(for_vision and config.load()["vision_gpu_in_game"])


def resolve_game(said: str) -> dict | None:
    options = games.candidates(said)
    if not options:
        return None
    best = options[0]
    runner_up = options[1]["score"] if len(options) > 1 else 0
    # A clear winner needs no LLM call.
    if best["score"] >= 1.0 and best["score"] - runner_up >= 0.2:
        return best
    if best["score"] < 0.5:
        return None  # nothing close ("Dolphin" is not "Paladins"); never let the model force a pick
    index = llm.pick_game(said, options)
    if index >= 0:
        return options[index]
    return best if best["score"] >= 0.7 else None


def said_game(said: str) -> str:
    key = (said or "").strip().lower()
    if key in ("", "the game", "this game", "current", "current game", "running game", "it"):
        return ""
    return said


def target_running(said: str) -> dict | None:
    now = games.running()
    said = said_game(said)
    if not now:
        return None
    if not said:
        return now[0]
    wanted = resolve_game(said)
    if wanted:
        for game in now:
            if game["appid"] == wanted["appid"]:
                return game
    return now[0] if len(now) == 1 else None


def type_text(text: str) -> str:
    if not text:
        return "Nothing to type."
    if typeable(text):
        devices.type_text(text)
    else:
        from voicepilot.integrations import clipboard

        if not clipboard.put(text):
            raise RuntimeError("could not put the text on the clipboard")
        devices.paste()
    return f'Typed "{text}".'
