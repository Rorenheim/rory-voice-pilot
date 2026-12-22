"""Screen explorer: works out on screen how to do something that has no ready-made skill.

Each turn it observes, decides one action, acts, and checks the result:
  observe  screenshot -> OCR (numbered text items with positions), the open windows and which
           one is focused, the Steam page if Big Picture is up. The screenshot itself goes to the
           vision model every turn, so icons and layout are visible. Without a vision model the
           text model decides from the text alone.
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
import re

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
LAST_RUN: dict = {}       # digest + steps from the last successful screen run

ACTIONS = ["click", "double_click", "right_click", "scroll", "key", "pad", "type", "open_app", "open_url",
           "search_web", "call_tool", "wait", "look", "done", "fail"]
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
Item ids change every turn. Prefer the control whose label matches the request, not a number
from the last turn. If the named page or target is already open, reply done.
Keep the user's location hint (for example a corner of the screen) when choosing what to click.
If the prompt lists tools and Notes do not yet contain a Tool result, call_tool first.
Actions (JSON, one per reply):
- click / double_click / right_click: locate the control in the screenshot and give x, y in 0..1000
  (id -1); or use an item "id" from the text list when it names the control exactly.
- scroll: "text" = up or down, over item "id" (or the screen centre with id -1).
- key: "key" = a key or shortcut: enter, esc, tab, up, down, left, right, pageup, pagedown, backspace,
  ctrl+l (browser address bar), ctrl+t (new tab), ctrl+f (find), alt+tab, alt+f4 is NOT allowed.
- pad: controller button "key" = a, b, x, y, start, select, lb, rb, dup, ddown, dleft, dright;
  "text" = how many presses (e.g. "4" to move down 4 rows or a slider 4 notches). In Steam Game Mode
  and console-style menus the controller stays connected for this whole request: keep using pad
  for every step (dpad to move, a to select, b to go back, lb/rb to switch tabs, dleft/dright to
  change a value or slider). Do not switch to mouse after a pad step, or pad after a mouse step,
  unless the other one cannot do the action.
- type: "text" into the focused field (click the field first). Press key enter next if needed.
- open_app: "text" = an installed app to start (Firefox, Discord, Dolphin, System Settings...).
- open_url: "text" = a website or URL to open in the browser.
- search_web: "text" = what to look up when you don't know where a setting or button is.
- call_tool: look up a game or app guide before clicking. "text" = tool name
  (game_guide, find_game_action, identify_game, list_installed_games, app_guide).
  "key" = args such as "Cuphead" or "game=Deadlock goal=open settings".
  Call a tool first when a game or Discord/Telegram is involved and the notes do not already
  say where the control lives. A tool call is not a click.
- wait: something is loading. look: you need to see the picture (icons, no readable text).
- done: the request part is visibly finished. fail: impossible here (say why in note).
"note" = at most 10 words: what you see and why this action.
Never click Quit, Exit, Delete, Uninstall, Shut Down, Reset, Sign out, Buy or Purchase, and never
type passwords. Unused fields: id -1, x -1, y -1, key "", text ""."""

POINT = ""

_FORBIDDEN = {"quit", "exit", "exit game", "exit to desktop", "exit steam", "exit big picture mode",
              "delete", "uninstall", "new game", "load game", "power", "suspend", "suspend system",
              "shut down", "shutdown", "turn off system", "power off", "reboot", "restart",
              "reset", "reset to default", "overwrite", "sign out", "log out", "logout", "buy",
              "purchase", "add to cart", "delete account", "change account"}
_BAD_KEYS = {"alt+f4", "ctrl+alt+delete", "ctrl+alt+del", "ctrl+q", "ctrl+w", "super+l"}
_USELESS_STEP = re.compile(
    r"^(?:please\s+)?(?:open|launch|start|go to)\s+(?:steam|the library|library)\.?$",
    re.I,
)
_NAV_GOAL = re.compile(r"\b(open|go to|show|see|view|select)\b", re.I)
_CHANGE_GOAL = re.compile(
    r"\b(change|set|turn|enable|disable|switch|pick|choose|toggle|make|increase|decrease)\b",
    re.I,
)
_TARGET_STOP = {
    "open", "my", "the", "a", "an", "go", "to", "on", "in", "at", "of", "for", "me", "please",
    "screen", "page", "tab", "menu", "and", "then", "show", "see", "want", "wanted", "actually",
    "image", "right", "top", "corner", "it's", "its", "this", "that", "with", "from", "your",
}
_STEAM_NAV = re.compile(
    r"\b(steam|settings?|customi[sz]ation|friends|library|store|details|controller|gamepad)\b",
    re.I,
)
_HUD_TEXT = re.compile(
    r"looking at the screen|looking closely|looking up how|deciding|working it out|"
    r"opening steam|repeating the last action",
    re.I,
)


def _short(note: str) -> str:
    """First sentence of the model's note, for the HUD and the log."""
    first = note.split(". ")[0].strip().rstrip(".")
    return (first[:90] + "…") if len(first) > 90 else first


def _forbidden(label: str) -> bool:
    words = " ".join(label.lower().split()).strip(" .:")
    if words in _FORBIDDEN:
        return True
    return any(words.startswith(f + " ") for f in (
        "quit", "delete", "uninstall", "buy", "power", "suspend", "turn off", "exit steam"))


def useful_steps(steps: list[str] | None) -> list[str]:
    """Drop how-to lines that do not actually move the UI, such as a lone 'Open Steam'."""
    out = []
    for step in steps or []:
        text = str(step).strip()
        if text and not _USELESS_STEP.match(text):
            out.append(text)
    return out


def target_words(goal: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", (goal or "").lower())
    return [w for w in words if w not in _TARGET_STOP and len(w) > 2]


def action_token(action: str, label: str = "", key: str = "") -> str:
    if action in ("click", "double_click", "right_click"):
        return f"click:{(label or '').strip().lower()}"
    if action in ("key", "pad"):
        return f"{action}:{(key or '').strip().lower()}"
    return f"{action}:{(label or key or '').strip().lower()}"


def repeated_or_oscillating(recent: list[str], nxt: str) -> bool:
    """True when the next action would repeat a click/key or resume an A/B toggle."""
    if not nxt:
        return False
    if recent.count(nxt) >= 2:
        return True
    if len(recent) >= 3 and recent[-1] != recent[-2] and recent[-1] == recent[-3] and nxt == recent[-2]:
        return True
    return False


_GENERIC_TARGET = {"settings", "setting", "steam", "screen", "page"}


def _specific_targets(goal: str) -> list[str]:
    targets = target_words(goal)
    specific = [t for t in targets if t not in _GENERIC_TARGET]
    return specific or targets


def goal_reached(goal: str, *, page: str = "", listing: str = "", last_label: str = "") -> bool:
    """Navigation is done once the named target is open; changing a value is not."""
    text = goal or ""
    if re.search(r"\b(change|set|turn|enable|disable|switch|pick|choose|toggle|make|increase|decrease)\b",
                 text, re.I):
        return False
    if not _NAV_GOAL.search(text) and not re.search(r"\bdetails\b", text, re.I):
        return False
    targets = _specific_targets(text)
    if not targets:
        return False
    last = (last_label or "").strip().lower()
    if last and any(t == last or t in last.split() for t in targets):
        return True
    route = (page or "").lower()
    if route and all(t in route for t in targets):
        return True
    listing_l = (listing or "").lower()
    if listing_l and any(f"[{t}]" in listing_l for t in targets):
        return True
    return False


def word_for_click(words, index: int, note: str, goal: str):
    """Prefer the label named in the note when OCR ids have moved since the last turn."""
    word = words[index] if 0 <= index < len(words) else None
    blob = f"{note} {goal}".lower()
    named = [w for w in words if getattr(w, "text", "") and len(w.text) > 2
             and re.search(rf"\b{re.escape(w.text.lower())}\b", blob)]
    if not named:
        return word
    named.sort(key=lambda w: len(w.text), reverse=True)
    if word is None:
        return named[0] if note else None
    if word.text.lower() not in blob:
        return named[0]
    return word


# ---- observing -------------------------------------------------------------------------
_LAST_OCR: dict = {}


class Observation:
    def __init__(self):
        from PIL import Image

        path = os.path.join(config.RUNTIME_DIR, "rory-agent.png")
        screen.save(path)
        with Image.open(path) as img:
            img.load()
            self.image = screen.without_pill(img.convert("RGB"))
        try:
            os.remove(path)
        except OSError:
            pass
        self.digest = bytes(b // 16 for b in self.image.resize((32, 18)).convert("L").tobytes()).hex()
        if _LAST_OCR.get("digest") == self.digest:
            self.words = list(_LAST_OCR.get("words") or [])
        else:
            self.words = ocr.read(self.image) if ocr.available() else []
            _LAST_OCR.clear()
            _LAST_OCR.update(digest=self.digest, words=list(self.words))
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
        model = _eyes()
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


def _eyes() -> str:
    """The model that looks at the screen: the one already planning this task if it can see, so nothing is swapped."""
    from voicepilot.agent import model as planner

    current = planner.current()
    return current if llm.can_see(current) else llm.vision_model()


def _vision_ok(use_gpu: bool) -> bool:
    return bool(llm.vision_model()) and config.load().get("agent_vision", True) is not False


# ---- the loop --------------------------------------------------------------------------
def _lookup_hints(topic: str) -> tuple[str, bool]:
    """Wait for a web how-to. Empty hint if the pages only said to open Steam."""
    from voicepilot.skills import research as how

    progress = current_progress()
    if progress is not None:
        progress.stage("thinking", "Looking up how to do that…")
    try:
        found = how.how_to(topic)
    except Exception:  # noqa: BLE001
        log.exception("agent: research failed")
        found = {"steps": []}
    steps = useful_steps(found.get("steps") or [])
    if not steps:
        return "", True
    hint = "How-to from the web (menus may differ):\n" + "\n".join(f"- {s}" for s in steps)
    return hint, True


def _about_steam(request: str) -> bool:
    """"Settings" means Steam's only if Steam is named or in front; otherwise the screen decides what is meant."""
    if re.search(r"\b(steam|big picture|game mode)\b", request, re.I) or screen.session() == "gamescope":
        return True
    try:
        from voicepilot.integrations import input_tools

        return str((input_tools.focused_window() or {}).get("cls") or "").lower().startswith("steam")
    except Exception:  # noqa: BLE001
        return False


def run(goal: str, game: dict | None, use_gpu: bool, pause_first: bool = False, hints: str = "",
        request: str = "", done: list[str] | None = None, researched: bool = False) -> tuple[bool, str]:
    """Reach goal on screen. request = the user's whole request; done = earlier steps of it."""
    from voicepilot.skills import action_cache

    cached = action_cache.lookup(request or goal)
    if cached and cached.get("steps"):
        ok, message = action_cache.replay(cached)
        if ok:
            return ok, message
    blob = request or goal
    if not researched and not hints:
        hint, researched = _lookup_hints(blob)
        if hint:
            hints = hint
    try:
        from voicepilot.skills import steam_agent, steam_settings, steamdom, steamui

        steamish = steam_settings.looks_like_setting(blob) or steam_settings.match_request(blob) \
            or steamui.settings_tab(blob) or bool(_STEAM_NAV.search(blob))
        if steamish and _about_steam(blob) and steamdom.available():
            if (steam_settings.looks_like_setting(goal) or steam_settings.match_request(goal)) and re.search(
                    r"\b(change|set|turn|enable|disable|switch|pick|choose|select|toggle|asked|instead)\b",
                    goal, re.I):
                return steam_settings.change(goal, use_gpu)
            return steam_agent.run(goal, use_gpu, steps_hint=hints)
    except Exception:  # noqa: BLE001
        log.exception("agent: steam fallback failed")
    see_always = _vision_ok(use_gpu)                 # the model sees every screenshot; the text on it is a help
    in_game = not use_gpu
    if in_game and config.load().get("vision_gpu_in_game", True):
        use_gpu = True                               # the game sits in a menu; model unloads after
    web_notes: list[str] = []
    devices.hold_pad()
    try:
        return _loop(goal, game, use_gpu, pause_first, hints, request, done, researched, see_always, web_notes)
    finally:
        devices.release_pad()
        if in_game:                                  # give the memory back to the game
            llm.unload(llm.vision_model())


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
    played: list[dict] = []
    first_digest = ""
    recent_tokens: list[str] = []
    last_label = ""
    no_progress = 0
    retried_lookup = False
    rethink = False
    acted = False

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
        steps = useful_steps(found.get("steps") or [])
        if steps:
            notes.append("How-to from the web (menus may differ):\n" + "\n".join(f"- {s}" for s in steps))
            history.append(f"search_web \"{topic}\" -> found {len(steps)} steps (see notes)")
        else:
            history.append(f"search_web \"{topic}\" -> nothing useful; explore the menus instead")

    for step_no in range(1, max_steps + 1):
        token.check()
        show("Looking at the screen…", "looking")
        obs = Observation()
        token.check()
        changed = obs.digest != last_digest
        unchanged = 0 if changed or not last_digest else unchanged + 1
        if acted and not changed:
            no_progress += 1
        elif changed:
            no_progress = 0
        last_digest = obs.digest
        if not first_digest:
            first_digest = obs.digest
        if goal_reached(request or goal, page=obs.steam_page):
            vision._save_hint(appid, goal, route)
            LAST_RUN.clear()
            LAST_RUN.update(digest=first_digest, steps=played, goal=goal)
            return True, "Done."
        if unchanged >= STUCK_STOP:
            return False, "I kept trying but the screen stopped changing."
        if unchanged >= STUCK_LOOK and not see_always:
            look_next = True
        if len(obs.words) < 2 and not see_always:
            look_next = True
        visible = " ".join((w.text or "").lower() for w in obs.words)
        if any(t not in visible for t in _specific_targets(request or goal)) and not see_always:
            look_next = True
        if no_progress >= 1 and not retried_lookup:
            research(f"{request or goal}. On screen now: {(ocr.listing(obs.words) or '')[:400]}")
            retried_lookup = True
        if no_progress >= 2:
            rethink = True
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
        from voicepilot.tools import call_tool, registry as tools

        tool_help = tools.prompt_lines(request or goal, game)
        if tool_help:
            parts.append(tool_help)
        offered = {item["name"] for item in tools.tools_for(request or goal, game)}
        if offered and not any(str(n).startswith("Tool ") for n in notes):
            if "find_game_action" in offered:
                args = f"game={(game or {}).get('name') or (request or goal)} goal={request or goal}"
                result = call_tool("find_game_action", args)
                notes.append(f"Tool find_game_action:\n{result}")
                history.append("call_tool find_game_action -> got a guide")
            elif "app_guide" in offered:
                result = call_tool("app_guide", request or goal)
                notes.append(f"Tool app_guide:\n{result}")
                history.append("call_tool app_guide -> got a guide")
        while web_notes:
            notes.append(web_notes.pop(0))
        if notes:
            parts.append("Notes:\n" + "\n".join(notes))
        parts.append(f"Done so far:\n{recent}")
        if last_digest and not changed and history:
            parts.append("WARNING: the screen did not change after the last action. Try something different.")
        if rethink:
            parts.append("The last actions failed or repeated. Look at the picture and choose a different control.")
            rethink = False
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
        word = word_for_click(obs.words, index, note, request or goal)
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
            LAST_RUN.clear()
            LAST_RUN.update(digest=first_digest, steps=played, goal=goal)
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
        if action == "call_tool":
            from voicepilot.tools import call_tool

            name = str(step.get("text") or "").strip()
            args = str(step.get("key") or "").strip() or (request or goal)
            show(f"Looking up {name or 'a tool'}…", "thinking")
            result = call_tool(name, args)
            notes.append(f"Tool {name}:\n{result}")
            history.append(f"call_tool {name} {args} -> got a guide")
            continue

        pending = ""
        if action in ("click", "double_click", "right_click"):
            pending = action_token(action, (word.text if word else note) or "")
        elif action in ("key", "pad"):
            pending = action_token(action, key=str(step.get("key") or ""))
        if pending and repeated_or_oscillating(recent_tokens, pending):
            history.append(f"{pending} -> already tried; pick a different control")
            look_next = True
            no_progress += 1
            if not retried_lookup:
                research(f"{request or goal}. On screen now: {(ocr.listing(obs.words) or '')[:400]}")
                retried_lookup = True
            if no_progress >= 2:
                rethink = True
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
            if _HUD_TEXT.search(label):
                history.append(f'{action} "{label[:40]}" -> ignored the status overlay')
                look_next = True
                continue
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
            played.append({"action": action, "x": point[0], "y": point[1], "label": label})
            last_label = word.text if word else ""
            recent_tokens.append(action_token(action, last_label or label))
            acted = True
            if last_label and goal_reached(request or goal, page=obs.steam_page, last_label=last_label):
                vision._save_hint(appid, goal, route)
                LAST_RUN.clear()
                LAST_RUN.update(digest=first_digest, steps=played, goal=goal)
                return True, f"Opened {last_label}."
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
            played.append({"action": "key", "key": key})
            recent_tokens.append(action_token("key", key=key))
            acted = True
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
            played.append({"action": "pad", "key": button})
            recent_tokens.append(action_token("pad", key=button))
            acted = True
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
