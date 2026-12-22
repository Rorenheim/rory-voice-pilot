"""Learned commands as real macros: compile a demonstration once, replay it deterministically.

A recording (watch.Recorder -> session.json) holds input events with timings, Steam UI routes
and screenshots. compile_session() turns it into steps:

    {"type": "app", "app": "org.kde.dolphin"}                   this app in front, started if needed
    {"type": "click", "anchor": "Dark mode", "kind": "switch", "want": true, "x": .41, "y": .22, "in_window": [.3, .2],
     "expect": ["Equalizer"]}                                    a control by name, the state it got, what appeared then
    {"type": "key", "key": "ctrl+s"}   {"type": "pad", "button": "a"}   {"type": "scroll", ...}   {"type": "secret"}
    {"type": "route", "route": "/settings/controller"}          Steam UI page (Game Mode)

replay() brings each app up, finds each control by its name wherever it is now, and checks every click: a switch is set to
the state it was given, not flipped, and a page has to show what it showed in the recording. When a step doesn't work it
stops there and says which one, instead of clicking on blindly. Old recordings are compiled again on first use.
"""

from __future__ import annotations

import json
import logging
import os
import re

from evdev import ecodes as e

from voicepilot.core import config
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token

log = logging.getLogger("voicepilot")

VERSION = 3
MIN_GAP_S, MAX_GAP_S = 0.15, 1.0
APP_WAIT_S = 20.0             # how long an app may take to start
EXPECT_WAIT_S = 6.0          # how long a page may take to show what it showed when it was recorded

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


class _Shots:
    """The screenshots of a recording, read as controls; each one once."""

    def __init__(self, folder: str, screens: list[dict]):
        self.folder, self.screens, self._read = folder, screens, {}

    def controls(self, shot: dict | None) -> list:
        from PIL import Image
        from voicepilot.perceive import controls, ocr

        path = os.path.join(self.folder, (shot or {}).get("file") or "")
        if shot is None or not os.path.isfile(path):
            return []
        if path not in self._read:
            try:
                with Image.open(path) as img:
                    image = img.convert("RGB")
                self._read[path] = controls.from_picture(image, ocr.read(image))
            except Exception:  # noqa: BLE001
                log.exception("macro: could not read a screenshot")
                self._read[path] = []
        return self._read[path]

    def after(self, t: float, until: float) -> dict | None:
        """What it looked like once the click had worked: the last picture before the next step."""
        later = [s for s in self.screens if t + 0.3 < float(s.get("t", 0))]
        inside = [s for s in later if float(s.get("t", 0)) <= until]
        return (inside or later[:1] or [None])[-1]


def _pressed(found: list, fx: float, fy: float):
    """The control that was under the pointer."""
    def off(c):
        x0, y0, x1, y1 = c.box or (c.x, c.y, c.x, c.y)
        spots = [c.x, *(c.track or ()), *(o[1] for o in c.options)]
        x0, x1 = min(x0, *spots) - 0.01, max(x1, *spots) + 0.01
        return max(0, x0 - fx, fx - x1) + 2 * max(0, y0 - 0.012 - fy, fy - y1 - 0.012)
    near = [c for c in found if c.name and off(c) < 0.03]
    return min(near, key=lambda c: (off(c), abs(c.x - fx) + abs(c.y - fy))) if near else None


def _control(shots: _Shots, screens: list[dict], step: dict, until: float) -> None:
    """Name what was clicked, the state it had afterwards and what appeared, so replaying it doesn't depend on the place."""
    from voicepilot.perceive import controls as see

    before = shots.controls(_shot_before(screens, step["t"]))
    c = _pressed(before, step["x"], step["y"])
    after = shots.controls(shots.after(step["t"], until))
    if c is not None:
        step.update(anchor=c.name, kind=c.kind)
        if c.kind in ("switch", "slider", "choice"):
            now = see.same(after, c)
            if now is not None and now.state is not None:
                step["want"] = now.state
    had = {see.norm(o.name) for o in before}
    step["expect"] = [o.name for o in after if len(see.norm(o.name)) > 3 and see.norm(o.name) not in had
                      and not any(ch.isdigit() for ch in o.name)][:4]


def _in_front(apps: list[dict], t: float) -> dict | None:
    earlier = [a for a in apps if float(a.get("t", 0)) <= t]
    return earlier[-1] if earlier else (apps[0] if apps else None)


def _with_apps(steps: list[dict], apps: list[dict]) -> list[dict]:
    """Say which app each step belongs to. How an app was brought up (panel, launcher, search) becomes one step, "this app
    in front", because that works from anywhere."""
    if not apps:
        return steps
    out: list[dict] = []
    shown = None
    for step in steps:
        t, app = step["t"], _in_front(apps, step["t"])
        following = next((a for a in apps if t < float(a.get("t", 0)) <= t + 8 and not a.get("shell")), None)
        if app and app.get("width") and step["type"] == "click" and following is not None and following["app"] != app["app"]:
            size = step.pop("size", None) or (0, 0)
            px, py = step["x"] * size[0], step["y"] * size[1]
            if not (app["x"] <= px <= app["x"] + app["width"] and app["y"] <= py <= app["y"] + app["height"]):
                continue                                      # a click on the panel that brought up the next app
        if app is None or app.get("shell"):
            if following is not None or step["type"] in ("key", "keys"):
                continue
        elif app["app"] != shown:
            out.append({"type": "app", "app": app["app"], "title": app.get("title") or "", "game": bool(app.get("game")), "t": t})
            shown = app["app"]
        size = step.pop("size", None)
        if app and app.get("width") and size and step["type"] in ("click", "scroll"):
            step["in_window"] = [round((step["x"] * size[0] - app["x"]) / app["width"], 4),
                                 round((step["y"] * size[1] - app["y"]) / app["height"], 4)]
        out.append(step)
    for a in apps:                                            # opened at the end, without doing anything in it
        if not a.get("shell") and a["app"] != shown and float(a["t"]) > (steps[-1]["t"] if steps else 0):
            out.append({"type": "app", "app": a["app"], "title": a.get("title") or "", "game": bool(a.get("game")), "t": a["t"]})
            shown = a["app"]
    return out


def compile_session(folder: str, session: dict) -> dict:
    """Recording -> replayable steps."""
    ptt = _ptt_codes()
    screens = session.get("screens") or []
    steps: list[dict] = []
    held: set[str] = set()
    for item in session.get("inputs") or []:
        kind, code, t = item.get("kind"), str(item.get("code") or ""), float(item.get("t") or 0)
        if code in ptt:
            continue
        if kind == "click":
            cursor = item.get("cursor") or {}
            if not (cursor.get("width") and cursor.get("height")):
                continue
            steps.append({"type": "click", "x": round(cursor["x"] / cursor["width"], 4), "y": round(cursor["y"] / cursor["height"], 4),
                          "t": t, "button": _BUTTONS.get(code, "left"), "anchor": "", "size": [cursor["width"], cursor["height"]]})
        elif kind == "secret":
            steps.append({"type": "secret", "t": t})
        elif kind == "key":
            if code in _MODIFIERS:
                (held.add if item.get("down") else held.discard)(_MODIFIERS[code])
                continue
            if not item.get("down"):
                continue
            if code in _PAD:
                steps.append({"type": "pad", "button": _PAD[code], "t": t})
            elif code.startswith("KEY_"):
                steps.append({"type": "key", "key": "+".join(sorted(held) + [code[4:].lower()]), "t": t})
        elif kind == "axis" and code in ("ABS_HAT0X", "ABS_HAT0Y"):
            value = int(item.get("value") or 0)
            if value:
                button = {("ABS_HAT0X", -1): "dleft", ("ABS_HAT0X", 1): "dright",
                          ("ABS_HAT0Y", -1): "dup", ("ABS_HAT0Y", 1): "ddown"}.get((code, max(-1, min(1, value))))
                if button:
                    steps.append({"type": "pad", "button": button, "t": t})
        elif kind == "move" and item.get("wheel"):
            last_click = next((s for s in reversed(steps) if s["type"] == "click"), None)
            if last_click:
                steps.append({"type": "scroll", "x": last_click["x"], "y": last_click["y"], "size": last_click["size"],
                              "amount": int(item["wheel"]), "t": t})
    shots = _Shots(folder, screens)
    clicks = [s for s in steps if s["type"] == "click"]
    for step, following in zip(clicks, [*clicks[1:], None]):
        _control(shots, screens, step, following["t"] if following else float("inf"))
    steps = _with_apps(steps, session.get("apps") or [])
    for step in steps:
        step.pop("size", None)
    routes = [r for r in session.get("routes") or [] if r.get("route") not in _IGNORE_ROUTES]
    final_route = routes[-1]["route"] if routes else ""
    if final_route and not any(s["type"] == "click" for s in steps):
        # Game Mode: controller navigation is invisible to evdev, but where it ended is known.
        steps = [{"type": "route", "route": final_route, "t": 0.0}]
    return {"version": VERSION, "steps": steps, "final_route": final_route,
            "session": session.get("start", {}).get("session") or ""}


def _app_name(step: dict) -> str:
    return (step.get("app") or "").split(".")[-1].replace("-", " ").replace("_", " ").strip().capitalize() or "the app"


def describe(macro: dict) -> list[str]:
    """What the user did, one line per action, for the panel. Typed text is not repeated, only that there was some."""
    out: list[str] = []
    typed = 0
    for step in [*(macro.get("steps") or []), {"type": "end"}]:
        kind = step["type"]
        if kind == "key" and len(step["key"]) == 1 or kind == "key" and step["key"] == "space":
            typed += 1
            continue
        if typed:
            out.append(f"Typed {typed} character{'s' if typed > 1 else ''}")
            typed = 0
        name = step.get("anchor") or "a spot on the screen"
        if kind == "app":
            out.append(f"Went to {_app_name(step)}")
        elif kind == "click" and "want" in step:
            want = step["want"]
            out.append(f"Set {name} to {'on' if want is True else 'off' if want is False else want}")
        elif kind == "click":
            out.append(f"{'Right-clicked' if step.get('button') == 'right' else 'Clicked'} {name}")
        elif kind == "scroll":
            if not out or out[-1] != "Scrolled":
                out.append("Scrolled")
        elif kind in ("key", "pad"):
            out.append(f"Pressed {step.get('key') or step.get('button')}")
        elif kind == "route":
            out.append(f"Went to Steam page {step['route']}")
        elif kind == "secret":
            out.append("Typed a password (not recorded)")
    return out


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


def _look():
    from voicepilot.skills.agent import Observation

    return Observation()


def _locate(step: dict, obs) -> tuple[float, float] | None:
    """Where the control is now: by its name, nearest to where it was; anywhere on the screen if it moved."""
    from voicepilot.perceive import controls as see, ocr

    name = see.norm(step["anchor"])
    x, y = _place(step)
    named = [c for c in obs.usable if see.norm(c.name) == name]
    if named:
        best = min(named, key=lambda c: abs(c.x - x) + abs(c.y - y))
        return best.x, best.y
    found = ocr.find(obs.words, step["anchor"], near=(x, y), cutoff=0.8)
    return (found.cx, found.cy) if found else None


def _place(step: dict) -> tuple[float, float]:
    """The recorded spot, moved along with its window."""
    if step.get("in_window"):
        try:
            from voicepilot.integrations import input_tools, ui

            window, (width, height) = input_tools.focused_window() or {}, ui._logical_size()
            if window.get("width") and width:
                return ((window["x"] + step["in_window"][0] * window["width"]) / width,
                        (window["y"] + step["in_window"][1] * window["height"]) / height)
        except Exception:  # noqa: BLE001 - the recorded place still is the best guess
            log.info("macro: the window's place is unknown")
    return step["x"], step["y"]


def replay(entry: dict) -> tuple[bool, str]:
    from voicepilot.control.uinput import devices
    from voicepilot.skills import agent, games

    token = current_token()
    progress = current_progress()
    macro = ensure_compiled(entry)
    steps = macro.get("steps") or []
    name = entry.get("command") or "the learned command"
    if not steps:
        # Nothing replayable was recorded: hand the goal and its end state to the screen agent.
        hint = f"The user showed this once; it ended on Steam page {macro['final_route']}." if macro.get("final_route") else ""
        running = games.running()
        return agent.run(name, running[0] if running else None, hints=hint)
    devices.hold_pad()
    try:
        return _replay_steps(entry, steps, name, token, progress)
    finally:
        devices.release_pad()


# Taught or not: these are never pressed for the user.
_NEVER = re.compile(r"\b(buy|purchase|pay|checkout|place order|add to cart|sign out|log ?out|delete account|change account)\b", re.I)


def _replay_steps(entry, steps, name, token, progress) -> tuple[bool, str]:
    from voicepilot.control.uinput import devices
    from voicepilot.skills import steamui

    previous_t = None
    lines = {}
    for index, step in enumerate(steps, 1):
        token.check()
        if previous_t is not None:
            token.sleep(max(MIN_GAP_S, min(MAX_GAP_S, float(step.get("t", 0)) - previous_t)))
        previous_t = float(step.get("t", 0))
        kind = step["type"]
        lines[index] = (describe({"steps": [step]}) or ["this step"])[0]
        if progress is not None:
            progress.step(index, len(steps), lines[index])
        problem = ""
        if kind == "app":
            problem = _bring_up(step, token)
        elif kind == "route":
            if not steamui.navigate(step["route"]):
                problem = "Steam's interface did not respond"
            else:
                token.sleep(0.4)
                if steamui.current_route() != step["route"]:
                    log.info("macro: route %s did not open", step["route"])
        elif kind == "click":
            problem = _click(step, token)
        elif kind == "secret":
            problem = "a password belongs there, and I never store or type one"
        elif kind == "key":
            devices.key(step["key"])
        elif kind == "pad":
            devices.pad_button(step["button"])
        elif kind == "scroll":
            devices.scroll(*_place(step), int(step.get("amount") or -1))
        if problem:
            log.info("macro: %r stopped at step %d: %s", name, index, problem)
            return False, f"I stopped at step {index} of {len(steps)} ({lines[index]}): {problem}."
    return True, f"Done: {name}."


def _bring_up(step: dict, token) -> str:
    """The app in front, started if it isn't running; "" when it is there."""
    from voicepilot.skills import desktop, games, watch

    def there() -> bool:
        try:
            return (watch._front() or {}).get("app") == step["app"]
        except Exception:  # noqa: BLE001
            return False
    if there():
        return ""
    if step.get("game") or step["app"] == "steam" and not any(w.get("cls") == "steam" for w in _windows()):
        if step.get("game"):
            from voicepilot.skills import common

            found = common.resolve_game(step["app"])
            if not found:
                return f"{step['app']} isn't installed"
            games.launch(found["appid"])
        else:
            desktop.open_app("Steam")
    elif any(w.get("cls") == step["app"] for w in _windows()):
        desktop.focus_app(step["app"])
    else:
        ok, message = desktop.open_app(step["app"])
        if not ok:
            ok, message = desktop.open_app(_app_name(step))
        if not ok:
            return message.rstrip(".")
    waited = 0.0
    while not there():
        if waited >= APP_WAIT_S:
            return f"{_app_name(step)} didn't come to the front"
        token.sleep(0.4)
        waited += 0.4
    token.sleep(0.5)
    return ""


def _windows() -> list[dict]:
    from voicepilot.skills import desktop

    try:
        return desktop.list_windows()
    except Exception:  # noqa: BLE001 - Game Mode has none
        return []


def _click(step: dict, token) -> str:
    """Do what the click did: a switch gets the state it had afterwards, everything else is pressed and must answer the way
    it did in the recording. "" when that worked."""
    from voicepilot.control.uinput import devices
    from voicepilot.perceive import controls as see
    from voicepilot.perceive import fresh
    from voicepilot.skills import operate

    name = step.get("anchor") or ""
    if _NEVER.search(name):
        return "I don't buy things or change accounts"
    if not name:                                             # a drawing without a name: only its place is known
        devices.click(*_place(step), button=step.get("button") or "left")
        return ""
    obs, where, waited = _look(), None, 0.0
    while True:                                              # the page may still be loading
        where = _locate(step, obs)
        if where is not None or waited >= EXPECT_WAIT_S:
            break
        token.sleep(0.6)
        waited += 0.6
        obs = _look()
    if "want" in step:
        now = next((c for c in obs.usable if see.norm(c.name) == see.norm(name) and c.kind == step.get("kind")), None)
        if now is not None:
            _obs, right = operate.set_control(obs, now, step["want"])
            return "" if right is not False else f"“{name}” didn't change"
    if where is None:
        want = step.get("want")
        goal = f'set "{name}" to {"on" if want is True else "off" if want is False else want}' if "want" in step else f'open "{name}"'
        done = operate.run(goal)
        return "" if done and done[0] else f"I can't find “{name}” on the screen"
    for _attempt in range(2):
        obs, where = fresh.aim(obs, where, _look, lambda new: _locate(step, new))
        if where is None:
            return f"“{name}” is gone from the screen"
        devices.click(*where, button=step.get("button") or "left")
        token.sleep(MIN_GAP_S)
        if not step.get("expect") or _appeared(step["expect"], obs, token):
            return ""
        obs = _look()
        where = _locate(step, obs) or where
    return f"“{name}” didn't open what it did when you showed me"


def _appeared(expect: list[str], before, token) -> bool:
    """Something the recording showed after this click is on the screen, or at least the screen changed a lot."""
    from voicepilot.perceive import ocr

    waited = 0.0
    while True:
        now = _look()
        if any(ocr.find(now.words, text, cutoff=0.85) for text in expect):
            return True
        if waited >= EXPECT_WAIT_S / 2:
            return False
        token.sleep(0.5)
        waited += 0.5
