"""Keyboard, browser and screen-observation tools: the HTPC "no keyboard connected" core.

keyboard_* drive the virtual keyboard (uinput on the desktop, libei in Gamescope), so they work in
Steam, the browser and games alike. screen_observe is the read-only way to *look* before or after
acting: check steps use it instead of repeating the action they are checking.
"""

from __future__ import annotations

import os
import re
import time
import urllib.parse

from voicepilot.agent.tools import tool
from voicepilot.core import config

SHORTCUTS = {
    "new_tab": "ctrl+t", "address_bar": "ctrl+l", "back": "alt+left", "forward": "alt+right",
    "reload": "f5", "close_tab": "ctrl+w", "close_window": "alt+f4", "switch_window": "alt+tab",
    "select_all": "ctrl+a", "copy": "ctrl+c", "paste": "ctrl+v", "undo": "ctrl+z", "find": "ctrl+f",
    "fullscreen": "f11", "escape": "esc", "submit": "enter",
}
_BROWSERS = re.compile(r"(firefox|chrom|brave|vivaldi|opera|edge|librewolf|zen|floorp|epiphany|falkon)", re.I)


def _session() -> str:
    from voicepilot.control import session

    try:
        return session.session()
    except Exception:  # noqa: BLE001
        return "unknown"


def _keys(spec: str) -> list[str]:
    """'down down enter' / 'ctrl+l, enter' -> ['down', 'down', 'enter'] / ['ctrl+l', 'enter']."""
    out = []
    for part in re.split(r"[,\s]+", (spec or "").strip().lower()):
        part = part.strip()
        if not part:
            continue
        repeat = re.fullmatch(r"(.+?)[x*](\d{1,2})", part)
        if repeat:
            out += [repeat.group(1)] * min(int(repeat.group(2)), 20)
        else:
            out.append(part)
    return out


def _press(key: str) -> bool:
    from voicepilot.control.uinput import devices

    return devices.key(key)


# ---------------------------------------------------------------- keyboard

@tool("keyboard_type", "input", "Type text into whatever has focus right now (a chat box, a search field, "
      "the browser, a game's chat) with the virtual keyboard. submit=true presses Enter afterwards. Type only "
      "the words the user wants typed. To type into a game's chat, use game_chat instead.",
      params={"text": {"type": "string"}, "submit": {"type": "boolean"}}, required=["text"],
      permission="reversible")
def keyboard_type(text: str, submit: bool = False) -> dict:
    from voicepilot.skills import common

    text = str(text or "")
    if not text.strip():
        return {"ok": False, "error": "nothing to type"}
    common.type_text(text)
    if submit:
        time.sleep(0.08)
        _press("enter")
    return {"ok": True, "typed": text, "submitted": bool(submit)}


@tool("keyboard_press", "input", "Press keys on the virtual keyboard, in order: e.g. 'enter', 'esc', 'tab', "
      "'ctrl+l', 'down down enter', 'down x3'. Use this for Enter, Escape and shortcuts; never use the gamepad "
      "for keyboard keys.", params={"keys": {"type": "string"}}, required=["keys"], permission="reversible")
def keyboard_press(keys: str) -> dict:
    sequence = _keys(keys)
    if not sequence:
        return {"ok": False, "error": "no keys given"}
    pressed = []
    for key in sequence[:30]:
        if not _press(key):
            return {"ok": False, "error": f"unknown key {key!r}", "pressed": pressed}
        pressed.append(key)
        time.sleep(0.05)
    return {"ok": True, "pressed": pressed}


@tool("keyboard_shortcut", "input", "A named shortcut: " + ", ".join(SHORTCUTS) + ".",
      params={"name": {"type": "string", "enum": list(SHORTCUTS)}}, required=["name"], permission="reversible")
def keyboard_shortcut(name: str) -> dict:
    combo = SHORTCUTS.get(str(name or "").strip().lower().replace(" ", "_"))
    if not combo:
        return {"ok": False, "error": f"no shortcut called {name!r}", "known": list(SHORTCUTS)}
    return {"ok": _press(combo), "pressed": combo}


# ---------------------------------------------------------------- looking

def _lines(words, limit: int = 1400) -> str:
    rows: list[list] = []
    for w in words:
        if rows and abs(rows[-1][0].cy - w.cy) < 0.012:
            rows[-1].append(w)
        else:
            rows.append([w])
    text = "\n".join(" ".join(x.text for x in sorted(row, key=lambda x: x.cx)) for row in rows)
    return text[:limit]


def focused_window() -> dict | None:
    if _session() == "gamescope":
        return None
    try:
        from voicepilot.skills import desktop

        return next((w for w in desktop.list_windows() if w.get("active")), None)
    except Exception:  # noqa: BLE001
        return None


def browser_windows() -> list[dict]:
    if _session() == "gamescope":
        return []
    try:
        from voicepilot.skills import desktop

        return [w for w in desktop.list_windows() if _BROWSERS.search(w.get("cls") or "")]
    except Exception:  # noqa: BLE001
        return []


def _window_region(window: dict | None, size: tuple[int, int]) -> tuple | None:
    """The focused window as a normalized crop, so other windows' text doesn't mix in. None = whole screen."""
    if not window or not window.get("width"):
        return None
    try:
        from voicepilot.integrations import display

        out = next(o for o in display.display_get().get("outputs", []) if o.get("enabled"))
        scale = float(out.get("scale") or 1.0)
    except Exception:  # noqa: BLE001
        scale = 1.0
    lw, lh = size[0] / scale, size[1] / scale
    x0, y0 = max(0.0, window["x"] / lw), max(0.0, window["y"] / lh)
    x1, y1 = min(1.0, (window["x"] + window["width"]) / lw), min(1.0, (window["y"] + window["height"]) / lh)
    return (x0, y0, x1, y1) if x1 - x0 > 0.05 and y1 - y0 > 0.05 else None


@tool("screen_observe", "input", "Look at the screen without changing anything: the focused window or app, "
      "its title, the Steam page if Steam is open, and the text visible on screen (read by OCR). Use it to "
      "check whether something worked or to see what is in front of the user before acting.")
def screen_observe() -> dict:
    from PIL import Image

    from voicepilot.perceive import ocr, screen

    out: dict = {"ok": True, "session": _session()}
    win = focused_window()
    if win:
        out["focused"] = {"app": win.get("cls"), "title": win.get("caption")}
    try:
        from voicepilot.skills import games, steamui

        route = steamui.current_route()
        if route:
            out["steam_page"] = route
        running = games.running() if hasattr(games, "running") else []
        if running:
            out["game_running"] = running[0].get("name") if isinstance(running[0], dict) else str(running[0])
    except Exception:  # noqa: BLE001 - Steam may be closed
        pass
    if ocr.available():
        path = os.path.join(config.RUNTIME_DIR, "rory-observe.png")
        try:
            screen.save(path)
            with Image.open(path) as image:
                words = ocr.read(image, _window_region(win, image.size))
            out["screen_text"] = _lines(words) or "(no readable text)"
        except Exception as error:  # noqa: BLE001
            out["screen_text_error"] = f"{type(error).__name__}: {error}"
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    return out


# ---------------------------------------------------------------- browser

def search_url(query: str) -> str:
    template = str(config.load().get("search_url") or "https://www.google.com/search?q={q}")
    return template.replace("{q}", urllib.parse.quote_plus(query))


def _focus(win: dict) -> bool:
    from voicepilot.skills import desktop

    try:
        return bool(desktop.focus_app(win.get("cls") or win.get("caption") or ""))
    except Exception:  # noqa: BLE001
        return False


def go_to(url: str, new_tab: bool = True) -> dict:
    """Load url in the browser already open (a new tab by default); start the browser only if none is."""
    from voicepilot.integrations import fields
    from voicepilot.skills import web

    fields.expect(url)
    windows = browser_windows()
    if windows:
        win = next((w for w in windows if w.get("active")), windows[0])
        if win.get("active") or _focus(win):
            time.sleep(0.25)
            _press("ctrl+t" if new_tab else "ctrl+l")
            time.sleep(0.25)
            from voicepilot.skills import common

            common.type_text(url)
            time.sleep(0.05)
            _press("enter")
            return {"ok": True, "url": url, "browser": win.get("cls"), "reused_window": True,
                    "new_tab": bool(new_tab)}
    ok = web.open_url(url)
    return {"ok": bool(ok), "url": url, "reused_window": False}


@tool("web_search", "input", "Search the web for something in the browser (one call: opens the results "
      "page, reusing the open browser window). Use for 'google X', 'search the web for X', 'look X up'.",
      params={"query": {"type": "string"}}, required=["query"], permission="reversible")
def web_search(query: str) -> dict:
    query = str(query or "").strip()
    if not query:
        return {"ok": False, "error": "no search words"}
    result = go_to(search_url(query))
    result["query"] = query
    return result


@tool("browser_go", "input", "Open a web address or a site by name (linkedin.com, youtube, gmail) in the "
      "browser. Reuses the open browser window; new_tab=false loads it in the current tab.",
      params={"url": {"type": "string"}, "new_tab": {"type": "boolean"}}, required=["url"],
      permission="reversible")
def browser_go(url: str, new_tab: bool = True) -> dict:
    from voicepilot.skills import web

    raw = str(url or "").strip()
    if not raw:
        return {"ok": False, "error": "no address"}
    target = raw if re.match(r"^[a-z]+://", raw) else (web.url_for(raw) or
                                                       ("https://" + raw if "." in raw else web.lucky(raw)))
    return go_to(target, new_tab=bool(new_tab))


# ---------------------------------------------------------------- in-game chat

def _fact(key: str) -> str:
    from voicepilot.agent import store

    row = next(iter(store.rows("SELECT value FROM environment_facts WHERE key=?", key)), None)
    return str(row["value"]) if row else ""


def _save_fact(key: str, value: str, source: str = "user") -> None:
    from voicepilot.agent import store

    store.execute("INSERT OR REPLACE INTO environment_facts(key, value, source, updated) VALUES (?,?,?,?)",
                  key, value, source, store.now())


@tool("game_chat", "input", "Say something in the running game's text chat: opens chat with the game's chat "
      "key, types the text and presses Enter. key = the key that opens chat (Enter, Y, T, ...) only when the "
      "user just told you; Rory remembers it per game. team=true for team chat when the game has a separate key.",
      params={"text": {"type": "string"}, "key": {"type": "string"}, "team": {"type": "boolean"}},
      required=["text"], permission="reversible")
def game_chat(text: str, key: str = "", team: bool = False) -> dict:
    from voicepilot.skills import common, games

    text = str(text or "").strip()
    if not text:
        return {"ok": False, "error": "nothing to say"}
    now = games.running()
    if not now:
        return {"ok": False, "error": "no game is running; to type somewhere else use keyboard_type"}
    game = now[0]
    fact = f"chat_key{'_team' if team else ''}:{game['appid']}"
    key = str(key or "").strip().lower() or _fact(fact)
    if not key:
        return {"ok": False, "need": "chat_key", "game": game["name"],
                "error": f"I don't know which key opens chat in {game['name']}. Ask the user (for example "
                         "'Which key opens chat: Enter, Y or T?') and call game_chat again with key."}
    if not _press(key):
        return {"ok": False, "error": f"unknown key {key!r}"}
    time.sleep(0.35)  # the chat box opens on the next frames
    common.type_text(text)
    time.sleep(0.08)
    _press("enter")
    _save_fact(fact, key)
    return {"ok": True, "game": game["name"], "key": key, "said": text, "team": bool(team)}
