"""Screen explorer: works out on screen how to do something that has no ready-made skill.

Each turn it observes, decides one action, acts, and checks the result:
  observe  screenshot -> OCR (numbered text items with positions), the open windows and which
           one is focused, the Steam page if Big Picture is up. On the desktop (GPU free, no game)
           the screenshot itself also goes to the vision model, so icons and layout are visible.
           In a game the warm 4B text model decides from the text, and the vision model is called
           for a single turn only when text isn't enough (icon menus, nothing changing).
  act      click a text item or (when seeing) a point, keys and shortcuts (ctrl+l, alt+tab),
           controller buttons, typing, scrolling, opening an app or a URL.
  explore  when stuck or about to give up, it searches the web for how-to steps once and keeps
           going with them; an unchanged screen is reported back so it tries another path.
It stops on done, on a fail after it already looked things up, or after max steps.
"""

from __future__ import annotations

import base64
import io
import logging
import os

from voicepilot.core import config, llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token
from voicepilot.control.uinput import devices
from voicepilot.perceive import ocr, screen

log = logging.getLogger("voicepilot")

MAX_STEPS = 20
SETTLE_S = 0.7            # menus animate and apps start after an action
STUCK_LOOK = 2            # unchanged screens before a vision look (text mode)
STUCK_STOP = 5            # unchanged screens in a row before giving up

ACTIONS = ["click", "double_click", "right_click", "scroll", "key", "pad", "type", "open_app", "open_url",
           "search_web", "wait", "look", "done", "fail"]
SCHEMA = {
    "type": "object",
    "properties": {
        "note": {"type": "string"},
        "action": {"type": "string", "enum": ACTIONS},
        "id": {"type": "integer"},
        "x": {"type": "integer"},
        "y": {"type": "integer"},
        "key": {"type": "string"},
        "text": {"type": "string"},
    },
    "required": ["note", "action", "id", "x", "y", "key", "text"],
}

SYSTEM = """You operate a Linux gaming PC (KDE desktop, Steam, games) for the user, one action per reply.
You get the user's whole request, the part to do now, what was done so far, the open windows,
and the text on the screen as numbered items "[n] label @ (x, y)" (0..1, left/top to right/bottom).
Work it out like a person would: look at what is on screen, pick the control that moves you
closer, then check the result next turn. If something did not work, try a different way
(another control, a keyboard shortcut, the app's menu, search inside the app) instead of repeating it.
Actions (JSON, one per reply):
- click / double_click / right_click: locate the control in the screenshot and give x, y in 0..1000
  (id -1); or use an item "id" from the text list when it names the control exactly.
- scroll: "text" = up or down, over item "id" (or the screen centre with id -1).
- key: "key" = a key or shortcut: enter, esc, tab, up, down, left, right, pageup, pagedown, backspace,
  ctrl+l (browser address bar), ctrl+t (new tab), ctrl+f (find), alt+tab, alt+f4 is NOT allowed.
- pad: controller button "key" = a, b, x, y, start, select, lb, rb, dup, ddown, dleft, dright;
  "text" = how many presses (e.g. "4" to move down 4 rows or a slider 4 notches). In Steam Game Mode
  and console-style menus prefer pad: dpad to move, a to select, b to go back, lb/rb to switch tabs,
  dleft/dright to change a value or slider.
- type: "text" into the focused field (click the field first). Press key enter next if needed.
- open_app: "text" = an installed app to start (Firefox, Discord, Dolphin, System Settings...).
- open_url: "text" = a website or URL to open in the browser.
- search_web: "text" = what to look up when you don't know where a setting or button is.
- wait: something is loading. look: you need to see the picture (icons, no readable text).
- done: the request part is visibly finished. fail: impossible here (say why in note).
"note" = at most 10 words: what you see and why this action.
Never click Quit, Exit, Delete, Uninstall, Shut Down, Reset, Sign out, Buy or Purchase, and never
type passwords. Unused fields: id -1, x -1, y -1, key "", text ""."""

POINT = ""

_FORBIDDEN = {"quit", "exit", "exit game", "exit to desktop", "delete", "uninstall", "new game", "load game",
              "shut down", "shutdown", "power off", "reboot", "restart", "reset", "reset to default",
              "overwrite", "sign out", "log out", "logout", "buy", "purchase", "add to cart", "delete account"}
_BAD_KEYS = {"alt+f4", "ctrl+alt+delete", "ctrl+alt+del", "ctrl+q", "ctrl+w", "super+l"}


def _short(note: str) -> str:
    """First sentence of the model's note, for the HUD and the log."""
    first = note.split(". ")[0].strip().rstrip(".")
    return (first[:90] + "…") if len(first) > 90 else first


def _forbidden(label: str) -> bool:
    words = " ".join(label.lower().split()).strip(" .:")
    return words in _FORBIDDEN or any(words.startswith(f + " ") for f in ("quit", "delete", "uninstall", "buy"))


# ---- observing -------------------------------------------------------------------------
class Observation:
    def __init__(self):
        from PIL import Image

        path = os.path.join(config.RUNTIME_DIR, "rory-agent.png")
        screen.save(path)
        with Image.open(path) as img:
            img.load()
            self.image = img.convert("RGB")
        try:
            os.remove(path)
        except OSError:
            pass
        self.digest = bytes(b // 16 for b in self.image.resize((32, 18)).convert("L").tobytes()).hex()
        self.words = ocr.read(self.image) if ocr.available() else []
        self.windows = _windows()
        self.steam_page = _steam_page()

    def png_b64(self, width: int = 1280) -> str:
        image = self.image
        if image.width > width:
            image = image.resize((width, int(image.height * width / image.width)))
        buffer = io.BytesIO()
        image.save(buffer, "PNG", optimize=False)
        return base64.b64encode(buffer.getvalue()).decode("ascii")


def _windows() -> str:
    if screen.session() == "gamescope":
        return ""
    try:
        from voicepilot.skills import desktop

        rows = []
        for w in desktop.list_windows()[:12]:
            mark = "* " if w.get("active") else "  "
            rows.append(f"{mark}{w.get('caption') or w.get('cls')}{' (minimized)' if w.get('minimized') else ''}")
        return "\n".join(rows)
    except Exception:  # noqa: BLE001 - context only
        return ""


def _steam_page() -> str:
    try:
        from voicepilot.skills import steamui

        return steamui.current_route(timeout=0.6) or ""
    except Exception:  # noqa: BLE001
        return ""


# ---- deciding --------------------------------------------------------------------------
def _decide(obs: Observation, prompt: str, see: bool, use_gpu: bool) -> dict:
    system = SYSTEM.format(point=POINT if see else "")
    message = {"role": "user", "content": prompt}
    if see:
        message["images"] = [obs.png_b64()]
        model = llm.agent_model()
        kwargs = dict(keep_alive="2m", num_ctx=8192, num_predict=220)
    else:
        model = llm.action_model()
        kwargs = dict(num_ctx=llm.TEXT_CTX, num_predict=120)
    try:
        return llm.chat(model, [{"role": "system", "content": system}, message], SCHEMA, use_gpu,
                        timeout=90, attempts=2, **kwargs) or {}
    except Exception:  # noqa: BLE001
        log.exception("agent: model call failed")
        return {}


def _vision_ok(use_gpu: bool) -> bool:
    return bool(llm.agent_model()) and config.load().get("agent_vision", True) is not False


# ---- the loop --------------------------------------------------------------------------
def run(goal: str, game: dict | None, use_gpu: bool, pause_first: bool = False, hints: str = "",
        request: str = "", done: list[str] | None = None, researched: bool = False) -> tuple[bool, str]:
    """Reach goal on screen. request = the user's whole request; done = earlier steps of it."""
    see_always = _vision_ok(use_gpu)                 # always look at the screenshot (locate visually)
    in_game = not use_gpu
    if in_game and config.load().get("vision_gpu_in_game", True):
        use_gpu = True                               # the game sits in a menu; model unloads after
    web_notes: list[str] = []
    if not researched and not hints:
        import threading

        def _lookup():
            from voicepilot.skills import research as how
            try:
                found = how.how_to(request or goal)
            except Exception:  # noqa: BLE001
                return
            if found.get("steps"):
                web_notes.append("How-to from the web (menus may differ):\n"
                                 + "\n".join(f"- {s}" for s in found["steps"]))

        threading.Thread(target=_lookup, daemon=True, name="agent-howto").start()
        researched = True
    try:
        return _loop(goal, game, use_gpu, pause_first, hints, request, done, researched, see_always, web_notes)
    finally:
        if in_game:
            llm.unload(llm.agent_model())            # give VRAM back to the game


def _loop(goal, game, use_gpu, pause_first, hints, request, done, researched, see_always, web_notes):
    from voicepilot.skills import vision

    token = current_token()
    progress = current_progress()
    appid = (game or {}).get("appid", "screen")
    max_steps = int(config.load().get("agent_max_steps") or MAX_STEPS)
    notes = [n for n in (vision._hint_text(appid), hints) if n]
    history: list[str] = [f"(earlier) {d}" for d in (done or [])]
    route: list[str] = []
    unchanged = 0
    last_digest = ""
    look_next = False
    give_ups = 0

    def show(detail: str, stage: str = "acting") -> None:
        if progress is not None:
            progress.stage(stage, detail)

    if pause_first:
        devices.key("esc")
        history.append("key esc (open the menu)")
        token.sleep(0.8)

    def research(topic: str) -> None:
        nonlocal researched
        from voicepilot.skills import research as how

        researched = True
        show("Looking up how to do that…", "thinking")
        try:
            found = how.how_to(topic)
        except Exception:  # noqa: BLE001
            log.exception("agent: research failed")
            found = {"steps": []}
        token.check()
        if found.get("steps"):
            notes.append("How-to from the web (menus may differ):\n" + "\n".join(f"- {s}" for s in found["steps"]))
            history.append(f"search_web \"{topic}\" -> found {len(found['steps'])} steps (see notes)")
        else:
            history.append(f"search_web \"{topic}\" -> nothing useful; explore the menus instead")

    for step_no in range(1, max_steps + 1):
        token.check()
        show("Looking at the screen…", "looking")
        obs = Observation()
        token.check()
        changed = obs.digest != last_digest
        unchanged = 0 if changed or not last_digest else unchanged + 1
        last_digest = obs.digest
        if unchanged >= STUCK_STOP:
            return False, "I kept trying but the screen stopped changing."
        if unchanged >= STUCK_LOOK and not see_always:
            look_next = True
        if len(obs.words) < 2 and not see_always:
            look_next = True
        see = (see_always or look_next) and _vision_ok(use_gpu)
        look_next = False

        recent = "\n".join(history[-10:]) or "(nothing yet)"
        parts = [f"User's request: {request or goal}"]
        if request and request.strip() != goal.strip():
            parts.append(f"Do now: {goal}")
        parts += [f"Session: {screen.session()}" + (f"; game: {game.get('name')}" if game else "")]
        if obs.windows:
            parts.append("Open windows (* = focused):\n" + obs.windows)
        if obs.steam_page:
            parts.append(f"Steam Big Picture page: {obs.steam_page}")
        while web_notes:
            notes.append(web_notes.pop(0))
        if notes:
            parts.append("Notes:\n" + "\n".join(notes))
        parts.append(f"Done so far:\n{recent}")
        if last_digest and not changed and history:
            parts.append("WARNING: the screen did not change after the last action. Try something different.")
        parts.append("Screen text:\n" + (ocr.listing(obs.words) or "(no readable text)"))
        parts.append("Next action as JSON.")
        show("Deciding…" if not see else "Looking closely…", "looking" if see else "thinking")
        step = _decide(obs, "\n".join(parts), see, use_gpu)
        token.check()

        action = str(step.get("action") or "")
        note = str(step.get("note") or "").strip()[:120]
        try:
            index = int(step.get("id", -1))
        except (TypeError, ValueError):
            index = -1
        word = obs.words[index] if 0 <= index < len(obs.words) else None
        log.info("agent %d%s: %s id=%s (%s) xy=%s,%s key=%r text=%r | %s", step_no, " [see]" if see else "",
                 action, index, word.text if word else "-", step.get("x"), step.get("y"), step.get("key"),
                 step.get("text"), note)
        point = None
        if word is not None:
            point = (word.cx, word.cy)
        elif see:
            try:
                x, y = int(step.get("x", -1)), int(step.get("y", -1))
                if 0 <= x <= 1000 and 0 <= y <= 1000:
                    point = (x / 1000.0, y / 1000.0)
            except (TypeError, ValueError):
                pass

        if not action:
            history.append("no answer; look again")
            look_next = True
            continue
        if action == "done":
            vision._save_hint(appid, goal, route)
            return True, _short(note) or "Done."
        if action == "fail":
            give_ups += 1
            if not researched:
                history.append(f"wanted to give up ({note}); looked it up instead")
                research(goal)
                continue
            if give_ups < 2 and not see and _vision_ok(use_gpu):
                history.append(f"wanted to give up ({note}); looking at the picture first")
                look_next = True
                continue
            return False, note or "I couldn't find a way to do that."
        if action == "search_web":
            if researched and give_ups == 0 and len([h for h in history if h.startswith("search_web")]) >= 2:
                history.append("search_web -> already searched twice; use the notes and the screen")
                continue
            research(str(step.get("text") or goal))
            continue
        if action == "look":
            look_next = True
            history.append("look -> next turn shows the screenshot")
            continue
        if action == "wait":
            show("Waiting for it to load…")
            history.append("wait")
            token.sleep(1.5)
            continue

        if action in ("click", "double_click", "right_click"):
            if point is None:
                history.append(f"{action} id {index} -> no such item; use a listed number"
                               + (" or x,y" if see else ""))
                continue
            label = word.text if word else (note or f"point {point[0]:.2f},{point[1]:.2f}")
            if _forbidden(label):
                history.append(f'{action} "{label}" -> BLOCKED, not allowed')
                continue
            show(f"Clicking “{label}”")
            if action == "double_click":
                devices.click(*point)
                token.sleep(0.08)
                devices.click(*point)
            else:
                devices.click(*point, button="right" if action == "right_click" else "left")
            history.append(f'{action} "{label}"' + (f" ({note})" if note else ""))
            route.append(label)
        elif action == "scroll":
            down = str(step.get("text") or "down").lower() != "up"
            where = point or (0.5, 0.5)
            show(f"Scrolling {'down' if down else 'up'}")
            devices.scroll(*where, -4 if down else 4)
            history.append(f"scroll {'down' if down else 'up'}")
        elif action == "key":
            key = str(step.get("key") or "").lower().replace(" ", "")
            if key in _BAD_KEYS:
                history.append(f"key {key} -> BLOCKED, not allowed")
                continue
            show(f"Pressing {key}")
            if not devices.key(key):
                history.append(f"key {key} -> unknown key")
                continue
            history.append(f"key {key}" + (f" ({note})" if note else ""))
            route.append(f"[{key}]")
        elif action == "pad":
            button = str(step.get("key") or "")
            try:
                times = max(1, min(20, int(str(step.get("text") or "1").strip() or 1)))
            except ValueError:
                times = 1
            show(f"Pressing {button} on the controller" + (f" ×{times}" if times > 1 else ""))
            if not devices.pad_button(button):
                history.append(f"pad {button} -> unknown button")
                continue
            for _ in range(times - 1):
                token.sleep(0.12)
                devices.pad_button(button)
            history.append(f"pad {button}" + (f" x{times}" if times > 1 else ""))
            route.append(f"pad {button}")
        elif action == "type":
            text = str(step.get("text") or "")
            if not text:
                history.append("type -> no text given")
                continue
            show("Typing…")
            devices.type_text(text)
            history.append(f'type "{text}"')
        elif action == "open_app":
            from voicepilot.skills import desktop, web

            name = str(step.get("text") or "")
            show(f"Opening {name}")
            ok, message = desktop.open_app(name)
            if not ok and web.looks_like_site(name):
                ok, message = web.open_site(name)
            history.append(f"open_app {name} -> {message}")
            token.sleep(1.5)
        elif action == "open_url":
            from voicepilot.skills import web

            target = str(step.get("text") or "")
            show(f"Opening {target}")
            ok, message = web.open_site(target)
            history.append(f"open_url {target} -> {message}")
            token.sleep(1.2)
        else:
            history.append(f"{action} -> not an action")
            continue
        token.sleep(SETTLE_S)
    return False, f"I tried {max_steps} steps without finishing."
