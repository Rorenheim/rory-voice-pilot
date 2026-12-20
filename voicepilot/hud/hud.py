"""Rory's progress pill: a small always-on-top window, its own process.

Run as `python3 -m voicepilot.hud.hud SOCKET`. The daemon (hud/client.py) starts it and
writes JSON lines to the unix socket:

    {"stage": "thinking", "title": "open cuphead", "detail": "", "step": 0, "steps": 0, "finished": false}
    {"stage": "listening"}            # before a task exists
    {"stage": "hide"}

In Game Mode the window sets GAMESCOPE_EXTERNAL_OVERLAY so gamescope draws it above the game
(the same mechanism mangoapp uses). On the desktop it is a keep-above notification window.
Clicks pass through it. It exits after IDLE_EXIT_S without messages, so it costs nothing
between commands.
"""

from __future__ import annotations

import json
import math
import os
import socket
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402
import cairo  # noqa: E402

IDLE_EXIT_S = 60
HIDE_AFTER_DONE_S = 2.5
WIDTH, HEIGHT = 520, 44

COLORS = {
    "listening": (0.93, 0.27, 0.27),
    "transcribing": (0.98, 0.70, 0.20),
    "thinking": (0.40, 0.62, 1.00),
    "acting": (0.40, 0.62, 1.00),
    "looking": (0.70, 0.50, 1.00),
    "speaking": (0.30, 0.80, 0.75),
    "done": (0.30, 0.82, 0.45),
    "failed": (0.93, 0.27, 0.27),
}
LABELS = {
    "listening": "Listening…", "transcribing": "Hearing…", "thinking": "Thinking…",
    "acting": "Working…", "looking": "Looking at the screen…", "speaking": "Speaking…",
}


def _set_gamescope_overlay(window: Gtk.Window) -> bool:
    """Mark the X11 window as a gamescope external overlay. False if not on X11 or no Xlib."""
    try:
        from Xlib import Xatom, display as xdisplay
    except ImportError:
        return False
    gdk_window = window.get_window()
    if gdk_window is None or not hasattr(gdk_window, "get_xid"):
        return False
    try:
        dpy = xdisplay.Display(os.environ.get("DISPLAY"))
        win = dpy.create_resource_object("window", gdk_window.get_xid())
        atom = dpy.intern_atom("GAMESCOPE_EXTERNAL_OVERLAY")
        win.change_property(atom, Xatom.CARDINAL, 32, [1])
        dpy.flush()
        dpy.close()
        return True
    except Exception as exc:  # noqa: BLE001 - the pill still works as a plain window
        print(f"hud: overlay atom failed: {exc}", file=sys.stderr)
        return False


class Pill(Gtk.Window):
    def __init__(self, gamescope: bool):
        super().__init__(type=Gtk.WindowType.POPUP if gamescope else Gtk.WindowType.TOPLEVEL)
        self.gamescope = gamescope
        self.state: dict = {}
        self.shown_at = 0.0
        self.phase = 0.0
        self.hide_source = 0
        self.scale = 1.0
        self.set_title("Rory")
        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_accept_focus(False)
        self.set_focus_on_map(False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        visual = self.get_screen().get_rgba_visual()
        if visual is not None:
            self.set_visual(visual)
        self.connect("draw", self._draw)
        self.connect("realize", self._realized)
        self._place()

    def _place(self) -> None:
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        geo = monitor.get_geometry()
        self.scale = min(2.0, max(1.0, geo.height / 1440))  # 1.5 on 4K, 1.0 up to 1440p
        width, height = int(WIDTH * self.scale), int(HEIGHT * self.scale)
        self.set_size_request(width, height)
        self.resize(width, height)
        self.move(geo.x + (geo.width - width) // 2, geo.y + max(16, geo.height // 40))

    def _realized(self, *_args) -> None:
        gdk_window = self.get_window()
        gdk_window.input_shape_combine_region(cairo.Region(), 0, 0)  # click-through
        if self.gamescope:
            _set_gamescope_overlay(self)

    # ---- drawing
    def _text(self) -> tuple[str, str]:
        stage = self.state.get("stage", "")
        title = (self.state.get("title") or "").strip()
        detail = (self.state.get("detail") or "").strip()
        if stage in ("done", "failed"):
            main = detail or ("Done" if stage == "done" else "Failed")
            return main, title
        main = detail or LABELS.get(stage, "Working…")
        steps = int(self.state.get("steps") or 0)
        if steps:
            main = f"{main}  {int(self.state.get('step') or 0)}/{steps}"
        return main, title

    def _draw(self, _widget, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.scale(self.scale, self.scale)
        w, h, r = WIDTH, HEIGHT, HEIGHT / 2
        cr.new_sub_path()
        cr.arc(w - r, r, r, -math.pi / 2, math.pi / 2)
        cr.arc(r, r, r, math.pi / 2, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(0.08, 0.09, 0.11, 0.90)
        cr.fill_preserve()
        cr.set_line_width(1.2)
        cr.set_source_rgba(1, 1, 1, 0.22)
        cr.stroke()

        stage = self.state.get("stage", "")
        red, green, blue = COLORS.get(stage, (0.6, 0.6, 0.6))
        pulse = 1.0
        if stage in ("listening", "transcribing", "thinking", "acting", "looking", "speaking"):
            pulse = 0.55 + 0.45 * (0.5 + 0.5 * math.sin(self.phase))
        cr.set_source_rgba(red, green, blue, pulse)
        cr.arc(r, r, 7, 0, 2 * math.pi)
        cr.fill()

        main, title = self._text()
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(15)
        x = r + 18
        cr.set_source_rgba(1, 1, 1, 0.95)
        prefix = "Rory · "
        cr.move_to(x, h / 2 + 5)
        cr.show_text(prefix)
        x += cr.text_extents(prefix).x_advance
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        room = w - x - r
        text = main
        if title and title.lower() not in main.lower() and stage not in ("listening",):
            text = f"{main} — {title}"
        while text and cr.text_extents(text).x_advance > room:
            text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
        cr.move_to(x, h / 2 + 5)
        cr.show_text(text)
        return False

    def _tick(self) -> bool:
        if not self.get_visible():
            return False
        self.phase += 0.35
        self.queue_draw()
        return True

    # ---- state
    def update(self, state: dict) -> None:
        if self.hide_source:
            GLib.source_remove(self.hide_source)
            self.hide_source = 0
        if state.get("stage") == "hide":
            self.hide()
            return
        self.state = state
        if not self.get_visible():
            self._place()
            self.show_all()
            GLib.timeout_add(60, self._tick)
        self.queue_draw()
        if state.get("finished") or state.get("stage") in ("done", "failed"):
            self.hide_source = GLib.timeout_add(int(HIDE_AFTER_DONE_S * 1000), self._auto_hide)

    def _auto_hide(self) -> bool:
        self.hide_source = 0
        self.hide()
        return False


class Server:
    def __init__(self, path: str, pill: Pill):
        self.pill = pill
        self.last = time.monotonic()
        self.buffers: dict[int, bytes] = {}
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        os.chmod(path, 0o600)
        self.sock.listen(4)
        self.sock.setblocking(False)
        self.path = path
        GLib.io_add_watch(self.sock.fileno(), GLib.IO_IN, self._accept)
        GLib.timeout_add_seconds(5, self._idle_check)

    def _accept(self, *_args) -> bool:
        try:
            conn, _ = self.sock.accept()
        except BlockingIOError:
            return True
        conn.setblocking(False)
        self.buffers[conn.fileno()] = b""
        GLib.io_add_watch(conn.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._read, conn)
        return True

    def _read(self, fd, condition, conn) -> bool:
        try:
            chunk = conn.recv(65536)
        except BlockingIOError:
            return True
        except OSError:
            chunk = b""
        if not chunk:
            self.buffers.pop(fd, None)
            conn.close()
            return False
        data = self.buffers.get(fd, b"") + chunk
        *lines, rest = data.split(b"\n")
        self.buffers[fd] = rest
        for line in lines:
            if not line.strip():
                continue
            try:
                self.pill.update(json.loads(line))
                self.last = time.monotonic()
            except ValueError:
                continue
        return True

    def _idle_check(self) -> bool:
        if not self.pill.get_visible() and time.monotonic() - self.last > IDLE_EXIT_S:
            self.close()
            Gtk.main_quit()
            return False
        return True

    def close(self) -> None:
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: hud.py SOCKET [--gamescope]", file=sys.stderr)
        return 2
    pill = Pill(gamescope="--gamescope" in argv)
    server = Server(argv[1], pill)
    try:
        Gtk.main()
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
