"""What the controller does in the running game, read from Steam Input's own layout files.

Steam keeps, per account, configset_<controller>.vdf (which layout each game uses: an autosave or a
named template) and <appid>/<layout>.vdf (groups of inputs with their bindings, plus action sets and
English labels). This module finds the active layout for a game and controller type and turns it into
a short table: physical input -> what it does (a game action, a key, a mouse button, a stick mode).
"""

from __future__ import annotations

import glob
import os
import re
import time

from voicepilot.agent.tools import tool
from voicepilot.core import config

STEAM = os.path.join(config.HOME, ".local", "share", "Steam")
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')
_cache: dict = {}


# ---- VDF (KeyValues text) ----------------------------------------------------------------------
def parse(text: str) -> list:
    """Nested list of (key, value) pairs; value is a str or another list. Repeated keys are kept."""
    stack: list[list] = [[]]
    key = None
    for m in _TOKEN.finditer(text or ""):
        word, brace = m.group(1), m.group(2)
        if brace == "{":
            node: list = []
            stack[-1].append((key or "", node))
            stack.append(node)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = word
        else:
            stack[-1].append((key, word))
            key = None
    return stack[0]


def get(node, key, default=None):
    for k, v in node or []:
        if k.lower() == key.lower():
            return v
    return default


def every(node, key) -> list:
    return [v for k, v in node or [] if k.lower() == key.lower()]


# ---- finding the layout -----------------------------------------------------------------------
def config_dirs() -> list[str]:
    dirs = glob.glob(os.path.join(STEAM, "steamapps", "common", "Steam Controller Configs", "*", "config"))
    return sorted(dirs, key=os.path.getmtime, reverse=True)


def layout_path(appid: str, controller: str) -> str | None:
    """The layout file Steam uses for this game on this controller type (e.g. xboxone, triton, neptune)."""
    for base in config_dirs():
        chosen = None
        sets = os.path.join(base, f"configset_controller_{controller}.vdf")
        if os.path.isfile(sets):
            with open(sets, encoding="utf-8", errors="replace") as handle:
                tree = parse(handle.read())
            root = tree[0][1] if tree and isinstance(tree[0][1], list) else tree
            entry = get(root, str(appid))
            if isinstance(entry, list):
                template = get(entry, "template")
                if get(entry, "autosave") == "1":
                    chosen = os.path.join(base, str(appid), f"controller_{controller}.vdf")
                elif template:
                    name = str(template).split("/", 1)[-1]
                    chosen = os.path.join(base, str(appid), f"{name}.vdf")
        for path in (chosen, os.path.join(base, str(appid), f"controller_{controller}.vdf")):
            if path and os.path.isfile(path):
                return path
    return None


# ---- summarizing ---------------------------------------------------------------------------------
_PHYSICAL = {
    "button_a": "A", "button_b": "B", "button_x": "X", "button_y": "Y",
    "dpad_north": "D-pad up", "dpad_south": "D-pad down", "dpad_east": "D-pad right", "dpad_west": "D-pad left",
    "button_menu": "Start/Menu", "button_escape": "Select/View", "left_bumper": "LB", "right_bumper": "RB",
    "button_back_left": "left back grip", "button_back_right": "right back grip",
    "button_back_left_upper": "left upper grip", "button_back_right_upper": "right upper grip",
    "left_trigger": "LT", "right_trigger": "RT", "joystick": "left stick", "right_joystick": "right stick",
    "left_trackpad": "left pad", "right_trackpad": "right pad", "gyro": "gyro", "button_capture": "QAM/Capture",
}
_SOURCE_INPUT = {"left_trigger": "LT", "right_trigger": "RT"}


def _labels(tree: list) -> tuple[dict, dict]:
    """(action key -> title, action set key -> title) in English."""
    root = tree[0][1] if tree and isinstance(tree[0][1], list) else tree
    english = get(get(root, "localization") or [], "english") or []
    words = {k: v for k, v in english if isinstance(v, str)}

    def title(raw: str) -> str:
        """"#Action_OpenMainMenu, key_press ESC" -> "Open Main Menu (Esc)"."""
        label, _, default = str(raw or "").partition(",")
        label = label.strip()
        if label.startswith("#"):
            label = words.get(label[1:]) or _human(label[1:])
        key = re.search(r"key_press\s+(\w+)", default)
        return f"{label} ({key.group(1).title()})" if key else label

    actions, sets = {}, {}
    for set_key, body in get(root, "actions") or []:
        if not isinstance(body, list):
            continue
        sets[set_key] = title(get(body, "title") or set_key)
        for _kind, group in body:
            if isinstance(group, list):
                for key, value in group:
                    actions[key] = title(get(value, "title") if isinstance(value, list) else value)
    return actions, sets


def _human(key: str) -> str:
    key = re.sub(r"^(Action|SettingsController|InGame)_", "", key)
    return re.sub(r"(?<=[a-z])(?=[A-Z])|_", " ", key).strip()


def _binding(raw: str, actions: dict) -> str:
    parts = str(raw).split(",")[0].split()
    if not parts:
        return ""
    kind, rest = parts[0], parts[1:]
    if kind == "game_action" and len(rest) >= 2:
        return actions.get(rest[1], rest[1])
    if kind == "key_press" and rest:
        return "key " + rest[0].title()
    if kind == "mouse_button" and rest:
        return "mouse " + rest[0].lower()
    if kind in ("controller_action", "mode_shift") or (kind == "controller_action" and "set_led" in rest):
        return ""  # Steam housekeeping (LEDs, mode shifts), not something the game does
    return " ".join(parts).replace("_", " ")


def summarize(path: str, limit: int = 25) -> dict:
    with open(path, encoding="utf-8", errors="replace") as handle:
        tree = parse(handle.read())
    root = tree[0][1] if tree and isinstance(tree[0][1], list) else tree
    actions, sets = _labels(tree)
    groups = {get(g, "id"): g for g in every(root, "group") if isinstance(g, list)}
    out: dict[str, list[str]] = {}
    for preset in every(root, "preset"):
        name = get(preset, "name") or "?"
        title = sets.get(name, name)
        lines = []
        for gid, source in get(preset, "group_source_bindings") or []:
            words = str(source).split()
            if len(words) < 2 or words[1] != "active" or "modeshift" in words:
                continue
            group = groups.get(gid)
            if not group:
                continue
            src = words[0]
            mode = get(group, "mode") or ""
            for input_key, body in get(group, "inputs") or []:
                bound = []
                for activator, act in get(body, "activators") or []:
                    for binding in every(get(act, "bindings") or [], "binding"):
                        text = _binding(binding, actions)
                        if text:
                            bound.append(text + ("" if activator == "Full_Press" else
                                                 f" ({activator.replace('_', ' ').lower()})"))
                if not bound:
                    continue
                where = _PHYSICAL.get(input_key) or _SOURCE_INPUT.get(src) or \
                    f"{_PHYSICAL.get(src, src)} {input_key.replace('_', ' ')}"
                lines.append(f"{where}: {', '.join(dict.fromkeys(bound))}")
            if mode in ("joystick_move", "joystick_camera", "absolute_mouse", "mouse_joystick", "flickstick",
                        "gyro_to_camera_angles", "radial_menu", "touch_menu"):
                lines.append(f"{_PHYSICAL.get(src, src)}: {mode.replace('_', ' ')}")
        if lines:
            out[title] = list(dict.fromkeys(lines))[:limit]
    return out


def for_game(appid: str, controller: str) -> dict:
    path = layout_path(appid, controller)
    if not path:
        return {}
    key = (appid, controller, path, os.path.getmtime(path))
    if key not in _cache:
        _cache.clear()
        _cache[key] = {"file": os.path.basename(path), "controller": controller, "sets": summarize(path)}
    return _cache[key]


# ---- which controller ---------------------------------------------------------------------------
_TYPES = (("triton", r"steam controller(?! ?\(2015\))|triton"), ("steamcontroller_gordon", r"steam controller.*2015|gordon"),
          ("neptune", r"steam deck|neptune"), ("ps5", r"dualsense|ps5"), ("ps4", r"dualshock|ps4"),
          ("switch_pro", r"switch pro|pro controller"), ("xboxelite", r"elite"), ("xboxone", r"xbox|xinput"))


def controller_types() -> list[str]:
    """Types of the connected controllers, real ones first; Rory's own virtual pad is an Xbox pad."""
    found = []
    try:
        from voicepilot.agent import tools as registry

        t = registry.get("steam_get_controllers")
        names = (t.run() or {}).get("controllers") or [] if t else []
    except Exception:  # noqa: BLE001
        names = []
    for name in names:
        low = str(name).lower()
        if "voice-pilot" in low or "rory" in low:
            continue
        for kind, pattern in _TYPES:
            if re.search(pattern, low):
                found.append(kind)
                break
    return list(dict.fromkeys(found + ["xboxone"]))


def summary_text(appid: str, max_lines: int = 25) -> str:
    """A few lines for the model's context: the real controller's layout, then the virtual pad's."""
    lines = []
    for kind in controller_types():
        layout = for_game(appid, kind)
        for title, rows in (layout.get("sets") or {}).items():
            lines.append(f"[{kind} · {title}] " + " · ".join(rows[:10]))
        if len(lines) >= 3:
            break
    return "\n".join(lines)[: max_lines * 120]


def _its_page(args: dict, words: str):
    from voicepilot.capabilities import needs

    return needs.on_screen(args, words)


@tool("game_controls", "game", "The running game's controller layout from Steam Input: what each button, "
      "stick, pad, trigger and grip does (for 'how do I open the map?' or before navigating a game menu). "
      "game = name or app id, empty = the running game.", {"game": {"type": "string"}}, [],
      open=_its_page)
def game_controls(game: str = "") -> dict:
    from voicepilot.skills import games

    running = games.running()
    target = running[0] if running and not game else None
    if target is None:
        found = games.resolve(game) if game else {"status": "none"}
        target = found.get("game") if found.get("status") == "exact" else None
    if target is None:
        return {"ok": False, "reason": "no game is running" if not game else f"{game} isn't in your library"}
    appid = str(target["appid"])
    layouts = {kind: for_game(appid, kind) for kind in controller_types()}
    layouts = {k: v for k, v in layouts.items() if v}
    if not layouts:
        return {"ok": False, "reason": f"Steam has no saved controller layout for {target['name']}"}
    return {"ok": True, "game": target["name"], "layouts": layouts, "checked": time.strftime("%H:%M")}


_MENU_WORDS = re.compile(r"\b(game ?menu|main menu|pause|menu|options|settings|escape)\b", re.I)


def _menu_key(appid: str) -> tuple[str, str]:
    """How this game's layout opens its menu: ("key", "esc") or ("pad", "start")."""
    for kind in controller_types():
        for title, rows in (for_game(appid, kind).get("sets") or {}).items():
            if "menu" in title.lower() and "in-game" not in title.lower():
                continue
            for row in rows:
                where, _, what = row.partition(": ")
                if _MENU_WORDS.search(what):
                    keys = [k.lower() for k in re.findall(r"\((\w+)\)", what)]
                    key = next((k for k in keys if k in ("esc", "escape", "tab", "f1", "f10", "m")), "")
                    if key:
                        return "key", key.replace("escape", "esc")
                    if where in ("Start/Menu", "Select/View"):
                        return "pad", "start" if where == "Start/Menu" else "back"
    return "key", "esc"


@tool("game_menu", "game", "Open or leave the running game's own menu with the keys its controller layout uses "
      "(not Steam's). action = open (the pause/main menu), back (one level up) or close. Looks at the screen "
      "afterwards and reports whether it changed. Menus only: it never presses gameplay buttons.",
      {"action": {"type": "string"}}, ["action"], permission="reversible",
     traits=("screen",), if_asked={"open": "wants the game's own menu, its settings, or the game paused"})
def game_menu(action: str = "open") -> dict:
    from voicepilot.control.uinput import devices
    from voicepilot.integrations import ui
    from voicepilot.skills import games

    running = games.running()
    if not running:
        return {"ok": False, "reason": "no game is running"}
    appid = str(running[0]["appid"])
    how, key = _menu_key(appid) if action == "open" else ("key", "esc")
    before = ui._observe()
    if how == "key":
        devices.key(key)
    else:
        devices.pad_button(key)
    time.sleep(1.0)
    after = ui._observe()
    changed = after.digest != before.digest
    return {"ok": changed, "game": running[0]["name"], "pressed": f"{how} {key}", "changed": changed,
            "elements": ui._elements(after, 40) if changed else [],
            "reason": "" if changed else "the screen did not change; the game may need focus or another key"}
