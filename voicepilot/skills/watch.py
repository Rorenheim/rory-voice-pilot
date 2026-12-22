"""Watch and learn: record a user demonstration, name it, and reuse it later.

Only between "Start recording" and "End recording". Besides the input it notes which apps were opened and used, and which
control was pressed in each (skills/macros.py turns that into steps that find the control again). What is typed into a
password field is never written down."""

from __future__ import annotations

import difflib
import json
import logging
import os
import re
import selectors
import shutil
import subprocess
import threading
import time

import evdev
from evdev import ecodes as e

from voicepilot.core import config, events
from voicepilot.skills import desktop, games
from voicepilot.perceive import screen

log = logging.getLogger("voicepilot")

DIR = os.path.join(config.HOME, ".local", "share", "voice-pilot", "watch")
SESSIONS = os.path.join(DIR, "sessions")
COMMANDS = os.path.join(DIR, "commands.json")
_KEEP_SESSIONS = 20
_MAX_RECORD_S = 300.0
_SHOT_EVERY_S = 1.2
_MAX_SHOTS = 120
_APP_EVERY_S = 0.5
_SHELL = {"plasmashell", "krunner", "org.kde.plasmashell", "org.kde.krunner", ""}   # the desktop itself, not an app
_MAX_EVENTS = 4000
_MATCH = 0.74

_lock = threading.Lock()
_recorder: "Recorder | None" = None
_pending: dict | None = None


def _now_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).strip()


def _code_name(code: int) -> str:
    name = e.KEY.get(code) or e.BTN.get(code) or str(code)
    if isinstance(name, (list, tuple)):
        name = name[0]
    return str(name)


def status() -> dict:
    with _lock:
        rec = _recorder
        pending = dict(_pending) if _pending else None
    recording = bool(rec and rec.active)
    return {
        "state": "recording" if recording else ("ready" if pending else "idle"),
        "session": (rec.session_id if rec else None) or (pending or {}).get("id"),
        "shots": rec.shots if rec else (pending or {}).get("shots", 0),
        "events": rec.event_count if rec else (pending or {}).get("events", 0),
        "command": (pending or {}).get("command") or "",
        "learned": len(load_commands()),
        "sessions": _session_count(),
        "screenshots": _screenshot_count(),
    }


def _session_count() -> int:
    try:
        return len([name for name in os.listdir(SESSIONS) if os.path.isdir(os.path.join(SESSIONS, name))])
    except OSError:
        return 0


def _screenshot_count() -> int:
    total = 0
    try:
        for name in os.listdir(SESSIONS):
            folder = os.path.join(SESSIONS, name)
            if not os.path.isdir(folder):
                continue
            total += len([item for item in os.listdir(folder) if item.endswith(".png")])
    except OSError:
        return total
    return total


def load_commands() -> list[dict]:
    try:
        with open(COMMANDS, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data.get("commands", []) if isinstance(data, dict) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_commands(commands: list[dict]) -> None:
    os.makedirs(DIR, exist_ok=True)
    tmp = COMMANDS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump({"commands": commands[-40:]}, handle, indent=2)
    os.replace(tmp, COMMANDS)


def _system_snapshot() -> dict:
    snap = {
        "time": time.time(),
        "session": screen.session(),
        "games": games.running(),
        "windows": [],
        "cursor": None,
        "volume": None,
    }
    if snap["session"] != "gamescope":
        try:
            snap["windows"] = [
                {"cls": w.get("cls"), "caption": w.get("caption"), "minimized": w.get("minimized")}
                for w in desktop.list_windows()[:20]
            ]
        except Exception:
            pass
    try:
        snap["volume"] = desktop.volume_percent()
    except Exception:
        pass
    if snap["session"] == "gamescope":
        return snap
    snap["cursor"] = _cursor()
    return snap


def _cursor() -> dict | None:
    if screen.session() == "gamescope":
        return None
    try:
        raw = desktop.kwin_script(
            """
            const g = workspace.virtualScreenGeometry || {};
            const c = workspace.cursorPos || {};
            report({
              x: Number(c.x || 0), y: Number(c.y || 0),
              width: Number(g.width || 0), height: Number(g.height || 0)
            });
            """
        )
        return json.loads(raw)
    except Exception:
        return None


def _front() -> dict | None:
    """The app in front now: {"app": class, "title", and where its window is as x, y, width, height}."""
    if screen.session() == "gamescope":
        running = games.running()
        return {"app": str(running[0].get("name") or ""), "title": "", "game": True} if running else {"app": "steam", "title": ""}
    window = next((w for w in desktop.list_windows() if w.get("active")), None)
    if window is None or window.get("cls") in _SHELL:
        return {"app": "", "title": "", "shell": True}     # the panel, the launcher or nothing has the focus
    return {"app": window.get("cls") or "", "title": window.get("caption") or "",
            **{k: window.get(k) for k in ("x", "y", "width", "height")}}


def _without_secrets(inputs: list[dict], secret: list[tuple[float, float]]) -> list[dict]:
    """The input without the keys pressed while a password field had the focus: from the click or Tab that went there."""
    out = list(inputs)
    for begin, end in secret:
        starts = [i["t"] for i in out if i["t"] <= begin and (i["kind"] == "click" or i.get("code") == "KEY_TAB")]
        begin = max(starts) if starts else begin - 2.0
        keys = [i for i in out if i["kind"] == "key" and str(i.get("code", "")).startswith("KEY_") and begin < i["t"] <= end]
        if not keys:
            continue
        at = out.index(keys[0])
        out = [i for i in out if i not in keys]
        out.insert(at, {"kind": "secret", "t": keys[0]["t"]})
    return out


def _journal(since: float, until: float) -> list[str]:
    lines: list[str] = []
    for extra in (["--user"], []):
        try:
            proc = subprocess.run(
                ["journalctl", *extra, "--since", f"@{int(since)}", "--until", f"@{int(until) + 1}",
                 "-o", "short-iso", "--no-pager", "-n", "80"],
                capture_output=True, text=True, timeout=6,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            tag = "user" if extra else "system"
            for line in proc.stdout.splitlines()[-40:]:
                lines.append(f"{tag}: {line}")
    return lines[-80:]


def _trim_sessions() -> None:
    try:
        names = sorted(os.listdir(SESSIONS))
    except OSError:
        return
    used = {os.path.basename(c.get("dir") or "") for c in load_commands()}
    for name in [n for n in names if n not in used][:-_KEEP_SESSIONS]:
        shutil.rmtree(os.path.join(SESSIONS, name), ignore_errors=True)


class Recorder:
    def __init__(self):
        self.session_id = _now_id()
        self.dir = os.path.join(SESSIONS, self.session_id)
        self.active = False
        self.started = 0.0
        self.shots = 0
        self.event_count = 0
        self._stop = threading.Event()
        self._events: list[dict] = []
        self._shot_meta: list[dict] = []
        self._threads: list[threading.Thread] = []
        self._last_rel = 0.0
        self._rel = [0, 0, 0]
        self._abs_last: dict[tuple[str, int], int] = {}
        self._routes: list[dict] = []
        self._apps: list[dict] = []                      # which app was in front, from when on
        self._secret: list[tuple[float, float]] = []     # while a password field had the focus

    def start(self) -> dict:
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.active = True
        self.started = time.time()
        start = _system_snapshot()
        with open(os.path.join(self.dir, "start.json"), "w", encoding="utf-8") as handle:
            json.dump(start, handle, indent=2)
        self._threads = [
            threading.Thread(target=self._shot_loop, name="watch-shots", daemon=True),
            threading.Thread(target=self._input_loop, name="watch-input", daemon=True),
            threading.Thread(target=self._route_loop, name="watch-routes", daemon=True),
            threading.Thread(target=self._app_loop, name="watch-apps", daemon=True),
            threading.Thread(target=self._secret_loop, name="watch-secret", daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        events.emit("info", "Watching. Do the action, then press End command.")
        return {"id": self.session_id, "state": "recording"}

    def stop(self) -> dict:
        self._stop.set()
        self.active = False
        for thread in self._threads:
            thread.join(timeout=1.0)  # loops wait on _stop; a screenshot in flight is left to finish
        ended = time.time()
        end = _system_snapshot()
        self._events = _without_secrets(self._events, self._secret)
        logs = _journal(self.started, ended)
        how = self._summarize(end, logs)
        session = {
            "id": self.session_id,
            "started": self.started,
            "ended": ended,
            "shots": self.shots,
            "events": self.event_count,
            "start": self._read_json("start.json"),
            "end": end,
            "inputs": self._events,
            "routes": self._routes,
            "apps": self._apps,
            "screens": self._shot_meta,
            "logs": logs,
            "how": how,
        }
        with open(os.path.join(self.dir, "session.json"), "w", encoding="utf-8") as handle:
            json.dump(session, handle, indent=2)
        _trim_sessions()
        events.emit("info", "Recording stopped. Press Explain and say the command for this.")
        return session

    def _read_json(self, name: str) -> dict:
        try:
            with open(os.path.join(self.dir, name), "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _add_event(self, item: dict) -> None:
        if self.event_count >= _MAX_EVENTS:
            return
        item["t"] = round(time.time() - self.started, 3)
        self._events.append(item)
        self.event_count += 1

    def _shot_loop(self) -> None:
        last_digest = ""
        while not self._stop.is_set() and time.time() - self.started < _MAX_RECORD_S:
            if self.shots >= _MAX_SHOTS:
                self._stop.wait(_SHOT_EVERY_S)
                continue
            path = os.path.join(self.dir, f"shot-{self.shots:03d}.png")
            try:
                digest = screen.save_preview(path)
            except Exception:
                log.exception("watch screenshot failed")
                self._stop.wait(_SHOT_EVERY_S)
                continue
            if digest != last_digest or self.shots == 0:
                self._shot_meta.append({"file": os.path.basename(path), "hash": digest,
                                        "t": round(time.time() - self.started, 3)})
                self.shots += 1
                last_digest = digest
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass
            if self._stop.wait(_SHOT_EVERY_S):
                break
        if time.time() - self.started >= _MAX_RECORD_S:
            events.emit("info", "Recording reached five minutes and will stop.")
            self._stop.set()

    def _route_loop(self) -> None:
        """Steam UI pages visited (Game Mode navigation is invisible to evdev)."""
        from voicepilot.skills import steamui

        last = None
        while not self._stop.is_set():
            route = steamui.current_route()
            if route and route != last:
                self._routes.append({"route": route, "t": round(time.time() - self.started, 3)})
                last = route
            self._stop.wait(0.3)

    def _app_loop(self) -> None:
        """Which app is in front, and where its window is; one entry per change."""
        last = None
        while not self._stop.is_set():
            try:
                now = _front()
            except Exception:  # noqa: BLE001 - the clicks are still recorded
                now = None
            if now and (last is None or any(now.get(k) != last.get(k) for k in {*now, *last} if k != "title")):
                self._apps.append({**now, "t": round(time.time() - self.started, 3)})
                last = now
            self._stop.wait(_APP_EVERY_S)

    def _secret_loop(self) -> None:
        from voicepilot.integrations import text_focus

        since = None
        while not self._stop.is_set():
            now = round(time.time() - self.started, 3)
            try:
                hidden = bool(text_focus.focused().get("password"))
            except Exception:  # noqa: BLE001
                hidden = False
            if hidden and since is None:
                since = now
            elif not hidden and since is not None:
                self._secret.append((since, round(time.time() - self.started, 3)))
                since = None
            self._stop.wait(0.4)
        if since is not None:
            self._secret.append((since, float("inf")))

    def _input_loop(self) -> None:
        sel = selectors.DefaultSelector()
        devices: dict[str, evdev.InputDevice] = {}

        def rescan() -> None:
            paths = set(evdev.list_devices())
            for path in list(devices):
                if path not in paths:
                    dev = devices.pop(path)
                    try:
                        sel.unregister(dev)
                    except (KeyError, ValueError):
                        pass
                    try:
                        dev.close()
                    except OSError:
                        pass
            for path in paths - set(devices):
                try:
                    dev = evdev.InputDevice(path)
                except OSError:
                    continue
                caps = dev.capabilities()
                if dev.name.startswith("voice-pilot") or not (
                    e.EV_KEY in caps or e.EV_REL in caps or e.EV_ABS in caps
                ):
                    dev.close()
                    continue
                devices[path] = dev
                sel.register(dev, selectors.EVENT_READ)

        last_scan = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_scan > 3:
                    rescan()
                    last_scan = now
                try:
                    ready = sel.select(timeout=0.4)
                except OSError:
                    ready = []
                for key, _mask in ready:
                    dev = key.fileobj
                    try:
                        batch = list(dev.read())
                    except (BlockingIOError, OSError):
                        continue
                    for event in batch:
                        self._on_input(dev, event)
                self._flush_rel()
        finally:
            for dev in devices.values():
                try:
                    sel.unregister(dev)
                except (KeyError, ValueError):
                    pass
                try:
                    dev.close()
                except OSError:
                    pass

    def _on_input(self, dev: evdev.InputDevice, event) -> None:
        if event.type == e.EV_KEY and event.value in (0, 1):
            item = {
                "kind": "key",
                "device": dev.name,
                "code": _code_name(event.code),
                "down": event.value == 1,
            }
            if event.value == 1 and event.code in (e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_TOUCH):
                item["kind"] = "click"
                try:
                    item["cursor"] = _cursor()
                except Exception:
                    pass
            self._add_event(item)
        elif event.type == e.EV_REL and event.code in (e.REL_X, e.REL_Y, e.REL_WHEEL):
            if event.code == e.REL_X:
                self._rel[0] += event.value
            elif event.code == e.REL_Y:
                self._rel[1] += event.value
            else:
                self._rel[2] += event.value
        elif event.type == e.EV_ABS:
            prev = self._abs_last.get((dev.name, event.code))
            if prev is not None and abs(event.value - prev) < 8:
                return
            self._abs_last[(dev.name, event.code)] = event.value
            name = e.ABS.get(event.code) or str(event.code)
            if isinstance(name, (list, tuple)):
                name = name[0]
            self._add_event({"kind": "axis", "device": dev.name, "code": str(name), "value": int(event.value)})

    def _flush_rel(self) -> None:
        now = time.monotonic()
        if now - self._last_rel < 0.08:
            return
        dx, dy, wheel = self._rel
        if dx or dy or wheel:
            self._add_event({"kind": "move", "dx": dx, "dy": dy, "wheel": wheel})
            self._rel = [0, 0, 0]
        self._last_rel = now

    def _summarize(self, end: dict, logs: list[str]) -> str:
        start = self._read_json("start.json")
        steps = []
        for item in self._events:
            kind = item.get("kind")
            if kind == "secret":
                steps.append("typed a password (not recorded)")
            elif kind == "key" and item.get("down"):
                steps.append(f"press {item.get('code')}")
            elif kind == "click" and item.get("down"):
                cursor = item.get("cursor") or {}
                where = ""
                if cursor.get("width") and cursor.get("height"):
                    where = f" at ({int(1000 * cursor.get('x', 0) / cursor['width'])},{int(1000 * cursor.get('y', 0) / cursor['height'])})"
                steps.append(f"click {item.get('code')}{where}")
            elif kind == "move" and item.get("wheel"):
                steps.append(f"scroll {item.get('wheel')}")
            elif kind == "axis" and str(item.get("code", "")).startswith("ABS_"):
                steps.append(f"{item.get('code')}={item.get('value')}")
        compact = []
        for step in steps:
            if compact and compact[-1] == step and step.startswith("ABS_"):
                continue
            compact.append(step)
        start_wins = [w.get("caption") for w in (start.get("windows") or []) if w.get("caption")][:8]
        end_wins = [w.get("caption") for w in (end.get("windows") or []) if w.get("caption")][:8]
        games_now = [g.get("name") for g in (end.get("games") or start.get("games") or [])]
        lines = [
            f"Session: {start.get('session') or screen.session()}",
            f"Games: {', '.join(games_now) or 'none'}",
            f"Apps used: {', '.join(dict.fromkeys(a['app'] for a in self._apps if a['app'])) or 'unknown'}",
            f"Windows at start: {', '.join(start_wins) or 'unknown'}",
            f"Windows at end: {', '.join(end_wins) or 'unknown'}",
            "User actions: " + (" -> ".join(compact[:40]) or "no button presses recorded"),
            f"Screenshots kept: {self.shots}",
        ]
        if logs:
            lines.append("Recent logs: " + " | ".join(logs[-6:]))
        return "\n".join(lines)


def start() -> dict:
    global _recorder, _pending
    with _lock:
        if _recorder and _recorder.active:
            raise ValueError("Already recording.")
        _pending = None
        rec = Recorder()
        _recorder = rec
    return rec.start()


def stop() -> dict:
    global _recorder, _pending
    with _lock:
        rec = _recorder
        if rec is None or not rec.active:
            raise ValueError("Nothing is recording.")
    session = rec.stop()
    pending = {
        "id": session["id"],
        "dir": rec.dir,
        "shots": session["shots"],
        "events": session["events"],
        "how": session["how"],
        "screens": session["screens"],
        "command": "",
    }
    with _lock:
        _pending = pending
        _recorder = rec
    return {"id": session["id"], "state": "ready", "shots": session["shots"],
            "events": session["events"], "how": session["how"]}


def pending() -> dict | None:
    with _lock:
        return dict(_pending) if _pending else None


def clear() -> dict:
    """Delete learned commands, demonstration sessions, and their screenshots."""
    global _recorder, _pending
    with _lock:
        rec = _recorder
        _recorder = None
        _pending = None
    if rec and rec.active:
        try:
            rec.stop()
        except Exception:
            log.exception("could not stop watch recording before clear")
    try:
        os.remove(COMMANDS)
    except OSError:
        pass
    if os.path.isdir(SESSIONS):
        shutil.rmtree(SESSIONS, ignore_errors=True)
    os.makedirs(SESSIONS, exist_ok=True)
    events.emit("info", "Cleared recorded commands and screenshots.")
    return status()


def save_command(text: str) -> dict:
    global _pending
    phrase = (text or "").strip()
    if not phrase:
        raise ValueError("Say the command for this demonstration.")
    with _lock:
        demo = dict(_pending) if _pending else None
    if not demo:
        raise ValueError("Record a demonstration first with Start command and End command.")
    commands = [c for c in load_commands() if _norm(c.get("command") or "") != _norm(phrase)]
    entry = {
        "command": phrase,
        "id": demo["id"],
        "dir": demo["dir"],
        "how": demo.get("how") or "",
        "screens": demo.get("screens") or [],
        "time": int(time.time()),
    }
    try:
        from voicepilot.skills import macros

        with open(os.path.join(demo["dir"], "session.json"), "r", encoding="utf-8") as handle:
            entry["macro"] = macros.compile_session(demo["dir"], json.load(handle))
    except Exception:  # noqa: BLE001 - compiled on first use instead
        log.exception("macro compile failed")
    for old in load_commands():                           # taught again: the old recording is of no more use
        if _norm(old.get("command") or "") == _norm(phrase):
            shutil.rmtree(old.get("dir") or os.devnull, ignore_errors=True)
    commands.append(entry)
    _save_commands(commands)
    with _lock:
        _pending = None
    return entry


_STOP = {"the", "my", "a", "an", "to", "on", "in", "of", "for", "and", "please", "now", "me", "up", "it", "this"}


def _words_agree(a: str, b: str) -> bool:
    """Every content word on each side has a near twin on the other ("store" is not "settings")."""
    aw = [w for w in a.split() if w not in _STOP]
    bw = [w for w in b.split() if w not in _STOP]

    def covered(words, other):
        return all(any(difflib.SequenceMatcher(None, w, o).ratio() >= 0.8 for o in other) for w in words)

    return bool(aw and bw) and covered(aw, bw) and covered(bw, aw)


def _score(said: str, phrase: str) -> float:
    a, b = _norm(said), _norm(phrase)
    if not a or not b or not _words_agree(a, b):
        return 0.0
    if a == b or a in b or b in a:
        return 1.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    aw, bw = set(a.split()), set(b.split())
    if aw and bw:
        ratio = max(ratio, len(aw & bw) / len(aw | bw))
    return ratio


def match(text: str) -> dict | None:
    """Learned command for these words, by fuzzy match only: never a model call, so it can
    run before every command without adding latency."""
    commands = load_commands()
    if not commands:
        return None
    best_score, best = max(((_score(text, c.get("command") or ""), c) for c in commands), key=lambda p: p[0])
    return best if best_score >= _MATCH else None
