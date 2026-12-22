"""Screen explorer: works out on screen how to do something that has no ready-made skill.

Each turn it observes, decides one action, acts, and checks the result:
  observe  screenshot -> OCR (numbered text items with positions), the open windows and which
           one is focused, the Steam page if Big Picture is up. The screenshot itself goes to the
           vision model every turn, so icons and layout are visible. Without a vision model the
           text model decides from the text alone.
  act      click a text item or (when seeing) a point, keys and shortcuts (ctrl+l, alt+tab),
           controller buttons, typing, scrolling, opening an app or a URL. When Steam's own page is in
           front, its controls are listed too and are pressed by id instead of by position.
  explore  when stuck or about to give up, it searches the web for how-to steps once and keeps
           going with them; an unchanged screen is reported back so it tries another path.
It stops on done, on a fail after it already looked things up, or after max steps.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import time

from voicepilot.core import config, llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import Cancelled, current_token
from voicepilot.control.uinput import devices
from voicepilot.perceive import fresh, ocr, screen
from voicepilot.skills import games

log = logging.getLogger("voicepilot")

MAX_STEPS = 20
SETTLE_S = 0.7            # menus animate and apps start after an action
STUCK_LOOK = 2            # unchanged screens before a vision look (text mode)
STUCK_STOP = 5            # unchanged screens in a row before giving up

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
# While Steam's page is in front: the same reply plus the id of one of its controls.
STEAM_SCHEMA = {**SCHEMA, "properties": {**SCHEMA["properties"], "control": {"type": "string"},
                                         "action": {"type": "string", "enum": ACTIONS + ["set", "steam_open"]}},
                "required": SCHEMA["required"] + ["control"]}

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

STEAM_SYSTEM = """

Steam's own page is in front, so its controls are listed as "cN: role "label" (state)". They never miss: use them
instead of clicking the picture, with "control" = cN ("" when unused).
- click with "control": press a button, flip a checkbox, pick a radio choice, open a dropdown or pick its option.
- set with "control" and "text": the number for a slider, or the words for a text field.
- steam_open: "text" = home, library, store, friends, media, downloads, or the name of a settings tab.
Look at the state first: a toggle that is already as wanted is done. "Something different" means another option than the
one that is ON. Opening a page is not the end when the request asks to change something on it."""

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
_TARGET_STOP = {
    "open", "my", "the", "a", "an", "go", "to", "on", "in", "at", "of", "for", "me", "please",
    "screen", "page", "tab", "menu", "and", "then", "show", "see", "want", "wanted", "actually",
    "image", "right", "top", "corner", "it's", "its", "this", "that", "with", "from", "your",
}
_HUD_TEXT = re.compile(
    r"looking at the screen|looking closely|looking up how|deciding|working it out|"
    r"opening steam|repeating the last action",
    re.I,
)


def _short(note: str) -> str:
    """First sentence of the model's note, for the HUD and the log."""
    first = note.split(". ")[0].strip().rstrip(".")
    return (first[:90] + "…") if len(first) > 90 else first


_FORBIDDEN_IN_STEAM = re.compile(r"\b(power|sign out|log out|delete|uninstall|remove|reset|factory|format|shut down|"
                                 r"restart|reboot|forget|buy|purchase|add to cart)\b", re.I)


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
SEEN_W, SEEN_H = 480, 270           # fine enough that one flipped switch shows
_CLOCK = re.compile(r"^\W*\d{1,2}[:.]\d{2}")


class Observation:
    def __init__(self):
        from PIL import Image

        self.taken = time.monotonic()
        path = os.path.join(config.RUNTIME_DIR, "rory-agent.png")
        screen.save(path)
        with Image.open(path) as img:
            img.load()
            self.image = screen.without_pill(img.convert("RGB"))
        try:
            os.remove(path)
        except OSError:
            pass
        self.small = self.image.resize((SEEN_W, SEEN_H)).convert("L").tobytes()
        self.digest = hashlib.sha1(self.small).hexdigest()
        picture = self.digest
        if _LAST_OCR.get("digest") == picture:
            self.words = list(_LAST_OCR.get("words") or [])
        else:
            self.words = ocr.read(self.image) if ocr.available() else []
            _LAST_OCR.clear()
            _LAST_OCR.update(digest=picture, words=list(self.words))
        self._usable = None
        self.windows = _windows()
        self.steam_page = _steam_page()
        self.steam = _steam_controls() if self.steam_page else {}
        self.controls = {str(i["id"]): i for i in self.steam.get("items") or []}
        if self.controls:  # a flipped toggle barely changes the picture, but it is a change
            self.digest += str(hash(json.dumps(self.steam, sort_keys=True, default=str)))

    @property
    def usable(self) -> list:
        """The controls on the screen with their states (perceive/controls.py), read once."""
        if self._usable is None:
            from voicepilot.integrations import input_tools
            from voicepilot.perceive import controls

            self._usable = controls.read(self.image, self.words, input_tools.focused_window())
        return self._usable

    def differs(self, before: "Observation", at: tuple | None = None) -> bool:
        """Did something happen since `before`? A flipped switch at `at` counts, a ticking clock or a blinking cursor
        somewhere else does not."""
        import numpy as np

        if self.digest == before.digest:
            return False
        if self.controls or before.controls:
            if self.steam != before.steam:
                return True
        elif {w.text for w in self.words if not _CLOCK.search(w.text)} != {w.text for w in before.words if not _CLOCK.search(w.text)}:
            return True
        now, was = (np.frombuffer(o.small, "uint8").reshape(SEEN_H, SEEN_W).astype("int16") for o in (self, before))
        moved = np.abs(now - was) > 14
        if at is not None:
            y, x = int(at[1] * SEEN_H), int(at[0] * SEEN_W)
            if moved[max(0, y - 9):y + 10, max(0, x - 14):x + 15].sum() >= 6:
                return True
        return bool(moved.mean() > 0.004)

    def png_b64(self, width: int = 1280) -> str:
        image = self.image
        if image.width > width:
            image = image.resize((width, int(image.height * width / image.width)))
        buffer = io.BytesIO()
        image.save(buffer, "PNG", optimize=False)
        return base64.b64encode(buffer.getvalue()).decode("ascii")


def _again(new: Observation, word, was: tuple) -> tuple | None:
    """Where a target is on a newer look. A place without words can't be found again."""
    hit = ocr.find(new.words, word.text, near=was) if word is not None else None
    return (hit.cx, hit.cy) if hit is not None else None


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


def _steam_controls() -> dict:
    """Steam's Big Picture page as numbered controls, but only when that page is what the user is looking at."""
    try:
        from voicepilot.integrations import input_tools
        from voicepilot.skills import steamdom

        if screen.session() == "gamescope":
            return steamdom.front_snapshot() if steamdom.in_front() else {}
        front = str((input_tools.focused_window() or {}).get("cls") or "").lower().startswith("steam")
        return steamdom.snapshot() if front and steamdom.available() else {}
    except Exception:  # noqa: BLE001 - the picture still shows the page
        return {}


def _steam_text(snap: dict) -> str:
    from voicepilot.skills import steamdom

    tabs = ", ".join(str(t.get("label")) for t in steamdom.load_catalog().get("tabs") or [])
    return ("Steam controls:\n" + steamdom.listing(snap)[:3500]
            + (f"\nSteam settings tabs: {tabs}" if tabs else ""))


def _on_steam(action: str, control: dict, text: str) -> str:
    """Press or set one of Steam's controls; what came back, "" when it went fine."""
    from voicepilot.skills import steamdom

    kind = "click"
    if action == "set":
        kind = "slider" if control.get("role") == "slider" else "type"
    result = steamdom.act(control["id"], kind, text if action == "set" else "")
    return "" if result.startswith("ok") else result


_STEAM_PAD = {"b", "up", "down", "left", "right", "dup", "ddown", "dleft", "dright", "lb", "rb", "l1", "r1"}
PAD_STOP = 2                 # presses without an effect before Rory says so


def pad_problem(button: str, goal: str, wanted: str, highlighted: str) -> str:
    """Why this button must not be pressed in Steam's interface, "" when it may. A presses whatever is highlighted, so
    that has to be known and has to be what the user named."""
    key = re.sub(r"button|press|d-?pad|\s", "", (button or "").lower())
    if key in _STEAM_PAD:
        return ""
    if key not in ("a", "cross"):
        return f"{button} does something else in Steam"
    if not highlighted:
        return "nothing is highlighted, so A could open anything"
    name = set(re.findall(r"\w+", highlighted.lower()))
    asked = set(re.findall(r"\w+", goal.lower()))
    if name and name <= asked and (not wanted or name & set(re.findall(r"\w+", wanted.lower()))):
        return ""
    return f"“{highlighted}” is highlighted, and that is not what was asked for"


def _open_in_steam(where: str) -> bool:
    from voicepilot.skills import steamdom

    return bool(steamdom.go(where) if where.strip().lower() in steamdom.PAGES else steamdom.open_settings_tab(where))


# ---- routes that worked before, kept per game --------------------------------------------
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
    return "Routes that worked before (menus may look different now):\n" + "\n".join(lines)


# ---- deciding --------------------------------------------------------------------------
def _decide(obs: Observation, prompt: str, see: bool) -> dict:
    system = SYSTEM + (STEAM_SYSTEM if obs.controls else "")
    message = {"role": "user", "content": prompt}
    if see:
        message["images"] = [obs.png_b64()]
    try:
        return llm.json_call([{"role": "system", "content": system}, message],
                             STEAM_SCHEMA if obs.controls else SCHEMA, num_predict=220, timeout=90,
                             role="eyes" if see else "quick")
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        log.exception("agent: model call failed")
        return {}


def _vision_ok() -> bool:
    return bool(llm.vision_model()) and config.load().get("agent_vision", True) is not False


# ---- the loop --------------------------------------------------------------------------
def _lookup_hints(topic: str) -> tuple[str, bool]:
    """Wait for a web how-to. Empty hint if the pages only said to open Steam."""
    from voicepilot.skills import research as how

    from voicepilot.agent import conversation

    if conversation.is_complaint(topic):  # "you still didn't do that" is nothing the web can answer
        return "", True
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


def run(goal: str, game: dict | None = None, pause_first: bool = False, hints: str = "",
        researched: bool = False) -> tuple[bool, str]:
    """Reach goal on screen. hints = how to do it, if that is known; otherwise the web is asked first."""
    from voicepilot.skills import operate

    see_always = _vision_ok()                 # the model sees every screenshot; the text on it is a help
    in_game = games.game_running()
    devices.hold_pad()
    try:
        if pause_first:
            devices.key("esc")
            current_token().sleep(0.8)
            pause_first = False
        done = operate.run(goal, hints)       # by its controls; None = this screen doesn't have any it can use
        if done is not None:
            return done
        if not researched and not hints and not _steam_controls():  # Steam names its controls itself
            hints, researched = _lookup_hints(goal)
        return _loop(goal, game, pause_first, hints, researched, see_always)
    finally:
        devices.release_pad()
        if in_game:                                  # give the memory back to the game
            llm.unload(llm.vision_model())


def _loop(goal, game, pause_first, hints, researched, see_always):
    token = current_token()
    progress = current_progress()
    appid = (game or {}).get("appid", "screen")
    max_steps = int(config.load().get("agent_max_steps") or MAX_STEPS)
    notes = [n for n in (_hint_text(appid), hints) if n]
    history: list[str] = []
    route: list[str] = []
    unchanged = 0
    last_obs = last_point = None
    look_next = False
    give_ups = 0
    recent_tokens: list[str] = []
    last_label = ""
    no_progress = 0
    retried_lookup = False
    rethink = False
    acted = False
    idle_presses = blind = 0
    clicked = ""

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
        changed = last_obs is None or obs.differs(last_obs, last_point)
        unchanged = 0 if changed else unchanged + 1
        if acted and not changed:
            no_progress += 1
        elif changed:
            no_progress = 0
        last_obs, last_point = obs, None
        if goal_reached(goal, page=obs.steam_page):
            _save_hint(appid, goal, route)
            return True, "Done."
        if clicked and changed:  # looked again: the screen answered to the click on what was named
            _save_hint(appid, goal, route)
            return True, f"Opened {clicked}."
        clicked = ""
        idle_presses = 0 if changed else idle_presses
        if idle_presses >= PAD_STOP:
            return False, "I pressed the controller twice and nothing happened."
        if unchanged >= STUCK_STOP:
            return False, "I kept trying but the screen stopped changing."
        if unchanged >= STUCK_LOOK and not see_always:
            look_next = True
        if len(obs.words) < 2 and not see_always:
            look_next = True
        visible = " ".join((w.text or "").lower() for w in obs.words)
        if any(t not in visible for t in _specific_targets(goal)) and not see_always:
            look_next = True
        if no_progress >= 1 and not retried_lookup:
            research(f"{goal}. On screen now: {(ocr.listing(obs.words) or '')[:400]}")
            retried_lookup = True
        if no_progress >= 2:
            rethink = True
            look_next = True
        see = (see_always or look_next) and _vision_ok()
        look_next = False

        recent = "\n".join(history[-10:]) or "(nothing yet)"
        parts = [f"User's request: {goal}"]
        parts += [f"Session: {screen.session()}" + (f"; game: {game.get('name')}" if game else "")]
        if obs.windows:
            parts.append("Open windows (* = focused):\n" + obs.windows)
        if obs.steam_page:
            parts.append(f"Steam Big Picture page: {obs.steam_page}")
        from voicepilot.tools import call_tool, registry as tools

        tool_help = tools.prompt_lines(goal, game)
        if tool_help:
            parts.append(tool_help)
        offered = {item["name"] for item in tools.tools_for(goal, game)}
        if offered and not any(str(n).startswith("Tool ") for n in notes):
            if "find_game_action" in offered:
                args = f"game={(game or {}).get('name') or goal} goal={goal}"
                result = call_tool("find_game_action", args)
                notes.append(f"Tool find_game_action:\n{result}")
                history.append("call_tool find_game_action -> got a guide")
            elif "app_guide" in offered:
                result = call_tool("app_guide", goal)
                notes.append(f"Tool app_guide:\n{result}")
                history.append("call_tool app_guide -> got a guide")
        if notes:
            parts.append("Notes:\n" + "\n".join(notes))
        parts.append(f"Done so far:\n{recent}")
        if not changed and history:
            parts.append("WARNING: the screen did not change after the last action. Try something different.")
        if rethink:
            parts.append("The last actions failed or repeated. Look at the picture and choose a different control.")
            rethink = False
        if obs.controls:
            parts.append(_steam_text(obs.steam))
        parts.append("Screen text:\n" + (ocr.listing(obs.words) or "(no readable text)"))
        parts.append("Next action as JSON.")
        show("Deciding…" if not see else "Looking closely…", "looking" if see else "thinking")
        step = _decide(obs, "\n".join(parts), see)
        token.check()

        action = str(step.get("action") or "")
        note = str(step.get("note") or "").strip()[:120]
        try:
            index = int(step.get("id", -1))
        except (TypeError, ValueError):
            index = -1
        word = word_for_click(obs.words, index, note, goal)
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
            _save_hint(appid, goal, route)
            return True, _short(note) or "Done."
        if action == "fail":
            give_ups += 1
            if not researched:
                history.append(f"wanted to give up ({note}); looked it up instead")
                research(goal)
                continue
            if give_ups < 2 and not see and _vision_ok():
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
            args = str(step.get("key") or "").strip() or goal
            show(f"Looking up {name or 'a tool'}…", "thinking")
            result = call_tool(name, args)
            notes.append(f"Tool {name}:\n{result}")
            history.append(f"call_tool {name} {args} -> got a guide")
            continue

        control = obs.controls.get(str(step.get("control") or "").strip())
        if action in ("set", "steam_open") or (control is not None and action in ("click", "double_click")):
            text = str(step.get("text") or "").strip()
            label = text if action == "steam_open" else str((control or {}).get("label") or (control or {}).get("value") or "")
            if action != "steam_open" and control is None:
                history.append(f'{action} {step.get("control")} -> no such control on this page')
                continue
            if _forbidden(label) or _FORBIDDEN_IN_STEAM.search(label):
                history.append(f'{action} "{label}" -> BLOCKED, not allowed')
                continue
            token_now = action_token("click" if action == "click" else action, f"{label} {text if action == 'set' else ''}".strip())
            if repeated_or_oscillating(recent_tokens, token_now):
                history.append(f"{token_now} -> already tried; pick a different control")
                no_progress += 1
                rethink = no_progress >= 2
                continue
            show(f"Opening {label}" if action == "steam_open" else f"Setting “{label}”" if action == "set" else f"Selecting “{label}”")
            if action == "steam_open":
                problem = "" if _open_in_steam(text) else "Steam has no page or settings tab with that name"
            else:
                problem = _on_steam(action, control, text)
            was = f" (was {'ON' if control['on'] else 'off'})" if control and "on" in control else ""
            history.append(f'{action} "{label}"{was}' + (f" to {text}" if action == "set" else "")
                           + (f" -> {problem}" if problem else ""))
            recent_tokens.append(token_now)
            route.append(label)
            acted = True
            token.sleep(SETTLE_S)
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
                research(f"{goal}. On screen now: {(ocr.listing(obs.words) or '')[:400]}")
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
            last_point = point
            _new, point = fresh.aim(obs, point, Observation, lambda new, was=point: _again(new, word, was))
            if point is None and word is None and any("the screen changed first" in h for h in history[-2:]):
                point = last_point  # always moving there (a video): this place was chosen on a newer look
            if point is None:
                last_point = None
                history.append(f'{action} "{label}" -> not clicked: the screen changed first')
                look_next = True
                continue
            last_point = point
            if action == "double_click":
                devices.click(*point)
                token.sleep(0.08)
                devices.click(*point)
            else:
                devices.click(*point, button="right" if action == "right_click" else "left")
            history.append(f'{action} "{label}"' + (f" ({note})" if note else ""))
            route.append(label)
            last_label = word.text if word else ""
            recent_tokens.append(action_token(action, last_label or label))
            acted = True
            if last_label and goal_reached(goal, page=obs.steam_page, last_label=last_label):
                clicked = last_label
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
            recent_tokens.append(action_token("key", key=key))
            acted = True
        elif action == "pad":
            button = str(step.get("key") or "")
            try:
                times = max(1, min(20, int(str(step.get("text") or "1").strip() or 1)))
            except ValueError:
                times = 1
            if obs.steam_page and obs.controls:
                from voicepilot.skills import steamdom

                on = steamdom.highlighted()
                why = pad_problem(button, goal, word.text if word else "", on)
                if why:
                    history.append(f"pad {button} -> NOT pressed: {why}. Click the control by its number instead")
                    log.info("agent: pad %s not pressed: %s", button, why)
                    blind += 1
                    if blind >= PAD_STOP:
                        return False, f"I didn't press {button.upper()} on the controller, because {why}."
                    continue
                times = 1 if button.lower().strip() == "a" else times
            idle_presses += 1
            show(f"Pressing {button} on the controller" + (f" ×{times}" if times > 1 else ""))
            if not devices.pad_button(button):
                history.append(f"pad {button} -> unknown button")
                continue
            for _ in range(times - 1):
                token.sleep(0.12)
                devices.pad_button(button)
            history.append(f"pad {button}" + (f" x{times}" if times > 1 else ""))
            route.append(f"pad {button}")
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
