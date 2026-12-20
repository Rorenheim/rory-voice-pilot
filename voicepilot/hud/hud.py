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
HIDE_AFTER_DONE_S = 3.0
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


WIDTH, HEIGHT = 640, 72          # window (unscaled); the pill is drawn inside it, centered
PILL_H = 56
MIN_W, MAX_W = 200, 620

WHITE = (1.0, 1.0, 1.0)
RED = (0.843, 0.098, 0.129)      # Nothing red
ACCENT = {"listening": RED, "failed": RED}
LABELS = {
    "listening": "LISTENING", "transcribing": "HEARING", "thinking": "THINKING",
    "acting": "WORKING", "looking": "LOOKING", "speaking": "SPEAKING",
    "done": "DONE", "failed": "FAILED",
}
ACTIVE = {"listening", "transcribing", "thinking", "acting", "looking", "speaking"}

# 5x7 dot font (rows top to bottom, 5 bits each).
FONT = {
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30), "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (30, 17, 17, 17, 17, 17, 30), "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17), "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12), "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 17, 25, 21, 19, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16), "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4), "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4), "W": (17, 17, 17, 21, 21, 21, 10), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 17, 10, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31),
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14), "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (31, 2, 4, 2, 1, 17, 14), "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8), "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12), "/": (0, 1, 2, 4, 8, 16, 0), "-": (0, 0, 0, 31, 0, 0, 0),
    ".": (0, 0, 0, 0, 0, 12, 12), " ": (0, 0, 0, 0, 0, 0, 0), "!": (4, 4, 4, 4, 4, 0, 4),
    "?": (14, 17, 1, 2, 4, 0, 4), "·": (0, 0, 0, 4, 0, 0, 0),
}
COLS, ROWS = 7, 5                # the animated glyph matrix
GLYPH_PITCH = 6.2

CHECK = {(1, 2), (2, 3), (3, 2), (4, 1), (5, 0)}
CROSS = {(1, 0), (5, 0), (2, 1), (4, 1), (3, 2), (2, 3), (4, 3), (1, 4), (5, 4)}


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def glyph(stage: str, t: float, since: float, step: int, steps: int) -> list[list[float]]:
    """Brightness 0..1 for each dot of the 7x5 matrix at time t (seconds since start)."""
    g = [[0.0] * COLS for _ in range(ROWS)]
    if stage == "listening":                       # dotted equalizer, symmetric around the middle row
        for c in range(COLS):
            level = 0.5 + 0.5 * math.sin(t * 7.0 + c * 1.1) * math.sin(t * 2.3 + c * 0.6)
            half = level * 2.3 - 0.2
            for r in range(ROWS):
                d = abs(r - 2)
                g[r][c] = 1.0 if d <= half else max(0.0, 1 - (d - half))
    elif stage == "transcribing":                  # a scanning column with a trail
        pos = (t * 9.0) % (COLS + 1)
        for c in range(COLS):
            v = max(0.0, 1 - abs(c - pos) / 2.2) if c <= pos else 0.0
            for r in range(ROWS):
                g[r][c] = v * (0.6 + 0.4 * (r % 2 == int(t * 6) % 2))
    elif stage == "thinking":                      # dots orbiting the frame
        ring = [(0, c) for c in range(COLS)] + [(r, COLS - 1) for r in range(1, ROWS)] + \
               [(ROWS - 1, c) for c in range(COLS - 2, -1, -1)] + [(r, 0) for r in range(ROWS - 2, 0, -1)]
        head = (t * 14.0) % len(ring)
        for i, (r, c) in enumerate(ring):
            behind = (head - i) % len(ring)
            g[r][c] = max(0.0, 1 - behind / 6.0)
        pulse = 0.35 + 0.35 * math.sin(t * 4)
        for r, c in ((2, 3),):
            g[r][c] = pulse
    elif stage == "acting":                        # dotted progress bar, or a bouncing column
        if steps:
            filled = COLS * min(1.0, step / steps)
            for c in range(COLS):
                for r in range(1, ROWS - 1):
                    g[r][c] = 1.0 if c < int(filled) else (0.5 + 0.5 * math.sin(t * 8)) if c == int(filled) else 0.0
        else:
            pos = (COLS - 1) * (0.5 + 0.5 * math.sin(t * 4.0))
            for c in range(COLS):
                v = max(0.0, 1 - abs(c - pos) / 1.6)
                for r in range(1, ROWS - 1):
                    g[r][c] = v
    elif stage == "looking":                       # a blinking eye glancing left and right
        x = 3 + 2.0 * math.sin(t * 1.8)
        blink = (t % 3.2) < 0.15
        for r in range(ROWS):
            for c in range(COLS):
                if blink:
                    g[r][c] = 1.0 if r == 2 and 1 <= c <= 5 else 0.0
                    continue
                outline = (r in (0, 4) and 2 <= c <= 4) or (r in (1, 3) and c in (1, 5)) or (r == 2 and c in (0, 6))
                pupil = max(0.0, 1 - math.hypot(c - x, (r - 2) * 1.2) / 1.3)
                g[r][c] = max(0.55 if outline else 0.0, pupil)
    elif stage == "speaking":                      # dot wave
        for c in range(COLS):
            y = 2 + 1.6 * math.sin(t * 6 + c * 0.9)
            for r in range(ROWS):
                g[r][c] = max(0.0, 1 - abs(r - y) / 1.1)
    elif stage in ("done", "failed"):              # check or cross drawn dot by dot
        shape = sorted(CHECK if stage == "done" else CROSS, key=lambda p: (p[0], p[1]))
        for i, (c, r) in enumerate(shape):
            g[r][c] = _ease((since - i * 0.05) / 0.12)
    return g


class Pill(Gtk.Window):
    def __init__(self, gamescope: bool):
        super().__init__(type=Gtk.WindowType.POPUP if gamescope else Gtk.WindowType.TOPLEVEL)
        self.gamescope = gamescope
        self.state: dict = {}
        self.scale = 1.0
        self.t0 = time.monotonic()
        self.stage_at = self.t0
        self.appear = 0.0          # 0 = a dot, 1 = full pill
        self.leaving = False
        self.width_now = float(PILL_H)
        self.width_target = float(MIN_W)
        self.hide_source = 0
        self.tick_source = 0
        self.measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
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
        self.move(geo.x + (geo.width - width) // 2, geo.y + max(12, geo.height // 45))

    def _realized(self, *_args) -> None:
        self.get_window().input_shape_combine_region(cairo.Region(), 0, 0)  # click-through
        if self.gamescope:
            _set_gamescope_overlay(self)

    # ---- text
    def _label(self) -> str:
        stage = self.state.get("stage", "")
        label = LABELS.get(stage, "WORKING")
        steps = int(self.state.get("steps") or 0)
        if steps and stage not in ("done", "failed"):
            label += f" {int(self.state.get('step') or 0)}/{steps}"
        return label

    def _line(self) -> str:
        stage = self.state.get("stage", "")
        title = (self.state.get("title") or "").strip()
        detail = (self.state.get("detail") or "").strip()
        if stage == "listening":
            return "Go ahead, I'm listening"
        if stage in ("done", "failed", "speaking") and detail:
            return detail
        if stage in ("done", "failed"):
            return detail or title or ("Done" if stage == "done" else "Something went wrong")
        if detail and title and title.lower() not in detail.lower():
            return f"{detail} — {title}"
        return detail or (f"“{title}”" if title else "One moment…")

    def _font(self, cr) -> None:
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(14.5)

    def _layout(self) -> tuple[float, float, str]:
        """Content x start, the wanted pill width, and the (possibly shortened) text line."""
        x0 = 22 + (COLS - 1) * GLYPH_PITCH + 18
        label_w = len(self._label()) * 6 * 2.3
        self._font(self.measure)
        text = self._line()
        room = MAX_W - x0 - 24
        while text and self.measure.text_extents(text).x_advance > room:
            text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
        text_w = self.measure.text_extents(text).x_advance
        return x0, min(MAX_W, max(MIN_W, x0 + max(label_w, text_w) + 24)), text

    # ---- drawing
    def _dot(self, cr, x, y, radius, color, value, glow=False) -> None:
        red, green, blue = color
        if value <= 0.02:
            cr.set_source_rgba(1, 1, 1, 0.10)
            cr.arc(x, y, radius * 0.8, 0, 2 * math.pi)
            cr.fill()
            return
        if glow:
            cr.set_source_rgba(red, green, blue, 0.18 * value)
            cr.arc(x, y, radius * 2.2, 0, 2 * math.pi)
            cr.fill()
        cr.set_source_rgba(red, green, blue, 0.09 + 0.91 * value)
        cr.arc(x, y, radius, 0, 2 * math.pi)
        cr.fill()

    def _dot_text(self, cr, text, x, y, pitch, radius, color, reveal) -> None:
        """Dot-matrix text; reveal (0..1+) lights it up left to right."""
        cx = x
        total = max(1, len(text))
        for i, ch in enumerate(text.upper()):
            rows = FONT.get(ch, FONT["?"])
            on = _ease((reveal * total * 1.4 - i) / 1.5)
            for r, bits in enumerate(rows):
                for c in range(5):
                    if bits >> (4 - c) & 1:
                        cr.set_source_rgba(*color, 0.12 + 0.78 * on)
                        cr.arc(cx + c * pitch, y + r * pitch, radius, 0, 2 * math.pi)
                        cr.fill()
            cx += 6 * pitch

    def _draw(self, _widget, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.scale(self.scale, self.scale)

        now = time.monotonic()
        t, since = now - self.t0, now - self.stage_at
        stage = self.state.get("stage", "")
        accent = ACCENT.get(stage, WHITE)
        x0, _wanted, text = self._layout()

        a = _ease(self.appear)
        w = self.width_now
        h = PILL_H * (0.55 + 0.45 * a)
        left, top, r = (WIDTH - w) / 2, (HEIGHT - h) / 2, h / 2
        cr.new_sub_path()
        cr.arc(left + w - r, top + r, r, -math.pi / 2, math.pi / 2)
        cr.arc(left + r, top + r, r, math.pi / 2, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(0.02, 0.02, 0.02, 0.93 * min(1.0, a * 2))
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(1, 1, 1, 0.10 * a)
        cr.stroke()

        content = max(0.0, (a - 0.45) / 0.55)
        if content <= 0:
            return False
        cr.push_group()
        cr.rectangle(left + 8, top, w - 16, h)
        cr.clip()
        gx, gy, pitch = left + 22, HEIGHT / 2 - (ROWS - 1) * GLYPH_PITCH / 2, GLYPH_PITCH
        grid = glyph(stage, t, since, int(self.state.get("step") or 0), int(self.state.get("steps") or 0))
        for row in range(ROWS):
            for col in range(COLS):
                self._dot(cr, gx + col * pitch, gy + row * pitch, 2.1, accent, grid[row][col], glow=True)
        lx = left + x0
        self._dot_text(cr, self._label(), lx, top + h / 2 - 18, 2.3, 1.0,
                       accent if stage in ACCENT else (0.88, 0.88, 0.88), since / 0.5)
        self._font(cr)
        cr.set_source_rgba(1, 1, 1, 0.95 * _ease(since / 0.25 + 0.3))
        cr.move_to(lx, top + h / 2 + 17)
        cr.show_text(text)
        cr.pop_group_to_source()
        cr.paint_with_alpha(content)
        return False

    def _tick(self) -> bool:
        step = 1 / 30
        if self.leaving:
            self.appear = max(0.0, self.appear - step / 0.30)
            self.width_now += (PILL_H - self.width_now) * 0.25
            if self.appear <= 0:
                self.leaving = False
                self.hide()
                self.tick_source = 0
                return False
        else:
            self.appear = min(1.0, self.appear + step / 0.35)
            target = self.width_target if self.appear > 0.25 else PILL_H
            self.width_now += (target - self.width_now) * 0.22
        self.queue_draw()
        return True

    # ---- state
    def update(self, state: dict) -> None:
        if self.hide_source:
            GLib.source_remove(self.hide_source)
            self.hide_source = 0
        if state.get("stage") == "hide":
            self._leave()
            return
        if state.get("stage") != self.state.get("stage"):
            self.stage_at = time.monotonic()
        self.state = state
        self.width_target = self._layout()[1]
        self.leaving = False
        if not self.get_visible():
            self.appear, self.width_now = 0.0, float(PILL_H)
            self._place()
            self.show_all()
        if not self.tick_source:
            self.tick_source = GLib.timeout_add(33, self._tick)
        if state.get("finished") or state.get("stage") in ("done", "failed"):
            self.hide_source = GLib.timeout_add(int(HIDE_AFTER_DONE_S * 1000), self._auto_hide)

    def _leave(self) -> None:
        if self.get_visible():
            self.leaving = True
            if not self.tick_source:
                self.tick_source = GLib.timeout_add(33, self._tick)

    def _auto_hide(self) -> bool:
        self.hide_source = 0
        self._leave()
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
