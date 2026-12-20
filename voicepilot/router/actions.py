"""Turn a transcript into an action and carry it out."""

import logging
import re
import threading

from voicepilot.skills import answers, desktop, discordctl, games, htpc, messengers, steamui, vision, watch
from voicepilot.core import config, events, llm
from voicepilot.router import rules
from voicepilot.perceive import screen
from voicepilot.control.uinput import devices, typeable

log = logging.getLogger("voicepilot")

_VOLUME = re.compile(r"\b(volume|mute|unmute|louder|quieter)\b", re.I)
_IN_GAME = re.compile(r"\b(in[- ]game|game volume)\b", re.I)
_APP_VOLUME = re.compile(r"\b(game|app|discord|spotify|firefox|steam)\b.{0,20}\bvolume\b|\bvolume\b.{0,20}\b(game|app|discord)\b", re.I)
_SETTINGS = re.compile(r"\bsettings?\b", re.I)
_STEAM_PAGE = re.compile(r"\b(steam|settings?|controllers?|friends|library|downloads|store|big picture)\b", re.I)
def use_gpu(for_vision: bool = False) -> bool:
    mode = config.load()["inference"]
    if mode == "gpu":
        return True
    if mode == "cpu":
        return False
    if not games.game_running():
        return True
    return bool(for_vision and config.load()["vision_gpu_in_game"])


def _resolve(said: str, gpu: bool) -> dict | None:
    options = games.candidates(said)
    if not options:
        return None
    best = options[0]
    runner_up = options[1]["score"] if len(options) > 1 else 0
    # A clear winner needs no LLM call.
    if best["score"] >= 1.0 and best["score"] - runner_up >= 0.2:
        return best
    index = llm.pick_game(said, options, gpu)
    if index >= 0:
        return options[index]
    return best if best["score"] >= 0.7 else None


def _said_game(said: str) -> str:
    key = (said or "").strip().lower()
    if key in ("", "the game", "this game", "current", "current game", "running game", "it"):
        return ""
    return said


def _target_running(said: str, gpu: bool) -> dict | None:
    now = games.running()
    said = _said_game(said)
    if not now:
        return None
    if not said:
        return now[0]
    wanted = _resolve(said, gpu)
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


def _system_volume(intent: dict, text: str) -> bool:
    blob = f"{intent.get('goal', '')} {intent.get('target', '')} {text}"
    if _SETTINGS.search(blob) and _STEAM_PAGE.search(blob):
        return False
    if intent["action"] == "set_volume":
        return True
    if intent["action"] != "change_setting":
        return False
    if not _VOLUME.search(blob):
        return False
    if intent.get("game") or _IN_GAME.search(blob):
        return False
    return True


def _steam_settings_request(text: str, intent: dict) -> bool:
    blob = f"{text} {intent.get('goal', '')} {intent.get('target', '')} {intent.get('text', '')}"
    if intent.get("action") in ("steam_settings",):
        return True
    if re.search(r"\b(in[- ]game|game settings|pause menu)\b", blob, re.I):
        return False
    if _SETTINGS.search(blob) and not re.search(r"\b(game|graphics|resolution)\b", blob, re.I):
        return True
    if re.search(r"\bcontrollers?\b", blob, re.I) and re.search(r"\b(show|list|settings?|select|connected)\b", blob, re.I):
        return True
    if intent.get("action") == "open_steam" and (_SETTINGS.search(blob) or steamui.tab_key(intent.get("target") or "")):
        return True
    return False


def _open_steam_settings(text: str, intent: dict, cancel: threading.Event) -> tuple[bool, str]:
    blob = f"{text} {intent.get('goal', '')} {intent.get('target', '')}"
    tab = steamui.tab_key(intent.get("target") or "") or steamui.tab_key(blob)
    wants_tab = bool(tab) and (
        intent.get("action") == "steam_settings"
        or _SETTINGS.search(blob)
        or tab == "controller"
    )
    events.emit("working", "Opening Steam settings…" if not wants_tab else f"Opening Steam {tab} settings…")
    if cancel.is_set():
        return False, "Stopped."
    if wants_tab and tab == "controller" and re.search(r"\b(show|list|connected)\b", blob, re.I):
        return steamui.show_connected_controllers()
    if wants_tab:
        return steamui.open_tab(tab)
    if _SETTINGS.search(blob) or (intent.get("target") or "").lower() in ("", "settings", "setting"):
        return steamui.open_settings()
    return steamui.open_page(intent.get("target") or text)


def _known_step(step: str, cancel: threading.Event) -> tuple[bool, str] | None:
    ruled = rules.match(step)
    if ruled:
        return _run_known(ruled, step, cancel)
    tab = steamui.tab_key(step)
    if tab and re.search(r"\b(select|open|show|controller|settings?)\b", step, re.I):
        return steamui.open_tab(tab)
    if re.search(r"\bsettings?\b", step, re.I) and not re.search(r"\b(game|graphics)\b", step, re.I):
        return steamui.open_settings()
    return None


def _run_known(intent: dict, text: str, cancel: threading.Event) -> tuple[bool, str]:
    action = intent["action"]
    if action == "screenshot":
        return htpc.screenshot()
    if action == "gamepad":
        return devices.pad_command(intent.get("goal") or text)
    if action == "set_volume":
        events.emit("working", "Changing volume…")
        return desktop.set_volume(intent.get("goal") or text, intent.get("text") or "")
    if action in ("steam_settings", "open_steam"):
        return _open_steam_settings(text, intent, cancel)
    return False, "That command is not a known shortcut."


def _screen(goal: str, game: dict | None, cancel: threading.Event, pause_first: bool = False) -> tuple[bool, str]:
    events.emit("working", goal)
    llm.unload(llm.action_model())
    stronger = str(config.load().get("llm_fallback_model") or "").strip()
    if stronger:
        llm.unload(stronger)
    return vision.run(goal, game, use_gpu(for_vision=True), cancel, pause_first=pause_first)


def _planned_screen(goal: str, game: dict | None, cancel: threading.Event, gpu: bool,
                    pause_first: bool = False) -> tuple[bool, str]:
    events.emit("working", "Planning the steps…")
    running = (game or {}).get("name") or ""
    try:
        steps = llm.plan(goal, running, gpu)
    except Exception:
        log.exception("plan failed")
        steps = []
    llm.unload(llm.action_model())
    if not steps:
        return _screen(goal, game, cancel, pause_first=pause_first)
    log.info("plan: %s", steps)
    last = (True, "Done.")
    first = True
    for step in steps:
        if cancel.is_set():
            return False, "Stopped."
        if step.strip().lower() in ("done", "finished", "stop"):
            return last if last[0] else (True, last[1] or "Done.")
        known = _known_step(step, cancel)
        if known is not None:
            last = known
            if not last[0]:
                return last
            first = False
            continue
        last = _screen(step, game, cancel, pause_first=pause_first and first)
        first = False
        if not last[0]:
            return last
    return last


def handle(text: str, cancel: threading.Event, trace: dict | None = None) -> tuple[bool, str]:
    from voicepilot.control import session as live_session

    live_session.apply()
    blocked = htpc.blocked(text)
    if blocked:
        return False, blocked

    if messengers.pending():
        if messengers.looks_like_confirm(text):
            intent = {"action": "confirm_send", "game": "", "text": "", "goal": "",
                      "app": "", "target": "", "contact": ""}
            if trace is not None:
                trace["intent"] = intent
            return messengers.confirm()
        if messengers.looks_like_cancel(text):
            intent = {"action": "unknown", "game": "", "text": "", "goal": "cancel",
                      "app": "", "target": "", "contact": ""}
            if trace is not None:
                trace["intent"] = intent
            return messengers.cancel()
        messengers.clear()

    gpu = use_gpu()
    learned = watch.match(text, gpu)
    if learned:
        if trace is not None:
            trace["intent"] = {"action": "learned", "game": "", "text": text, "goal": learned.get("command") or "",
                               "app": "", "target": "", "contact": ""}
            trace["learned"] = learned.get("command")
        return watch.follow(learned, text, cancel, use_gpu(for_vision=True))

    ruled = rules.match(text)
    if ruled:
        log.info("intent: %s", ruled)
        if trace is not None:
            trace["intent"] = ruled
            trace["gpu"] = gpu
            trace["rules"] = True
        return _run_known(ruled, text, cancel)

    now = games.running()
    if answers.looks_like_game_fact(text):
        intent = {"action": "game_info", "game": "", "text": text, "goal": text,
                  "app": "", "target": "", "contact": ""}
        log.info("intent: %s", intent)
        if trace is not None:
            trace["intent"] = intent
            trace["gpu"] = gpu
            trace["speak"] = True
        game = now[0] if now else None
        return answers.game_fact(text, (game or {}).get("name") or "", gpu)

    if answers.looks_like_question(text):
        intent = {"action": "answer_me", "game": "", "text": answers.question_text(text),
                  "goal": "", "app": "", "target": "", "contact": ""}
        log.info("intent: %s", intent)
        if trace is not None:
            trace["intent"] = intent
            trace["gpu"] = gpu
            trace["speak"] = True
        return answers.answer(intent["text"] or text, gpu, speak=True)

    events.emit("working", "Thinking…")
    intent = llm.intent(text, ", ".join(g["name"] for g in now), gpu)
    log.info("intent: %s", intent)
    if trace is not None:
        trace["intent"] = intent
        trace["gpu"] = gpu
    action = intent["action"]

    if action == "unknown" and answers.looks_like_question(text):
        action = "answer_me"
        intent["action"] = action
        intent["text"] = intent.get("text") or answers.question_text(text)
    elif action == "unknown":
        action = "screen_task"
        intent["action"] = action
        intent["goal"] = intent.get("goal") or text

    if action == "type_text":
        return True, type_text(intent["text"])

    if action == "open_game":
        game = _resolve(intent["game"], gpu)
        if game is None:
            return False, f'No installed game matches "{intent["game"]}".'
        games.launch(game["appid"])
        return True, f"Starting {game['name']}."

    if action == "close_game":
        game = _target_running(intent["game"], gpu)
        if game is None:
            return False, "No matching game is running."
        events.emit("working", f"Closing {game['name']}…")
        closed = games.close(game["pid"])
        return closed, f"Closed {game['name']}." if closed else f"{game['name']} did not close."

    if _steam_settings_request(text, intent):
        return _open_steam_settings(text, intent, cancel)

    if _system_volume(intent, text):
        events.emit("working", "Changing volume…")
        app = intent.get("app") or intent.get("game") or ""
        if app or _APP_VOLUME.search(text):
            return htpc.app_volume(intent.get("goal") or text, intent.get("text") or "", app or text)
        return desktop.set_volume(intent.get("goal") or text, intent.get("text") or "")

    if action == "gamepad":
        return devices.pad_command(intent.get("goal") or intent.get("text") or text)

    if action == "mouse":
        goal = intent.get("goal") or text
        target = intent.get("target") or intent.get("text") or ""
        if target or re.search(r"\b(button|menu|settings|icon)\b", goal, re.I):
            return _planned_screen(f"{goal} {target}".strip(), _target_running(intent.get("game") or "", gpu), cancel, gpu)
        if re.search(r"\bright\b", goal, re.I):
            devices.right_click(0.5, 0.5)
            return True, "Right-clicked."
        if re.search(r"\bmove\b", goal, re.I):
            devices.move(0.5, 0.5)
            return True, "Moved the mouse."
        devices.click(0.5, 0.5)
        return True, "Clicked."

    if action in ("change_setting", "change_controls", "screen_task"):
        game = _target_running(intent["game"], gpu)
        goal = intent["goal"] or text
        pause_first = bool(game)
        return _planned_screen(goal, game, cancel, gpu, pause_first=pause_first)

    if action == "window":
        events.emit("working", "Changing windows…")
        if screen.session() == "gamescope":
            goal = intent.get("goal") or text
            app = intent.get("app") or intent.get("target") or ""
            return _planned_screen(f"{goal} {app}".strip(), _target_running(intent.get("game") or "", gpu), cancel, gpu)
        return desktop.window_action(intent.get("goal") or text, intent.get("app") or intent.get("target") or "")

    if action in ("open_steam", "steam_settings"):
        target = intent.get("target") or intent.get("goal") or text
        if _steam_settings_request(text, intent) or steamui.tab_key(target) or _SETTINGS.search(target):
            return _open_steam_settings(text, intent, cancel)
        return steamui.open_page(target)

    if action == "open_app":
        app = intent.get("app") or intent.get("target") or intent.get("game")
        if not app:
            return False, "Say which app to open."
        return desktop.open_app(app)

    if action == "discord_join":
        events.emit("working", "Opening Discord…")
        return discordctl.join_room(intent.get("target") or intent.get("goal") or text, cancel, use_gpu(for_vision=True))

    if action == "discord_leave":
        return discordctl.leave(cancel, use_gpu(for_vision=True))

    if action == "discord_mute":
        return discordctl.mute(intent.get("goal") or text, cancel, use_gpu(for_vision=True))

    if action == "discord_deafen":
        return discordctl.deafen(intent.get("goal") or text, cancel, use_gpu(for_vision=True))

    if action == "send_message":
        events.emit("working", "Drafting message…")
        return messengers.draft(intent.get("app") or "Telegram", intent.get("contact") or "", intent.get("text") or "")

    if action == "confirm_send":
        return messengers.confirm()

    if action == "answer_me":
        if trace is not None:
            trace["speak"] = True
        return answers.answer(intent.get("text") or text, gpu, speak=True)

    if action == "game_info":
        said = _said_game(intent.get("game") or "")
        game = _resolve(said, gpu) if said else (now[0] if now else None)
        name = (game or {}).get("name") or said
        if trace is not None:
            trace["speak"] = True
        return answers.game_fact(intent.get("goal") or text, name, gpu)

    if action == "open_game_page":
        target = intent.get("target") or intent.get("goal") or text
        if re.search(r"proton|grid", target, re.I):
            return htpc.open_site(target, intent.get("game") or "", lambda said: _resolve(said, gpu))
        return htpc.steam_game_page(intent.get("game") or "", lambda said: _resolve(said, gpu), target)

    if action == "steam_input":
        ok, message = htpc.steam_input(intent.get("game") or "", lambda said: _resolve(said, gpu))
        if ok and re.search(r"\bapply\b", text, re.I):
            game = _target_running(intent["game"], gpu)
            return _planned_screen("Apply the current Steam Input controller layout", game, cancel, gpu)
        return ok, message

    if action == "hdr":
        return htpc.hdr(intent.get("goal") or text)

    if action == "power_limit":
        return htpc.power_limit(intent.get("goal") or text, intent.get("text") or "")

    if action == "screenshot":
        return htpc.screenshot()

    if action == "game_status":
        return htpc.running_status()

    if action == "pause_game":
        return htpc.pause_game(False)

    if action == "resume_game":
        return htpc.pause_game(True)

    if action == "plugin_status":
        target = intent.get("target") or intent.get("goal") or text
        if re.search(r"lsfg|framegen|frame gen", target, re.I):
            return htpc.lsfg_status()
        return htpc.plugin_hint(target)

    return _planned_screen(text, _target_running("", gpu), cancel, gpu)
