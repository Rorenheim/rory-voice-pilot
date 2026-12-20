"""Decide which skill handles a request. Fast paths first; the LLM only when needed.

Order (first hit wins):
  1. blocked phrases (power off, uninstall, ...)
  2. a pending messenger confirmation ("send it" / "cancel")
  3. learned macros: fuzzy match only, no model call. The user's own commands win over
     the built-in rules.
  3b. several commands joined by "and" / "then" / "after that" / "->": a plan that routes each
     part through this same function, in order (router/planner.py)
  4. rules: regex, a few milliseconds
  5. question shapes (game facts, "what is ...")
  6. one LLM call that picks the skill and its fields
  7. research: nothing fits; never a blind screen run
"""

import logging
import re
from dataclasses import dataclass

from voicepilot.router import intent as intent_model
from voicepilot.router import rules

log = logging.getLogger("voicepilot")

_VOLUME = re.compile(r"\b(volume|mute|unmute|louder|quieter)\b", re.I)
_IN_GAME = re.compile(r"\b(in[- ]game|game volume)\b", re.I)
_SETTINGS = re.compile(r"\bsettings?\b", re.I)
_STEAM_PAGE = re.compile(r"\b(steam|settings?|controllers?|friends|library|downloads|store|big picture)\b", re.I)


_STEAM_SKILLS = {"steam_settings", "steam_setting", "open_steam", "steam_page", "steam_ui", "steam_input",
                 "steam_client"}
_MENTIONS_STEAM = re.compile(r"\b(steam|settings?|big picture|library|store|friends list|game mode|startup movie|"
                             r"boot (?:screen|video|movie)|steam input|controller layout|screensaver)\b|"
                             r"\bdownloads?\b(?!\s+(?:folder|directory|dir))", re.I)


@dataclass
class Route:
    kind: str            # blocked | confirm | rule | macro | question | llm | research
    skill: str           # registry name, "" when blocked
    intent: dict
    message: str = ""    # for blocked
    macro: dict | None = None


def blank(action: str, said: str, **fields) -> dict:
    data = {"action": action, **{name: "" for name in intent_model.FIELDS}}
    data.update(fields)
    if "goal" not in fields:
        data["goal"] = said
    return data


def _system_volume(found: dict, text: str) -> bool:
    blob = f"{found.get('goal', '')} {found.get('target', '')} {text}"
    if _SETTINGS.search(blob) and _STEAM_PAGE.search(blob):
        return False
    if found["action"] != "change_setting" or not _VOLUME.search(blob):
        return False
    return not (found.get("game") or _IN_GAME.search(blob))


def _redirect(found: dict, text: str) -> str:
    """Fix the model's known confusions before running anything."""
    from voicepilot.skills import answers
    from voicepilot.skills.common import steam_settings_request

    action = found["action"]
    if action == "unknown":
        return "research"
    if action in _STEAM_SKILLS and not _MENTIONS_STEAM.search(text):
        return "screen_task"  # "go to the Downloads folder" is not Steam's downloads page
    if action in ("change_setting", "screen_task", "open_steam") and steam_settings_request(text, found):
        return "steam_settings"
    if _system_volume(found, text):
        return "set_volume"
    if action == "screen_task" and answers.looks_like_question(text):
        return "answer_me"
    return action


def redirect(found: dict, text: str) -> str:
    return _redirect(found, text)


def route(text: str, running: str, use_gpu: bool, allow_plan: bool = True, allow_repair: bool = True) -> Route:
    from voicepilot.skills import answers, htpc, messengers, watch

    blocked = htpc.blocked(text)
    if blocked:
        return Route("blocked", "", blank("blocked", text), message=blocked)

    if messengers.pending():
        if messengers.looks_like_confirm(text):
            return Route("confirm", "confirm_send", blank("confirm_send", text))
        if messengers.looks_like_cancel(text):
            return Route("confirm", "cancel_send", blank("cancel_send", text, goal="cancel"))
        messengers.clear()

    learned = watch.match(text)
    if learned:
        return Route("macro", "learned", blank("learned", text, text=text, goal=learned.get("command") or ""),
                     macro=learned)

    if allow_plan:
        from voicepilot.router import planner

        steps = planner.split(text)
        if len(steps) >= 2:
            return Route("plan", "plan", blank("plan", text, steps=steps))

    ruled = rules.match(text)
    if ruled:
        return Route("rule", ruled["action"], ruled)

    if answers.looks_like_game_fact(text):
        return Route("question", "game_info", blank("game_info", text, text=text))
    if answers.looks_like_question(text):
        question = answers.question_text(text)
        return Route("question", "answer_me", blank("answer_me", text, text=question, goal=""))

    from voicepilot.core import llm

    # Steps of a multi-step request use the stronger agent model; single commands stay fast.
    found = intent_model.parse(text, running, use_gpu, model=None if allow_plan else llm.agent_model())
    if found["action"] == "unknown" and allow_repair:
        from voicepilot.router import repair

        fixed = repair.fix(text, use_gpu)
        if fixed:
            again = route(fixed, running, use_gpu, allow_plan=allow_plan, allow_repair=False)
            again.intent["repaired_from"] = text
            return again
    skill = _redirect(found, text)
    found["action"] = skill
    return Route("llm" if skill != "research" else "research", skill, found)
