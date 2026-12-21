"""Feeds the progress pill (hud/hud.py) from the daemon.

update() never blocks a task: states go into a queue, and one worker thread starts the HUD
process when needed (in the live session: Game Mode or the desktop), connects to its unix
socket and writes JSON lines. Only the newest state matters, so a backlog is collapsed.
If the HUD cannot start, visible() is False and the plugin falls back to toasts.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time

from voicepilot.core import config

log = logging.getLogger("voicepilot")

RETRY_AFTER_FAIL_S = 60


def _socket_path() -> str:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(runtime, "rory-hud.sock")


class _Hud:
    def __init__(self):
        self.queue: queue.Queue = queue.Queue()
        self.proc: subprocess.Popen | None = None
        self.conn: socket.socket | None = None
        self.mode = ""
        self.failed_at = 0.0
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.note_shown = False

    # ---- public
    def enabled(self) -> bool:
        return bool(config.load().get("hud", True))

    def visible(self) -> bool:
        """True when the HUD shows progress, so toasts and notifications are not needed."""
        if not self.enabled():
            return False
        if self.proc is not None and self.proc.poll() is None:
            return True
        return time.monotonic() - self.failed_at > RETRY_AFTER_FAIL_S  # will (re)start on demand

    def update(self, state: dict) -> None:
        if not self.enabled():
            return
        self.queue.put(state)
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._worker, daemon=True, name="hud")
                self.thread.start()

    def stop(self) -> None:
        self._disconnect()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None

    # ---- worker
    def _worker(self) -> None:
        while True:
            try:
                state = self.queue.get(timeout=30)
            except queue.Empty:
                return
            batch = [state]
            while True:
                try:
                    batch.append(self.queue.get_nowait())
                except queue.Empty:
                    break
            # note messages are all sent, in order; of the progress states only the newest matters
            progress = [st for st in batch if not str(st.get("stage", "")).startswith("note")]
            keep = [st for st in batch if str(st.get("stage", "")).startswith("note")] + progress[-1:]
            for state in keep:
                try:
                    self._send(state)
                except Exception as exc:  # noqa: BLE001 - the HUD is optional
                    log.debug("hud: %s", exc)

    def _send(self, state: dict) -> None:
        line = (json.dumps(state) + "\n").encode()
        for _attempt in range(2):
            if not self._ensure():
                return
            try:
                self.conn.sendall(line)
                return
            except OSError:
                self._disconnect()

    def _ensure(self) -> bool:
        from voicepilot.control import session

        mode = session.session()
        if mode != self.mode:
            self.stop()
            self.mode = mode
        if self.conn is not None and self.proc is not None and self.proc.poll() is None:
            return True
        self._disconnect()
        if self.proc is None or self.proc.poll() is not None:
            if time.monotonic() - self.failed_at < RETRY_AFTER_FAIL_S:
                return False
            if not self._spawn(mode, session):
                self.failed_at = time.monotonic()
                return False
        path = _socket_path()
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                break
            try:
                conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                conn.connect(path)
                self.conn = conn
                return True
            except OSError:
                conn.close()
                time.sleep(0.05)
        log.warning("hud: could not connect; falling back to notifications")
        self.stop()
        self.failed_at = time.monotonic()
        return False

    def _spawn(self, mode: str, session) -> bool:
        env = session.env()
        env["GDK_BACKEND"] = "x11"  # X11 (Xwayland) lets the pill stay on top and place itself
        env.pop("WAYLAND_DISPLAY", None)
        env["NO_AT_BRIDGE"] = "1"
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env["PYTHONPATH"] = root
        env["RORY_HUD_OWNER"] = str(os.getpid())  # the HUD quits when this process is gone
        argv = [sys.executable, "-m", "voicepilot.hud.hud", _socket_path()]
        if mode == "gamescope":
            argv.append("--gamescope")
        try:
            self.proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                         start_new_session=True)
        except OSError as exc:
            log.warning("hud: cannot start: %s", exc)
            return False
        log.info("hud: started on %s (DISPLAY=%s)", mode, env.get("DISPLAY"))
        return True

    def _disconnect(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            except OSError:
                pass
        self.conn = None


_hud = _Hud()


def visible() -> bool:
    return _hud.visible()


def update(state: dict) -> None:
    _hud.update(state)


def listening() -> None:
    _hud.update({"stage": "listening", "title": "", "detail": "", "finished": False})


def hide() -> None:
    _hud.update({"stage": "hide"})


def show_note(title: str, body: str) -> None:
    """A note card under the pill; it stays until hide_note()."""
    _hud.note_shown = True
    _hud.update({"stage": "note", "title": title, "body": body})


def hide_note() -> None:
    _hud.note_shown = False
    _hud.update({"stage": "note_hide"})


def note_page(delta: int) -> None:
    _hud.update({"stage": "note_page", "delta": int(delta)})


def note_visible() -> bool:
    proc = _hud.proc
    return _hud.note_shown and proc is not None and proc.poll() is None


def stop() -> None:
    _hud.stop()
