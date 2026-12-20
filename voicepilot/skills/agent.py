"""OCR-first screen agent: read the screen as text, let the warm 4B model pick the next control.

Each step: screenshot -> OCR (words with positions) -> the text model chooses one action by
the word's number (click it, press a key or pad button, type, scroll) -> act. No separate
"vision mode": the vision model is called only when the screen has no usable text twice in a
row (icon-only menus), and then for that one goal. Steps are ~1-2 s instead of 5-15 s.
"""

from __future__ import annotations

import logging
import os
import time

from voicepilot.core import config, llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token
from voicepilot.perceive import ocr, screen
from voicepilot.control.uinput import devices

log = logging.getLogger("voicepilot")

MAX_STEPS = 10
SETTLE_S = 0.6            # menus animate after a click

STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["click", "key", "pad", "type", "scroll", "done", "fail", "look"]},
        "id": {"type": "integer"},
        "key": {"type": "string"},
        "text": {"type": "string"},
    },
    "required": ["action", "id", "key", "text"],
}

SYSTEM = """You operate a PC screen for the user, one action at a time. Reply with JSON only.
You get the goal, what was done so far, and the text on the screen now as numbered items
"[n] label @ (x, y)" with x, y from 0 (left/top) to 1 (right/bottom).
Actions:
- click: click item id (use the number in brackets).
- key: press key = esc, enter, tab, up, down, left, right, pageup, pagedown, backspace.
- pad: press controller button key = a, b, x, y, start, select, lb, rb, dup, ddown, dleft, dright.
- type: type text into the focused field.
- scroll: scroll the list under item id (text = "down" or "up").
- done: the goal is reached on this screen. fail: it is impossible here.
- look: the screen has no useful text (icons only); a vision model will look instead.
Rules: never click Quit, Exit, Delete, Uninstall, New Game, Load, Shut Down or Reset.
If gameplay is showing (no menu text), press key esc to open the menu.
Prefer the shortest path. Unused fields: id -1, key "", text "". Answer with the JSON only."""

_FORBIDDEN = {"quit", "exit", "exit game", "exit to desktop", "delete", "uninstall", "new game", "load game",
              "shut down", "shutdown", "power off", "reboot", "reset", "reset to default", "overwrite"}


def _forbidden(label: str) -> bool:
    words = " ".join(label.lower().split())
    return words in _FORBIDDEN or any(words.startswith(f + " ") for f in ("quit", "delete", "uninstall"))


def _snap() -> tuple[object, str]:
    from PIL import Image

    path = os.path.join(config.RUNTIME_DIR, "rory-agent.png")
    screen.save(path)
    with Image.open(path) as img:
        img.load()
        image = img.convert("RGB")
    thumb = image.resize((32, 18)).convert("L").tobytes()
    try:
        os.remove(path)
    except OSError:
        pass
    return image, bytes(b // 16 for b in thumb).hex()


def run(goal: str, game: dict | None, use_gpu: bool, pause_first: bool = False,
        hints: str = "") -> tuple[bool, str]:
    """Reach goal on the screen. Falls back to the vision agent for icon-only screens."""
    from voicepilot.skills import vision

    token = current_token()
    progress = current_progress()
    appid = (game or {}).get("appid", "screen")
    known = vision._hint_text(appid)
    context = "\n".join(x for x in (f"Game: {(game or {}).get('name')}" if game else "",
                                     f"Session: {screen.session()}", known, hints) if x)
    model = llm.action_model()
    history: list[str] = []
    route: list[str] = []
    blank_screens = 0
    same_screen = 0
    last_digest = ""

    def show(i: int, detail: str, stage: str = "acting") -> None:
        if progress is not None:
            progress.stage(stage, detail)
            progress.step(i, MAX_STEPS, detail)

    if pause_first:
        devices.key("esc")
        history.append("key esc (open the menu)")
        token.sleep(0.8)

    for step_no in range(1, MAX_STEPS + 1):
        token.check()
        show(step_no, "Reading the screen…", "looking")
        image, digest = _snap()
        words = ocr.read(image)
        token.check()
        same_screen = same_screen + 1 if digest == last_digest else 0
        last_digest = digest
        if same_screen >= 3:
            return False, "The screen stopped changing."
        if len(words) < 2:
            blank_screens += 1
            if blank_screens >= 2:
                show(step_no, "No text here, looking with the vision model…", "looking")
                return vision.run(goal, game, use_gpu, token, pause_first=False)
        else:
            blank_screens = 0
        recent = "\n".join(history[-6:]) or "(nothing yet)"
        user = (f"Goal: {goal}\n{context}\nDone so far:\n{recent}\n"
                f"{'(the screen did not change after the last action)' if same_screen else ''}\n"
                f"Screen text:\n{ocr.listing(words) or '(no text)'}\nNext action as JSON.")
        try:
            step = llm.chat(model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                            STEP_SCHEMA, use_gpu, timeout=60, num_predict=60)
        except Exception:  # noqa: BLE001
            log.exception("agent: model call failed")
            step = {}
        token.check()
        action = str(step.get("action") or "")
        reason = ""
        try:
            index = int(step.get("id", -1))
        except (TypeError, ValueError):
            index = -1
        word = words[index] if 0 <= index < len(words) else None
        log.info("agent %d: %s id=%s (%s) key=%r text=%r", step_no, action, index,
                 word.text if word else "-", step.get("key"), step.get("text"))

        if action == "done":
            vision._save_hint(appid, goal, route)
            return True, reason or "Done."
        if action == "fail":
            return False, reason or "I couldn't find a way to do that here."
        if action == "look":
            show(step_no, "Looking closer with the vision model…", "looking")
            return vision.run(goal, game, use_gpu, token, pause_first=False)
        if action in ("click", "scroll") and word is None:
            history.append(f"{action} id {index} -> no such item; pick a listed number")
            continue
        if action == "click":
            if _forbidden(word.text):
                history.append(f'click "{word.text}" -> BLOCKED, not allowed')
                continue
            show(step_no, f"Clicking “{word.text}”")
            devices.click(word.cx, word.cy)
            history.append(f'click "{word.text}"')
            route.append(word.text)
        elif action == "key":
            key = str(step.get("key") or "")
            show(step_no, f"Pressing {key}")
            if not devices.key(key):
                history.append(f"key {key} -> unknown key")
                continue
            history.append(f"key {key}")
            route.append(f"[{key}]")
        elif action == "pad":
            button = str(step.get("key") or "")
            show(step_no, f"Pressing {button} on the controller")
            if not devices.pad_button(button):
                history.append(f"pad {button} -> unknown button")
                continue
            history.append(f"pad {button}")
            route.append(f"pad {button}")
        elif action == "type":
            text = str(step.get("text") or "")
            show(step_no, "Typing…")
            devices.type_text(text)
            history.append(f'type "{text}"')
        elif action == "scroll":
            down = str(step.get("text") or "down").lower() != "up"
            show(step_no, f"Scrolling {'down' if down else 'up'}")
            devices.scroll(word.cx, word.cy, -3 if down else 3)
            history.append(f"scroll {'down' if down else 'up'} at \"{word.text}\"")
        else:
            history.append("no valid action; choose one of the listed actions")
            continue
        token.sleep(SETTLE_S)
    return False, "That took too many steps; stopped."
