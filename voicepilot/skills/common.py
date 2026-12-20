"""Helpers shared by skills: GPU policy, game name resolution, typing, Steam settings."""

import logging
import re

from voicepilot.control.uinput import devices, typeable
from voicepilot.core import config, events, llm
from voicepilot.skills import games, steamui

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


def resolve_game(said: str, gpu: bool) -> dict | None:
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
    index = llm.pick_game(said, options, gpu)
    if index >= 0:
        return options[index]
    return best if best["score"] >= 0.7 else None


def said_game(said: str) -> str:
    key = (said or "").strip().lower()
    if key in ("", "the game", "this game", "current", "current game", "running game", "it"):
        return ""
    return said


def target_running(said: str, gpu: bool) -> dict | None:
    now = games.running()
    said = said_game(said)
    if not now:
        return None
    if not said:
        return now[0]
    wanted = resolve_game(said, gpu)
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
        from htpc_core import clipboard  # games.py put htpc_core on sys.path

        result = clipboard.set_text({"text": text, "confirm": "do-it"})
        if not result.get("ok"):
            raise RuntimeError("could not put the text on the clipboard")
        devices.paste()
    return f'Typed "{text}".'


def steam_settings_request(text: str, intent: dict) -> bool:
    blob = f"{text} {intent.get('goal', '')} {intent.get('target', '')} {intent.get('text', '')}"
    if intent.get("action") in ("steam_settings",):
        return True
    if re.search(r"\b(in[- ]game|game settings|pause menu)\b", blob, re.I):
        return False
    if SETTINGS.search(blob) and not re.search(r"\b(game|graphics|resolution)\b", blob, re.I):
        return True
    if re.search(r"\bcontrollers?\b", blob, re.I) and re.search(r"\b(show|list|settings?|select|connected)\b", blob, re.I):
        return True
    if intent.get("action") == "open_steam" and (SETTINGS.search(blob) or steamui.tab_key(intent.get("target") or "")):
        return True
    return False


def open_steam_settings(text: str, intent: dict, cancel) -> tuple[bool, str]:
    blob = f"{text} {intent.get('goal', '')} {intent.get('target', '')}"
    tab = steamui.tab_key(intent.get("target") or "") or steamui.tab_key(blob)
    wants_tab = bool(tab) and (
        intent.get("action") == "steam_settings"
        or SETTINGS.search(blob)
        or tab == "controller"
    )
    events.emit("working", "Opening Steam settings…" if not wants_tab else f"Opening Steam {tab} settings…")
    if cancel.is_set():
        return False, "Stopped."
    if wants_tab and tab == "controller" and re.search(r"\b(show|list|connected)\b", blob, re.I):
        return steamui.show_connected_controllers()
    if wants_tab:
        return steamui.open_tab(tab)
    if SETTINGS.search(blob) or (intent.get("target") or "").lower() in ("", "settings", "setting"):
        return steamui.open_settings()
    return steamui.open_page(intent.get("target") or text)


def screen_goal(goal: str, game: dict | None, cancel, pause_first: bool = False) -> tuple[bool, str]:
    """Hand one goal to the screen agent. The warm text model stays loaded."""
    from voicepilot.perceive import ocr
    from voicepilot.skills import agent, vision

    events.emit("working", goal)
    if ocr.available():
        return agent.run(goal, game, use_gpu(), pause_first=pause_first)
    return vision.run(goal, game, use_gpu(for_vision=True), cancel, pause_first=pause_first)


def known_step(step: str, cancel) -> tuple[bool, str] | None:
    """A planned step that a fast path can do without looking at the screen."""
    from voicepilot.router import rules
    from voicepilot.router.registry import Context, get

    ruled = rules.match(step)
    if ruled:
        found = get(ruled["action"])
        if found is not None:
            return found.run(Context(step, ruled, cancel, None))
    tab = steamui.tab_key(step)
    if tab and re.search(r"\b(select|open|show|controller|settings?)\b", step, re.I):
        return steamui.open_tab(tab)
    if SETTINGS.search(step) and not re.search(r"\b(game|graphics)\b", step, re.I):
        return steamui.open_settings()
    return None


def planned_screen(goal: str, game: dict | None, cancel, gpu: bool,
                   pause_first: bool = False) -> tuple[bool, str]:
    events.emit("working", "Planning the steps…")
    running = (game or {}).get("name") or ""
    try:
        steps = llm.plan(goal, running, gpu)
    except Exception:
        log.exception("plan failed")
        steps = []
    if not steps:
        return screen_goal(goal, game, cancel, pause_first=pause_first)
    log.info("plan: %s", steps)
    last = (True, "Done.")
    first = True
    for step in steps:
        if cancel.is_set():
            return False, "Stopped."
        if step.strip().lower() in ("done", "finished", "stop"):
            return last if last[0] else (True, last[1] or "Done.")
        known = known_step(step, cancel)
        if known is not None:
            last = known
            if not last[0]:
                return last
            first = False
            continue
        last = screen_goal(step, game, cancel, pause_first=pause_first and first)
        first = False
        if not last[0]:
            return last
    return last
