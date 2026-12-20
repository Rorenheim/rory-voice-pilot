"""Screen agent: screenshot -> look -> one click or key, until the goal is done."""

import json
import logging
import os
import re
import threading
import time

from voicepilot.core import config, events, llm
from voicepilot.skills import games
from voicepilot.perceive import screen
from voicepilot.control.uinput import devices

log = logging.getLogger("voicepilot")

STEP_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": [
            "click", "double_click", "right_click", "move", "drag",
            "key", "type", "scroll", "pad", "stick", "wait", "done", "fail",
        ]},
        "x": {"type": "integer"},
        "y": {"type": "integer"},
        "x2": {"type": "integer"},
        "y2": {"type": "integer"},
        "key": {"type": "string"},
        "text": {"type": "string"},
        "amount": {"type": "integer"},
        "target": {"type": "string"},
        "scene": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["action", "x", "y", "x2", "y2", "key", "text", "amount", "target", "scene", "reason"],
}

PROMPT = """Operate the screen to finish one step. Reply with JSON only.
Goal: {goal}
Game: {game}
Session: {session}
{hints}
If the control is visible, click it. Prefer click, key, or pad over wait.
click/right_click: x,y in 0-1000 image coords. target = visible label.
key: esc, enter, down, tab, back. pad: a, b, start, dup, ddown.
done: this step is finished. fail: impossible.
If gameplay is showing, press esc first.
Never choose Quit, Exit, New Game, Load, Delete, Uninstall, or Shut Down.
Unused fields stay "" or 0. scene and reason = a few words."""

_FORBIDDEN = re.compile(
    r"\b(quit|exit( game| to desktop| to main)?|main menu|new game|load game|delete|uninstall|"
    r"overwrite|power off|shut ?down|reboot)\b",
    re.I,
)
_FALLBACKS = ("esc", "shift+tab", "back")


def _hints_path(appid: str) -> str:
    return os.path.join(config.HINTS_DIR, f"{re.sub(r'[^0-9A-Za-z_-]', '', appid) or 'unknown'}.json")


def _load_hints(appid: str) -> list[dict]:
    try:
        with open(_hints_path(appid), "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("routes", []) if isinstance(data, dict) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_hint(appid: str, goal: str, route: list[str]) -> None:
    if not route:
        return
    routes = [r for r in _load_hints(appid) if r.get("goal") != goal]
    routes.append({"goal": goal, "route": route, "time": int(time.time())})
    os.makedirs(config.HINTS_DIR, exist_ok=True)
    with open(_hints_path(appid), "w", encoding="utf-8") as handle:
        json.dump({"routes": routes[-10:]}, handle, indent=2)


def _hint_text(appid: str) -> str:
    routes = _load_hints(appid)
    if not routes:
        return ""
    lines = [f'- "{r["goal"]}": ' + " -> ".join(r["route"]) for r in routes[-5:]]
    return "Routes that worked before in this game (menus may look different now):\n" + "\n".join(lines)


def _describe(step: dict) -> str:
    action = str(step.get("action") or "unknown")
    if action in ("click", "double_click", "right_click", "move"):
        return f'{action} "{step.get("target") or "?"}" at ({step["x"]},{step["y"]})'
    if action == "drag":
        return f'drag ({step["x"]},{step["y"]}) -> ({step.get("x2")},{step.get("y2")})'
    if action == "key":
        return f'key {step.get("key")}'
    if action == "pad":
        return f'pad {step.get("key")}'
    if action == "stick":
        return f'stick {step.get("key")} ({step["x"]},{step["y"]})'
    if action == "type":
        return f'type "{step.get("text")}"'
    if action == "scroll":
        return f'scroll {step.get("amount")}'
    return action


def run(goal: str, game: dict | None, use_gpu: bool, cancel: threading.Event,
        pause_first: bool = False, demo_images: list[str] | None = None,
        demo_how: str = "") -> tuple[bool, str]:
    cfg = config.load()
    model = cfg["vision_model"]
    appid = (game or {}).get("appid", "screen")
    hints = _hint_text(appid)
    if demo_how:
        extra = "The user already did this by hand. Follow the same path:\n" + demo_how
        hints = f"{hints}\n{extra}".strip() if hints else extra
    system = PROMPT.format(
        goal=goal,
        game=(game or {}).get("name", "none"),
        session=screen.session(),
        hints=hints,
    )
    history: list[str] = []
    route: list[str] = []
    seen: dict[str, int] = {}
    fallback_at = 0
    last_digest = ""
    empty_looks = 0
    max_steps = max(1, min(8, int(cfg.get("vision_max_steps") or 8)))
    try:
        llm.unload(llm.action_model())
        stronger = str(cfg.get("llm_fallback_model") or "").strip()
        if stronger:
            llm.unload(stronger)
        if pause_first:
            devices.key("esc")
            history.append("key esc -> opened a menu if gameplay was showing")
            time.sleep(0.8)
        for step_no in range(1, max_steps + 1):
            if cancel.is_set():
                return False, "Stopped."
            image, digest = screen.grab()
            seen[digest] = seen.get(digest, 0) + 1
            if last_digest and digest == last_digest and fallback_at < len(_FALLBACKS):
                key = _FALLBACKS[fallback_at]
                fallback_at += 1
                devices.key(key)
                history.append(f"key {key} -> screen did not change, trying another path")
                events.emit("step", f"{step_no}: key {key}", reason="Screen did not change.")
                time.sleep(0.9)
                last_digest = ""
                continue
            if seen[digest] >= 4:
                return False, "The screen stopped changing; giving up."
            last_digest = digest
            recent = "\n".join(history[-5:]) or "(none yet)"
            look = "Look at the screen, describe it, then take the next useful action." if step_no == 1 else "Take the next useful action now."
            images = [image]
            if step_no == 1 and demo_images:
                images = list(demo_images[:2]) + [image]
                look = "The first images are the user's demonstration (start, then end). The last image is the screen now. " + look
            try:
                step = llm.chat(
                    model,
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": f"Step {step_no}. Last steps:\n{recent}\n{look} JSON only.",
                         "images": images},
                    ],
                    STEP_SCHEMA,
                    use_gpu,
                    timeout=60,
                    keep_alive="2m",  # stays loaded between steps; unloaded in finally
                    num_ctx=4096,
                    num_predict=768,
                    attempts=2,
                )
            except Exception:
                log.exception("vision look failed")
                step = {}
            if cancel.is_set():
                return False, "Stopped."
            action = str(step.get("action") or "").strip()
            if not action:
                empty_looks += 1
                history.append("model returned no action; looking again")
                events.emit("working", "Looking at the screen again…")
                if empty_looks >= 2:
                    return False, "The vision model gave no answer."
                continue
            empty_looks = 0
            for key in ("x", "y", "x2", "y2", "amount"):
                try:
                    step[key] = int(step.get(key) or 0)
                except (TypeError, ValueError):
                    step[key] = 0
            scene = str(step.get("scene") or "").strip()
            if scene:
                events.emit("working", scene)
            label = _describe(step)
            if action == "unknown":
                history.append("model returned no action; looking again")
                continue
            events.emit("step", f"{step_no}: {label}", reason=str(step.get("reason") or ""))
            if action == "done":
                _save_hint(appid, goal, route)
                return True, step.get("reason") or scene or "Done."
            if action == "fail":
                if fallback_at < len(_FALLBACKS):
                    key = _FALLBACKS[fallback_at]
                    fallback_at += 1
                    devices.key(key)
                    history.append(f"fail -> key {key}")
                    time.sleep(0.8)
                    continue
                return False, step.get("reason") or "Could not do that."
            if action in ("click", "double_click", "right_click") and _FORBIDDEN.search(f'{step.get("target")} {step.get("reason")}'):
                history.append(f"{label} -> BLOCKED: that button is not allowed, find another way")
                continue
            fx, fy = step["x"] / 1000.0, step["y"] / 1000.0
            if action == "click":
                devices.click(fx, fy)
                route.append(str(step.get("target") or label))
            elif action == "double_click":
                devices.click(fx, fy)
                time.sleep(0.08)
                devices.click(fx, fy)
                route.append(str(step.get("target") or label))
            elif action == "right_click":
                devices.right_click(fx, fy)
                route.append(str(step.get("target") or label))
            elif action == "move":
                devices.move(fx, fy)
            elif action == "drag":
                devices.drag(fx, fy, step["x2"] / 1000.0, step["y2"] / 1000.0)
                route.append(str(step.get("target") or label))
            elif action == "pad":
                hold = (step["amount"] / 1000.0) if step["amount"] > 0 else 0.12
                if not devices.pad_button(str(step.get("key") or ""), hold=hold):
                    history.append(f"{label} -> unknown controller button")
                    continue
                route.append(f'pad {step.get("key")}')
            elif action == "stick":
                hold = (step["amount"] / 1000.0) if step["amount"] > 0 else 0.25
                if not devices.pad_stick(str(step.get("key") or "left"), step["x"] / 1000.0, step["y"] / 1000.0, hold=hold):
                    history.append(f"{label} -> unknown stick")
                    continue
                route.append(label)
            elif action == "key":
                if not devices.key(str(step.get("key") or "")):
                    history.append(f"{label} -> unknown key name")
                    continue
                route.append(f'[{step.get("key")}]')
            elif action == "type":
                devices.type_text(str(step.get("text") or ""))
            elif action == "scroll":
                devices.scroll(fx or 0.5, fy or 0.5, max(-10, min(10, step["amount"] or -3)))
            history.append(label)
            time.sleep(0.9 if action != "wait" else 1.5)  # let the menu animate
        return False, "Ran out of steps."
    finally:
        llm.unload(model)
        llm.unload(config.load().get("llm_model") or "")
        stronger = str(config.load().get("llm_fallback_model") or "").strip()
        if stronger:
            llm.unload(stronger)
