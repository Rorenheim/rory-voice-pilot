"""Desktop actions: system volume, windows, Steam pages, and installed apps."""

from __future__ import annotations

import difflib
import glob
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time

from voicepilot.core import config
from voicepilot.control import session

log = logging.getLogger("voicepilot")

_VOLUME = re.compile(r"(\d+(?:\.\d+)?)\s*%?")
_STEAM_PAGES = {
    "settings": "steam://open/settings",
    "setting": "steam://open/settings",
    "friends": "steam://open/friends",
    "friend": "steam://open/friends",
    "library": "steam://open/games",
    "games": "steam://open/games",
    "game": "steam://open/games",
    "downloads": "steam://open/downloads",
    "download": "steam://open/downloads",
    "store": "steam://open/store",
    "shop": "steam://open/store",
    "big picture": "steam://open/bigpicture",
    "bigpicture": "steam://open/bigpicture",
    "screenshots": "steam://open/screenshots",
    "screenshot": "steam://open/screenshots",
    "news": "steam://open/news",
    "controller": "steam://settings/controller",
    "controllers": "steam://settings/controller",
    "controller settings": "steam://settings/controller",
    "steam input": "steam://open/controllerconfig",
}
_APP_ALIASES = {
    "discord": "Discord",
    "legcord": "Discord",
    "telegram": "Telegram",
    "steam": "Steam",
    "firefox": "Firefox",
    "spotify": "Spotify",
    "settings": "System Settings",
    "pc settings": "System Settings",
    "computer settings": "System Settings",
    "files": "Dolphin",
    "file manager": "Dolphin",
    "file explorer": "Dolphin",
}
_SKIP_DESKTOP = ("NoDisplay=true", "Hidden=true")
_KWIN_CALLS = 0


def _run(argv: list[str], timeout: float = 6) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)


def volume_percent() -> int | None:
    proc = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    if proc.returncode != 0:
        return None
    match = re.search(r"([0-9]*\.?[0-9]+)", proc.stdout)
    if not match:
        return None
    return int(round(float(match.group(1)) * 100))


def set_volume(goal: str, amount: str = "") -> tuple[bool, str]:
    text = f"{goal} {amount}".strip().lower()
    if re.search(r"\bunmute\b", text):
        proc = _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
        if proc.returncode != 0:
            return False, "Could not unmute the speakers."
        now = volume_percent()
        return True, f"Unmuted. Volume is {now}%." if now is not None else "Unmuted."
    if re.search(r"\bmute\b", text):
        proc = _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"])
        if proc.returncode != 0:
            return False, "Could not mute the speakers."
        return True, "Muted."

    match = _VOLUME.search(amount or goal or "")
    number = float(match.group(1)) if match else None
    if re.search(r"\b(set|to)\b", text) and number is not None and not re.search(r"\b(increase|decrease|up|down|lower|raise)\b", text):
        level = max(0.0, min(1.0, number / 100.0 if number > 1 else number))
        proc = _run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{level:.2f}"])
        if proc.returncode != 0:
            return False, "Could not set the volume."
        return True, f"Volume set to {int(round(level * 100))}%."

    step = 5 if number is None else int(round(number if number > 1 else number * 100))
    step = max(1, min(50, step))
    down = bool(re.search(r"\b(decrease|lower|down|quieter|reduce)\b", text))
    up = bool(re.search(r"\b(increase|raise|up|louder)\b", text))
    if not down and not up:
        if number is not None:
            return set_volume("set", str(int(number)))
        return False, "Say whether to increase or decrease the volume."
    spec = f"{step}%-" if down else f"{step}%+"
    proc = _run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", spec])
    if proc.returncode != 0:
        return False, "Could not change the volume."
    now = volume_percent()
    verb = "Decreased" if down else "Increased"
    if now is None:
        return True, f"{verb} the volume by {step}%."
    return True, f"{verb} the volume by {step}%. Now {now}%."


def _session_bus():
    import dbus
    from dbus.mainloop.glib import DBusGMainLoop

    DBusGMainLoop(set_as_default=True)
    return dbus.SessionBus()


class _KWinReply:
    def __init__(self):
        self.payload = None
        self.event = threading.Event()

    def report(self, payload: str) -> None:
        self.payload = payload
        self.event.set()


def kwin_script(body: str, timeout: float = 3.0) -> str:
    """Run a KWin script and wait for it to Report() JSON back over D-Bus."""
    import dbus
    import dbus.service
    from gi.repository import GLib

    global _KWIN_CALLS
    _KWIN_CALLS += 1
    bus = _session_bus()
    reply = _KWinReply()
    bus_name = f"org.voicepilot.kwinreply{os.getpid()}x{_KWIN_CALLS}"
    object_path = f"/Reply{_KWIN_CALLS}"

    class Receiver(dbus.service.Object):
        def __init__(self):
            # dbus.service.Object uses self._name, so keep the well-known name elsewhere.
            self._bus_name = dbus.service.BusName(bus_name, bus, do_not_queue=True)
            super().__init__(bus, object_path)

        @dbus.service.method(bus_name, in_signature="s", out_signature="")
        def Report(self, payload):  # noqa: N802
            reply.report(str(payload))

    receiver = Receiver()
    source = (
        "function report(value) {\n"
        f'  callDBus("{bus_name}", "{object_path}", "{bus_name}", "Report", JSON.stringify(value));\n'
        "}\n"
        + body
    )
    fd, path = tempfile.mkstemp(prefix="voice-pilot-kwin-", suffix=".js")
    plugin = f"voice-pilot-{os.getpid()}-{int(time.time() * 1000) % 100000}"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(source)
        kwin = dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting")
        script_id = int(kwin.loadScript(path, plugin, signature="ss"))
        script = dbus.Interface(bus.get_object("org.kde.KWin", f"/Scripting/Script{script_id}"),
                                "org.kde.kwin.Script")
        script.run()
        loop = GLib.MainLoop()

        def _timeout():
            loop.quit()
            return False

        def _check():
            if reply.event.is_set():
                loop.quit()
                return False
            return True

        GLib.timeout_add(int(timeout * 1000), _timeout)
        GLib.timeout_add(50, _check)
        loop.run()
        try:
            script.stop()
        except Exception:
            pass
        try:
            kwin.unloadScript(plugin)
        except Exception:
            pass
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
        try:
            receiver.remove_from_connection()
        except Exception:
            pass
        del receiver
    if not reply.payload:
        raise TimeoutError("KWin did not answer the window request.")
    return reply.payload


def list_windows() -> list[dict]:
    raw = kwin_script(
        """
        const out = [];
        for (const w of workspace.windowList()) {
          if (!w.normalWindow) continue;
          const g = w.frameGeometry || {};
          out.push({
            id: String(w.internalId || ""),
            cls: String(w.resourceClass || ""),
            caption: String(w.caption || ""),
            minimized: !!w.minimized,
            active: w === workspace.activeWindow,
            minimizable: !!w.minimizable,
            x: Number(g.x || 0),
            y: Number(g.y || 0),
            width: Number(g.width || 0),
            height: Number(g.height || 0)
          });
        }
        report(out);
        """
    )
    data = json.loads(raw)
    return data if isinstance(data, list) else []


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _window_score(query: str, window: dict) -> float:
    q = _norm(query)
    if not q:
        return 0.0
    hay = _norm(f"{window.get('cls', '')} {window.get('caption', '')}")
    if not hay:
        return 0.0
    if q in hay or hay in q:
        return 1.0
    return difflib.SequenceMatcher(None, q, hay).ratio()


def _match_windows(app: str, windows: list[dict]) -> list[dict]:
    if not app or _norm(app) in ("all", "everything", "every window", "windows"):
        return windows
    scored = [( _window_score(app, window), window) for window in windows]
    scored = [pair for pair in scored if pair[0] >= 0.45]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    if not scored:
        return []
    best = scored[0][0]
    return [window for score, window in scored if score >= best - 0.05]


def _close_windows(ids: list[str]) -> list[str]:
    """Ask the windows to close and wait until they are gone. A program that is still starting misses the first
    request, so it is asked once more. Returns the ids that stayed (a "save your work?" question, for example)."""
    left = list(ids)
    for _ in range(2):
        kwin_script(f"""
        const wanted = {json.dumps(left)};
        let changed = 0;
        for (const w of workspace.windowList()) {{
          if (wanted.includes(String(w.internalId || ""))) {{ w.closeWindow(); changed++; }}
        }}
        report({{changed: changed}});
        """)
        for _ in range(6):
            time.sleep(0.25)
            here = {w["id"] for w in list_windows()}
            left = [i for i in left if i in here]
            if not left:
                return []
    return left


def window_action(goal: str, app: str = "") -> tuple[bool, str]:
    verb = (goal or "").strip().lower()
    if re.search(r"minimi[sz]e", verb):
        action = "minimize"
    elif re.search(r"maximi[sz]e", verb):
        action = "maximize"
    elif re.search(r"\b(restore|unminimize|show)\b", verb):
        action = "restore"
    elif re.search(r"\b(focus|raise|switch|open)\b", verb):
        action = "focus"
    elif re.search(r"\bclose\b", verb):
        action = "close"
    else:
        action = verb or "minimize"

    windows = list_windows()
    targets = _match_windows(app, windows)
    if app and not targets:
        known = resolve_app(app)  # "calculator" is KCalc's window
        for _ in range(8 if known else 0):  # it may have been started a moment ago
            targets = _match_windows(known["name"], windows)
            if targets:
                break
            time.sleep(0.25)
            windows = list_windows()
    if app and not targets:
        names = ", ".join(sorted({w.get("caption") or w.get("cls") or "?" for w in windows})[:8])
        return False, f'No open window matches "{app}".' + (f" Open now: {names}." if names else "")
    if not targets:
        return False, "There are no windows to change."

    ids = [w["id"] for w in targets if w.get("id")]
    if action == "close":
        left = _close_windows(ids)
        if left:
            return False, f"{app or 'A window'} is still open; it may be asking something."
        return True, f"Closed {app or 'all windows'}."
    payload = json.dumps({"action": action, "ids": ids})
    kwin_script(
        f"""
        const spec = {payload};
        const wanted = {{}};
        spec.ids.forEach((id) => wanted[id] = true);
        let changed = 0;
        for (const w of workspace.windowList()) {{
          if (!wanted[String(w.internalId || "")]) continue;
          if (spec.action === "minimize" && w.minimizable) {{ w.minimized = true; changed++; }}
          else if (spec.action === "maximize") {{ w.setMaximize(true, true); changed++; }}
          else if (spec.action === "restore") {{ w.minimized = false; workspace.activeWindow = w; changed++; }}
          else if (spec.action === "focus") {{ w.minimized = false; workspace.activeWindow = w; changed++; }}
        }}
        report({{changed: changed}});
        """
    )
    label = app or "all windows"
    if action == "minimize":
        return True, f"Minimized {label}."
    if action == "maximize":
        return True, f"Maximized {label}."
    if action == "restore":
        return True, f"Restored {label}."
    if action == "focus":
        return True, f"Focused {label}."
    return False, f'Unknown window action "{goal}".'


def open_steam(target: str) -> tuple[bool, str]:
    key = _norm(target) or "settings"
    url = None
    for name, steam_url in _STEAM_PAGES.items():
        if name in key or key in name:
            url = steam_url
            break
    if url is None:
        url = "steam://open/settings" if "setting" in key else None
    if url is None:
        return False, f'Unknown Steam page "{target}".'
    session.popen(["steam", url])
    page = target or "settings"
    return True, f"Opening Steam {page}."


def _desktop_dirs() -> list[str]:
    home = config.HOME
    return [
        os.path.join(home, ".local", "share", "applications"),
        os.path.join(home, ".local", "share", "flatpak", "exports", "share", "applications"),
        "/usr/share/applications",
        "/var/lib/flatpak/exports/share/applications",
    ]


def installed_apps() -> list[dict]:
    found = {}
    for directory in _desktop_dirs():
        for path in glob.glob(os.path.join(directory, "*.desktop")):
            name, kinds = "", []
            skip = False
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as handle:
                    for line in handle:
                        if line.startswith("Name=") and not name:
                            name = line.split("=", 1)[1].strip()
                        if line.startswith(("GenericName=", "Categories=")):  # KCalc is "Scientific Calculator"
                            kinds += re.split(r"[;\s]+", line.split("=", 1)[1].strip().lower())
                        if line.strip() in _SKIP_DESKTOP:
                            skip = True
            except OSError:
                continue
            if skip or not name:
                continue
            desktop_id = os.path.splitext(os.path.basename(path))[0]
            found[desktop_id] = {"id": desktop_id, "name": name, "path": path, "kinds": kinds}
    return sorted(found.values(), key=lambda app: app["name"].lower())


# An app said by its job: the one the user chose for it in the system, whatever other programs are called.
_JOBS = {"browser": "x-scheme-handler/https", "web browser": "x-scheme-handler/https", "internet browser": "x-scheme-handler/https",
         "internet": "x-scheme-handler/https", "file manager": "inode/directory", "file explorer": "inode/directory",
         "file browser": "inode/directory", "mail": "x-scheme-handler/mailto", "email": "x-scheme-handler/mailto",
         "mail app": "x-scheme-handler/mailto", "mail program": "x-scheme-handler/mailto"}


def _default_app(said: str) -> dict | None:
    mime = _JOBS.get(re.sub(r"^(?:(?:the|my|a|an|default) )+", "", _norm(said)))
    if not mime:
        return None
    try:
        chosen = _run(["xdg-mime", "query", "default", mime], timeout=4).stdout.strip().removesuffix(".desktop")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return next((a for a in installed_apps() if a["id"] == chosen), None)


def resolve_app(said: str) -> dict | None:
    if not said.strip():
        return None
    exact = next((a for a in installed_apps() if _norm(a["name"]) == _norm(said)), None)
    if exact is not None:  # on GNOME there is an app called just "Settings" or "Files"
        return exact
    default = _default_app(said)
    if default is not None:
        return default
    query = _APP_ALIASES.get(_norm(said), said).strip()
    q = _norm(query)
    best = None
    best_score = 0.0
    skip_legcord = q == "discord" or _norm(said) in ("discord", "legcord")
    for app in installed_apps():
        hay = f"{_norm(app['name'])} {_norm(app['id'])}"
        if skip_legcord and "legcord" in hay:
            continue
        name = _norm(app["name"])
        desktop_id = _norm(app["id"].replace(".", " "))
        score = max(
            difflib.SequenceMatcher(None, q, name).ratio(),
            difflib.SequenceMatcher(None, q, desktop_id).ratio(),
        )
        if q == name or re.search(rf"\b{re.escape(q)}\b", name) or re.search(rf"\b{re.escape(name)}\b", q):
            score += 0.5
        elif q in name or name in q:  # only part of a word: "settings" is System Settings before KDebugSettings
            score = max(score + 0.1, 0.56)
        elif q in (app.get("kinds") or []):  # "calculator", "terminal": said by what it is, not by its name
            score = max(score, 0.56)
        if score > best_score:
            best, best_score = app, score
    if best is None or best_score < 0.55:
        return None
    return best


def open_app(said: str) -> tuple[bool, str]:
    app = resolve_app(said)
    if app is None:
        return False, f'No installed app matches "{said}".'
    try:
        session.popen(["gtk-launch", app["id"]])
    except OSError:
        return False, f"Could not start {app['name']}."
    time.sleep(0.4)
    if session.session() != "gamescope":
        try:
            window_action("focus", app["name"])
        except Exception:
            log.info("started %s; window focus skipped", app["name"])
    return True, f"Opening {app['name']}."


def focus_app(said: str) -> bool:
    try:
        ok, _message = window_action("focus", said)
        return ok
    except Exception:
        return False


def screen_size() -> tuple[int, int]:
    raw = kwin_script(
        """
        const g = workspace.virtualScreenGeometry;
        report({width: Number(g.width || 0), height: Number(g.height || 0)});
        """
    )
    data = json.loads(raw)
    return int(data.get("width") or 0), int(data.get("height") or 0)


def find_window(app: str) -> dict | None:
    matches = _match_windows(app, list_windows())
    return matches[0] if matches else None


def click_window(app: str, fx: float, fy: float) -> bool:
    """Click a point inside an app window. fx/fy are 0..1 of that window."""
    from voicepilot.control.uinput import devices

    window = find_window(app)
    if not window or window.get("minimized"):
        if not focus_app(app):
            return False
        time.sleep(0.25)
        window = find_window(app)
    if not window:
        return False
    screen_w, screen_h = screen_size()
    if screen_w <= 0 or screen_h <= 0 or window.get("width", 0) <= 0:
        return False
    x = window["x"] + window["width"] * min(1.0, max(0.0, fx))
    y = window["y"] + window["height"] * min(1.0, max(0.0, fy))
    devices.click(x / screen_w, y / screen_h)
    return True
