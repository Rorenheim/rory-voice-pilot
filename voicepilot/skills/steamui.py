"""Open Steam pages and settings tabs from known links and the Steam UI tree."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import urllib.request

from voicepilot.skills import desktop
from voicepilot.control import session
from voicepilot.control.uinput import devices

log = logging.getLogger("voicepilot")

_DEBUG = "http://127.0.0.1:8080"
_SKIP_TITLES = ("notificationtoasts",)

# Settings sidebar, top to bottom, from the live Steam UI.
SIDEBAR = (
    "system",
    "internet",
    "storage",
    "display",
    "audio",
    "controller",
    "keyboard",
    "accessibility",
    "friends",
    "downloads",
    "in-game",
    "family",
    "remote play",
    "interface",
    "account",
)

TABS = {
    "account": {"label": "Account", "urls": ("steam://settings/account",), "routes": ("/settings/account",),
                "ready": ("account", "email", "profile")},
    "family": {"label": "Family", "urls": ("steam://settings/family",), "routes": ("/settings/family",),
               "ready": ("family",)},
    "friends": {"label": "Friends", "urls": ("steam://settings/friends",), "routes": ("/settings/friends",),
                "ready": ("friends", "chat")},
    "interface": {"label": "Interface", "urls": ("steam://settings/interface",), "routes": ("/settings/interface",),
                  "ready": ("interface",)},
    "in-game": {"label": "In-Game", "urls": ("steam://settings/ingame", "steam://settings/in-game"),
                "routes": ("/settings/ingame", "/settings/in-game"), "ready": ("in-game", "overlay")},
    "controller": {"label": "Controller", "urls": ("steam://settings/controller", "steam://settings/controllers"),
                   "routes": ("/settings/controller", "/settings/controllers"),
                   "ready": ("connected controllers", "add a new controller", "show connected controllers",
                             "enable steam input", "show advanced settings")},
    "display": {"label": "Display", "urls": ("steam://settings/display",), "routes": ("/settings/display",),
                "ready": ("display",)},
    "audio": {"label": "Audio", "urls": ("steam://settings/audio", "steam://settings/voice"),
              "routes": ("/settings/audio", "/settings/voice"), "ready": ("audio", "voice")},
    "bluetooth": {"label": "Bluetooth", "urls": ("steam://settings/bluetooth",), "routes": ("/settings/bluetooth",),
                  "ready": ("bluetooth",)},
    "storage": {"label": "Storage", "urls": ("steam://settings/storage",), "routes": ("/settings/storage",),
                "ready": ("storage",)},
    "system": {"label": "System", "urls": ("steam://settings/system",), "routes": ("/settings/system",),
               "ready": ("system",)},
    "internet": {"label": "Internet", "urls": ("steam://settings/internet",), "routes": ("/settings/internet",),
                 "ready": ("internet",)},
    "downloads": {"label": "Downloads", "urls": ("steam://settings/downloads",), "routes": ("/settings/downloads",),
                  "ready": ("downloads",)},
    "remote play": {"label": "Remote Play", "urls": ("steam://settings/remoteplay",),
                    "routes": ("/settings/remoteplay",), "ready": ("remote play",)},
    "broadcast": {"label": "Broadcast", "urls": ("steam://settings/broadcast",), "routes": ("/settings/broadcast",),
                  "ready": ("broadcast",)},
    "accessibility": {"label": "Accessibility", "urls": ("steam://settings/accessibility",),
                      "routes": ("/settings/accessibility",), "ready": ("accessibility",)},
    "keyboard": {"label": "Keyboard", "urls": ("steam://settings/keyboard",), "routes": ("/settings/keyboard",),
                 "ready": ("keyboard",)},
    "voice": {"label": "Voice", "urls": ("steam://settings/voice",), "routes": ("/settings/voice",),
              "ready": ("voice",)},
}

_TAB_ALIASES = {
    "controllers": "controller",
    "controller settings": "controller",
    "my controllers": "controller",
    "steam input": "controller",
    "ingame": "in-game",
    "in game": "in-game",
    "friend": "friends",
    "download": "downloads",
    "remoteplay": "remote play",
}

PAGES = {
    "settings": "steam://open/settings",
    "setting": "steam://open/settings",
    "friends": "steam://open/friends",
    "library": "steam://open/games",
    "downloads": "steam://open/downloads",
    "store": "steam://open/store",
    "big picture": "steam://open/bigpicture",
    "screenshots": "steam://open/screenshots",
    "news": "steam://open/news",
}


def tab_key(said: str) -> str:
    key = re.sub(r"[^a-z0-9]+", " ", (said or "").lower()).strip()
    if key in TABS:
        return key
    if key in _TAB_ALIASES:
        return _TAB_ALIASES[key]
    for alias, name in _TAB_ALIASES.items():
        if alias in key:
            return name
    for name in TABS:
        if name in key or TABS[name]["label"].lower() in key:
            return name
    return ""


def _pages() -> list[dict]:
    try:
        with urllib.request.urlopen(_DEBUG + "/json", timeout=1.5) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    pages = []
    for item in data if isinstance(data, list) else []:
        title = str(item.get("title") or "")
        url = str(item.get("webSocketDebuggerUrl") or "")
        if not url or any(skip in title.lower() for skip in _SKIP_TITLES):
            continue
        pages.append(item)
    return pages


async def _eval(ws_url: str, expression: str, timeout: float = 4.0):
    import websockets

    async with websockets.connect(ws_url, max_size=20_000_000, open_timeout=3, close_timeout=1) as ws:
        await ws.send(json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {"expression": expression, "returnByValue": True, "awaitPromise": False},
        }))
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Steam UI did not answer")
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=remaining))
            if message.get("id") == 1:
                result = (message.get("result") or {}).get("result") or {}
                if result.get("subtype") == "error":
                    return None
                return result.get("value")


def evaluate(expression: str, timeout: float = 4.0) -> list:
    """Run JS on every useful Steam debug page and collect return values."""
    pages = _pages()
    if not pages:
        return []

    async def run():
        values = []
        for page in pages:
            ws_url = page.get("webSocketDebuggerUrl")
            try:
                values.append(await _eval(ws_url, expression, timeout=timeout))
            except Exception as exc:
                log.info("steam ui %s: %s", page.get("title"), exc)
        return values

    try:
        return asyncio.run(run())
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(run())
        finally:
            loop.close()


_ROUTE_JS = """(() => { try {
  const w = SteamUIStore.WindowStore.GamepadUIMainWindowInstance;
  return (w && w.m_history && w.m_history.location.pathname) || null;
} catch (e) { return null; } })()"""


def current_route(timeout: float = 1.5) -> str | None:
    """Big Picture / Game Mode route, e.g. /library/home or /settings/controller (one page only)."""
    page = next((p for p in _pages() if p.get("title") == "SharedJSContext"), None)
    if page is None:
        return None

    async def run():
        return await _eval(page["webSocketDebuggerUrl"], _ROUTE_JS, timeout=timeout)

    try:
        value = asyncio.run(run())
    except Exception:  # noqa: BLE001 - Steam not up, or the debugger busy
        return None
    return value if isinstance(value, str) and value.startswith("/") else None


def available() -> bool:
    return bool(_pages())


def visible_text() -> str:
    chunks = []
    for value in evaluate("document.body ? document.body.innerText : ''"):
        text = str(value or "").strip()
        if text:
            chunks.append(text)
    return "\n".join(chunks)


def labels() -> list[str]:
    script = """
(() => {
  const out = [];
  const seen = new Set();
  const nodes = document.querySelectorAll('button, a, [role="button"], [role="tab"], [role="menuitem"], div, span');
  for (const el of nodes) {
    const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (!text || text.length > 48 || seen.has(text)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    seen.add(text);
    out.push(text);
    if (out.length >= 80) break;
  }
  return out;
})()
"""
    found = []
    for value in evaluate(script):
        if isinstance(value, list):
            for item in value:
                text = str(item).strip()
                if text and text not in found:
                    found.append(text)
    return found


def click_label(label: str) -> bool:
    wanted = json.dumps((label or "").strip().lower())
    script = f"""
(() => {{
  const want = {wanted};
  const nodes = [...document.querySelectorAll('button, a, [role="button"], [role="tab"], [role="menuitem"], div, span')];
  const scored = [];
  for (const el of nodes) {{
    const text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
    if (!text) continue;
    const low = text.toLowerCase();
    if (low !== want && !low.startsWith(want) && low !== want + 's') continue;
    const rect = el.getBoundingClientRect();
    if (rect.width < 4 || rect.height < 4) continue;
    scored.push({{el, area: rect.width * rect.height, exact: low === want || low === want + 's'}});
  }}
  scored.sort((a, b) => (b.exact - a.exact) || (a.area - b.area));
  const hit = scored[0];
  if (!hit) return false;
  hit.el.click();
  hit.el.dispatchEvent(new MouseEvent('click', {{bubbles: true, cancelable: true, view: window}}));
  return true;
}})()
"""
    return any(value is True for value in evaluate(script))


def execute_url(url: str) -> bool:
    session.popen(["steam", url])
    quoted = json.dumps(url)
    script = f"""
(() => {{
  try {{
    if (window.SteamClient && SteamClient.URL && SteamClient.URL.ExecuteSteamURL) {{
      SteamClient.URL.ExecuteSteamURL({quoted});
      return true;
    }}
  }} catch (e) {{}}
  try {{
    if (window.SteamUIStore && SteamUIStore.Navigate) {{
      return false;
    }}
  }} catch (e) {{}}
  return false;
}})()
"""
    evaluate(script)
    return True


def navigate(route: str) -> bool:
    quoted = json.dumps(route)
    script = f"""
(() => {{
  try {{
    if (window.SteamUIStore && SteamUIStore.Navigate) {{
      SteamUIStore.Navigate({quoted});
      return true;
    }}
  }} catch (e) {{}}
  return false;
}})()
"""
    return any(value is True for value in evaluate(script))


def _text_has(blob: str, needles: tuple[str, ...]) -> bool:
    low = (blob or "").lower()
    return any(needle in low for needle in needles)


def _settings_open(blob: str) -> bool:
    low = (blob or "").lower()
    hits = sum(1 for name in ("account", "controller", "display", "audio", "downloads") if name in low)
    return hits >= 2 or "settings" in low and hits >= 1


def _tab_ready(tab: str, blob: str) -> bool:
    info = TABS.get(tab) or {}
    ready = tuple(info.get("ready") or ())
    if tab == "controller":
        return _text_has(blob, ("connected controllers", "add a new controller",
                                "show connected controllers", "enable steam input"))
    distinctive = tuple(item for item in ready if item not in (tab, info.get("label", "").lower()))
    if distinctive:
        return _text_has(blob, distinctive) and _settings_open(blob)
    return _settings_open(blob) and _text_has(blob, ready)


def open_settings() -> tuple[bool, str]:
    execute_url("steam://open/settings")
    execute_url("steam://settings")
    navigate("/settings")
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        blob = visible_text()
        if _settings_open(blob) or "controller" in blob.lower():
            return True, "Opened Steam settings."
        time.sleep(0.25)
    # The desktop Steam settings window may not expose the same tree.
    return True, "Opened Steam settings."


def _keyboard_select(tab: str) -> bool:
    if tab not in SIDEBAR:
        return False
    index = SIDEBAR.index(tab)
    devices.key("home")
    time.sleep(0.15)
    for _ in range(index):
        devices.pad_button("ddown")
        devices.key("down")
        time.sleep(0.08)
    devices.pad_button("a")
    devices.key("enter")
    time.sleep(0.4)
    return True


def open_tab(tab: str) -> tuple[bool, str]:
    key = tab_key(tab) or tab
    info = TABS.get(key)
    if not info:
        return False, f'Unknown Steam settings tab "{tab}".'
    open_settings()
    label = info["label"]
    for url in info["urls"]:
        execute_url(url)
        time.sleep(0.45)
        blob = visible_text()
        if _tab_ready(key, blob):
            return True, f"Opened Steam {label} settings."
    for route in info["routes"]:
        navigate(route)
        time.sleep(0.35)
        blob = visible_text()
        if _tab_ready(key, blob):
            return True, f"Opened Steam {label} settings."
    if click_label(label) or click_label(label + "s"):
        time.sleep(0.45)
        blob = visible_text()
        if _tab_ready(key, blob):
            return True, f"Opened Steam {label} settings."
    if available():
        # Tree is present; one more click after focusing the sidebar.
        devices.key("left")
        time.sleep(0.1)
        if click_label(label):
            time.sleep(0.4)
            return True, f"Opened Steam {label} settings."
    _keyboard_select(key)
    blob = visible_text()
    if _tab_ready(key, blob):
        return True, f"Opened Steam {label} settings."
    if not available():
        return True, f"Opened Steam settings and moved to {label}."
    return False, f"Could not open the Steam {label} settings tab."


_FRIENDS_VIEW = re.compile(r"\b(friends?( list)?|chat|who'?s online)\b")


def open_friends() -> tuple[bool, str]:
    """The friends list itself (Big Picture's "Friends & Chat" menu entry, or the desktop friends window),
    never the Friends & Chat *settings* tab."""
    if any((p.get("title") or "").startswith("MainMenu") for p in _pages()):
        from voicepilot.skills import steamdom

        if steamdom.go("friends"):
            return True, "Opening your Steam friends list."
    execute_url("steam://open/friends")
    return True, "Opening your Steam friends list."


def open_page(target: str) -> tuple[bool, str]:
    key = re.sub(r"[^a-z0-9]+", " ", (target or "").lower()).strip() or "settings"
    if _FRIENDS_VIEW.search(key) and not re.search(r"\b(settings?|options?|preferences?|tab)\b", key):
        return open_friends()
    tab = tab_key(key)
    if tab and ("setting" in key or tab in key or "controller" in key):
        if "setting" in key or key in TABS or key in _TAB_ALIASES or "controller" in key:
            return open_tab(tab)
    if "setting" in key:
        return open_settings()
    for name, url in PAGES.items():
        if name in key or key in name:
            execute_url(url)
            return True, f"Opening Steam {name}."
    return desktop.open_steam(target)


def show_connected_controllers() -> tuple[bool, str]:
    ok, message = open_tab("controller")
    if not ok:
        return ok, message
    if click_label("Show connected controllers") or click_label("Show Connected Controllers"):
        return True, "Showing connected controllers."
    blob = visible_text()
    if "connected" in blob.lower() and "controller" in blob.lower():
        return True, "Controller settings are open."
    return True, message
