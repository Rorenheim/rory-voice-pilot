"""Learned commands as real macros: compile a demonstration once, replay it deterministically.

A recording (watch.Recorder -> session.json) holds input events with timings, Steam UI routes
and screenshots. compile_session() turns it into steps:

    {"type": "route", "route": "/settings/controller"}          Steam UI page (Game Mode)
    {"type": "click", "x": .41, "y": .22, "button": "left", "anchor": "Video"}
    {"type": "key", "key": "ctrl+s"}   {"type": "pad", "button": "a"}   {"type": "scroll", ...}

replay() runs them with short pauses. Before a click it looks for the anchor text near where
it was (OCR on a small region); if the window moved it finds the text elsewhere; if the text
is gone, the OCR screen agent does that one step. Old recordings are compiled on first use.
"""

from __future__ import annotations

import json
import logging
import os
import time

from evdev import ecodes as e

from voicepilot.core import config
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token

log = logging.getLogger("voicepilot")

VERSION = 2
MIN_GAP_S, MAX_GAP_S = 0.15, 1.0
ANCHOR_BOX = (0.16, 0.10)    # half-size of the region searched around a click (normalized)

_PAD = {
    "BTN_SOUTH": "a", "BTN_A": "a", "BTN_EAST": "b", "BTN_B": "b", "BTN_NORTH": "x", "BTN_X": "x",
    "BTN_WEST": "y", "BTN_Y": "y", "BTN_TL": "lb", "BTN_TR": "rb", "BTN_SELECT": "select",
    "BTN_START": "start", "BTN_THUMBL": "ls", "BTN_THUMBR": "rs",
    "BTN_DPAD_UP": "dup", "BTN_DPAD_DOWN": "ddown", "BTN_DPAD_LEFT": "dleft", "BTN_DPAD_RIGHT": "dright",
}
_MODIFIERS = {"KEY_LEFTCTRL": "ctrl", "KEY_RIGHTCTRL": "ctrl", "KEY_LEFTSHIFT": "shift",
              "KEY_RIGHTSHIFT": "shift", "KEY_LEFTALT": "alt", "KEY_RIGHTALT": "alt"}
_BUTTONS = {"BTN_LEFT": "left", "BTN_RIGHT": "right", "BTN_MIDDLE": "middle", "BTN_TOUCH": "left"}
_IGNORE_ROUTES = ("/library/home", "/login")


def _ptt_codes() -> set[str]:
    codes = (config.load().get("ptt") or {}).get("codes") or []
    names = set()
    for code in codes:
        try:
            name = e.KEY.get(int(code)) or e.BTN.get(int(code))
        except (TypeError, ValueError):
            continue
        for n in (name if isinstance(name, (list, tuple)) else [name]):
            if n:
                names.add(str(n))
    return names


def _shot_before(screens: list[dict], t: float) -> dict | None:
    earlier = [s for s in screens if float(s.get("t", 0)) <= t]
    return earlier[-1] if earlier else (screens[0] if screens else None)


def _anchor(folder: str, shot: dict | None, fx: float, fy: float) -> str:
    """The text the user clicked on, read from the screenshot taken just before the click."""
    if not shot:
        return ""
    from PIL import Image
    from voicepilot.perceive import ocr

    path = os.path.join(folder, shot.get("file") or "")
    if not os.path.isfile(path):
        return ""
    try:
        with Image.open(path) as img:
            words = ocr.read(img.convert("RGB"), region=(max(0, fx - 0.12), max(0, fy - 0.05),
                                                         min(1, fx + 0.12), min(1, fy + 0.05)))
    except Exception:  # noqa: BLE001
        log.exception("macro: anchor OCR failed")
        return ""
    if not words:
        return ""
    inside = [w for w in words if w.x0 - 0.01 <= fx <= w.x1 + 0.01 and w.y0 - 0.01 <= fy <= w.y1 + 0.01]
    best = inside[0] if inside else min(words, key=lambda w: abs(w.cx - fx) + 2 * abs(w.cy - fy))
    return best.text if abs(best.cx - fx) < 0.12 and abs(best.cy - fy) < 0.04 else ""


def compile_session(folder: str, session: dict) -> dict:
    """Recording -> replayable steps."""
    ptt = _ptt_codes()
    screens = session.get("screens") or []
    steps: list[dict] = []
    held: set[str] = set()
    cursor_seen = False
    for item in session.get("inputs") or []:
        kind, code, t = item.get("kind"), str(item.get("code") or ""), float(item.get("t") or 0)
        if code in ptt:
            continue
        if kind == "click":
            cursor = item.get("cursor") or {}
            if not (cursor.get("width") and cursor.get("height")):
                continue
            fx, fy = cursor["x"] / cursor["width"], cursor["y"] / cursor["height"]
            cursor_seen = True
            steps.append({"type": "click", "x": round(fx, 4), "y": round(fy, 4), "t": t,
                          "button": _BUTTONS.get(code, "left"),
                          "anchor": _anchor(folder, _shot_before(screens, t), fx, fy)})
        elif kind == "key":
            if code in _MODIFIERS:
                (held.add if item.get("down") else held.discard)(_MODIFIERS[code])
                continue
            if not item.get("down"):
                continue
            if code in _PAD:
                steps.append({"type": "pad", "button": _PAD[code], "t": t})
            elif code.startswith("KEY_"):
                name = code[4:].lower()
                steps.append({"type": "key", "key": "+".join(sorted(held) + [name]), "t": t})
        elif kind == "axis" and code in ("ABS_HAT0X", "ABS_HAT0Y"):
            value = int(item.get("value") or 0)
            if value:
                button = {("ABS_HAT0X", -1): "dleft", ("ABS_HAT0X", 1): "dright",
                          ("ABS_HAT0Y", -1): "dup", ("ABS_HAT0Y", 1): "ddown"}.get((code, max(-1, min(1, value))))
                if button:
                    steps.append({"type": "pad", "button": button, "t": t})
        elif kind == "move" and item.get("wheel") and steps and cursor_seen:
            last_click = next((s for s in reversed(steps) if s["type"] == "click"), None)
            if last_click:
                steps.append({"type": "scroll", "x": last_click["x"], "y": last_click["y"],
                              "amount": int(item["wheel"]), "t": t})
    routes = [r for r in session.get("routes") or [] if r.get("route") not in _IGNORE_ROUTES]
    final_route = routes[-1]["route"] if routes else ""
    if final_route and not any(s["type"] == "click" for s in steps):
        # Game Mode: controller navigation is invisible to evdev, but where it ended is known.
        steps = [{"type": "route", "route": final_route, "t": 0.0}]
    return {"version": VERSION, "steps": steps, "final_route": final_route,
            "session": session.get("start", {}).get("session") or ""}


def ensure_compiled(entry: dict) -> dict:
    """Compile an older learned command on first use and remember the result."""
    macro = entry.get("macro")
    if isinstance(macro, dict) and macro.get("version") == VERSION:
        return macro
    folder = entry.get("dir") or ""
    try:
        with open(os.path.join(folder, "session.json"), "r", encoding="utf-8") as handle:
            session = json.load(handle)
    except (OSError, json.JSONDecodeError):
        session = {}
    macro = compile_session(folder, session)
    from voicepilot.skills import watch

    commands = watch.load_commands()
    for command in commands:
        if command.get("id") == entry.get("id"):
            command["macro"] = macro
    watch._save_commands(commands)
    entry["macro"] = macro
    log.info("macro: compiled %r -> %d steps", entry.get("command"), len(macro["steps"]))
    return macro


def _screen():
    from PIL import Image
    from voicepilot.perceive import screen

    path = os.path.join(config.RUNTIME_DIR, "rory-macro.png")
    screen.save(path)
    with Image.open(path) as img:
        img.load()
        image = img.convert("RGB")
    try:
        os.remove(path)
    except OSError:
        pass
    return image


def _locate(step: dict) -> tuple[float, float] | None:
    """Where the anchor is now: near the recorded spot first, then anywhere on screen."""
    from voicepilot.perceive import ocr

    image = _screen()
    x, y = step["x"], step["y"]
    region = (max(0, x - ANCHOR_BOX[0]), max(0, y - ANCHOR_BOX[1]), min(1, x + ANCHOR_BOX[0]), min(1, y + ANCHOR_BOX[1]))
    found = ocr.find(ocr.read(image, region=region), step["anchor"], near=(x, y))
    if found is None:
        found = ocr.find(ocr.read(image), step["anchor"], near=(x, y))
    if found is None:
        return None
    return found.cx, found.cy


def replay(entry: dict, use_gpu: bool) -> tuple[bool, str]:
    from voicepilot.control.uinput import devices
    from voicepilot.skills import agent, games, steamui

    token = current_token()
    progress = current_progress()
    macro = ensure_compiled(entry)
    steps = macro.get("steps") or []
    name = entry.get("command") or "the learned command"
    if not steps:
        # Nothing replayable was recorded: hand the goal and its end state to the screen agent.
        hint = f"The user showed this once; it ended on Steam page {macro['final_route']}." if macro.get("final_route") else ""
        running = games.running()
        return agent.run(name, running[0] if running else None, use_gpu, hints=hint)
    devices.hold_pad()
    try:
        return _replay_steps(entry, steps, name, token, progress)
    finally:
        devices.release_pad()


def _replay_steps(entry, steps, name, token, progress) -> tuple[bool, str]:
    from voicepilot.control.uinput import devices
    from voicepilot.skills import agent, games, steamui

    previous_t = None
    for index, step in enumerate(steps, 1):
        token.check()
        if previous_t is not None:
            token.sleep(max(MIN_GAP_S, min(MAX_GAP_S, float(step.get("t", 0)) - previous_t)))
        previous_t = float(step.get("t", 0))
        kind = step["type"]
        label = {"route": "Opening the page", "click": f"Clicking “{step.get('anchor') or 'there'}”",
                 "key": f"Pressing {step.get('key')}", "pad": f"Pressing {step.get('button')}",
                 "scroll": "Scrolling"}.get(kind, kind)
        if progress is not None:
            progress.step(index, len(steps), label)
        if kind == "route":
            if not steamui.navigate(step["route"]):
                return False, "Steam's interface did not respond."
            token.sleep(0.4)
            if steamui.current_route() != step["route"]:
                log.info("macro: route %s did not open", step["route"])
        elif kind == "click":
            x, y = step["x"], step["y"]
            if step.get("anchor"):
                where = _locate(step)
                if where is None:
                    running = games.running()
                    ok, message = agent.run(f'click "{step["anchor"]}"', running[0] if running else None, use_gpu)
                    if not ok:
                        return False, f"Couldn't find “{step['anchor']}” on screen."
                    continue
                x, y = where
            if step.get("button") == "right":
                devices.right_click(x, y)
            else:
                devices.click(x, y)
        elif kind == "key":
            devices.key(step["key"])
        elif kind == "pad":
            devices.pad_button(step["button"])
        elif kind == "scroll":
            devices.scroll(step["x"], step["y"], int(step.get("amount") or -1))
    return True, f"Done: {name}."
