"""Rory's progress pill: a small always-on-top window, its own process.

Run as `python3 -m voicepilot.hud.hud SOCKET`. The daemon (hud/client.py) starts it and
writes JSON lines to the unix socket:

    {"stage": "thinking", "title": "open cuphead", "detail": "", "step": 0, "steps": 0, "finished": false}
    {"stage": "listening"}            # before a task exists
    {"stage": "hide"}

In Game Mode the window sets GAMESCOPE_EXTERNAL_OVERLAY so gamescope draws it above the game
(the same mechanism mangoapp uses). On the desktop it is an override-redirect window, which
KWin keeps above every managed window, fullscreen games included.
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
GREY = (0.62, 0.63, 0.66)
LABELS = {
    "listening": "Listening", "transcribing": "Hearing", "thinking": "Thinking",
    "acting": "Working", "looking": "Looking", "speaking": "Speaking",
    "done": "Done", "failed": "Couldn't do it",
}
ACTIVE = {"listening", "transcribing", "thinking", "acting", "looking", "speaking"}

# The orb: 37 dots on a hex grid (a centre and three rings), unit radius 1.
RINGS = 3
ORB = []
for q in range(-RINGS, RINGS + 1):
    for r in range(-RINGS, RINGS + 1):
        if abs(q + r) <= RINGS:
            ORB.append(((q + r / 2) / RINGS, (r * 0.866) / RINGS))
ORB_R = 16.0          # orb radius in px (unscaled)
DOT_R = 2.15          # largest dot radius


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    k = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - k * dx, py - ay - k * dy)


CHECK = ((-0.55, 0.0), (-0.2, 0.6), (0.4, -0.44))          # legs along the hex grid's 60 degree lines
CROSS = (((-0.4, -0.69), (0.4, 0.69)), ((0.4, -0.69), (-0.4, 0.69)))


def glyph(stage: str, t: float, since: float, step: int, steps: int) -> list[float]:
    """Size 0..1 for each orb dot at time t: a halftone animation per stage."""
    out = []
    for i, (x, y) in enumerate(ORB):
        d, ang = math.hypot(x, y), math.atan2(y, x)
        if stage == "listening":                  # ripples breathing out from the centre
            v = 0.55 + 0.45 * math.sin(t * 7.0 - d * 6.0) * (0.6 + 0.4 * math.sin(t * 2.1))
        elif stage == "transcribing":             # a soft sweep left to right
            pos = ((t * 1.6) % 1.4) * 2 - 1.2
            v = max(0.15, 1 - abs(x - pos) * 2.2)
        elif stage == "thinking":                 # a comet circling the rim, quiet centre pulse
            if d < 0.1:
                v = 0.35 + 0.25 * math.sin(t * 4)
            else:
                lag = (t * 4.5 - ang) % (2 * math.pi)
                v = max(0.12, 1 - lag / 2.6) * (0.75 if d < 0.6 else 1.0)
        elif stage == "acting":
            if steps:                             # fills like a clock, one slice per step
                frac = min(1.0, step / steps)
                sweep = ((math.pi / 2 + ang) % (2 * math.pi)) / (2 * math.pi)
                v = 1.0 if sweep < frac or d < 0.1 else 0.2 + 0.3 * (0.5 + 0.5 * math.sin(t * 6))
            else:                                 # spinning spokes
                v = 0.25 + 0.75 * max(0.0, math.cos(3 * (ang - t * 3.0))) ** 2
        elif stage == "looking":                  # a pupil glancing around
            px, py = 0.55 * math.sin(t * 1.7), 0.3 * math.sin(t * 1.1 + 1)
            v = max(0.15, 1 - math.hypot(x - px, y - py) / 0.75)
            if (t % 3.2) < 0.14:
                v = 1.0 if abs(y) < 0.15 else 0.1
        elif stage == "speaking":                 # a wave rolling through
            v = max(0.15, 1 - abs(y - 0.45 * math.sin(x * 3.0 + t * 7)) * 2.2)
        elif stage == "done":
            dist = min(_seg_dist(x, y, *CHECK[0], *CHECK[1]), _seg_dist(x, y, *CHECK[1], *CHECK[2]))
            v = (1.0 if dist < 0.15 else 0.1) * _ease((since - i * 0.008) / 0.2)
        elif stage == "failed":
            dist = min(_seg_dist(x, y, *a, *b) for a, b in CROSS)
            v = (1.0 if dist < 0.15 else 0.1) * _ease((since - i * 0.008) / 0.2)
        else:
            v = 0.3
        out.append(max(0.0, min(1.0, v)))
    return out


class Pill(Gtk.Window):
    def __init__(self, gamescope: bool):
        super().__init__(type=Gtk.WindowType.POPUP)  # override-redirect: above fullscreen windows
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
        top = max(12, geo.height // 45)
        self.offset = (0.0, 0.0)
        if self.gamescope:
            # gamescope draws overlay windows at the origin and ignores move(): span the whole
            # width and draw the pill centred inside the window instead.
            self.offset = ((geo.width - width) / 2, float(top))
            width, height = geo.width, height + top
        self.set_size_request(width, height)
        self.resize(width, height)
        self.move(geo.x + (geo.width - width) // 2, geo.y + (0 if self.gamescope else top))

    def _realized(self, *_args) -> None:
        self.get_window().input_shape_combine_region(cairo.Region(), 0, 0)  # click-through
        if self.gamescope:
            _set_gamescope_overlay(self)

    # ---- text
    def _label(self) -> str:
        stage = self.state.get("stage", "")
        label = LABELS.get(stage, "Working")
        steps = int(self.state.get("steps") or 0)
        if steps and stage not in ("done", "failed"):
            label += f"  ·  step {int(self.state.get('step') or 0)} of {steps}"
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

    def _label_font(self, cr) -> None:
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11.0)

    def _layout(self) -> tuple[float, float, str]:
        """Content x start, the wanted pill width, and the (possibly shortened) text line."""
        x0 = 18 + ORB_R * 2 + 16
        self._label_font(self.measure)
        label_w = self.measure.text_extents(self._label().upper()).x_advance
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
            cr.set_source_rgba(0.75, 0.80, 0.95, 0.09)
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

    def _draw(self, _widget, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.translate(*getattr(self, "offset", (0.0, 0.0)))
        cr.scale(self.scale, self.scale)

        now = time.monotonic()
        t, since = now - self.t0, now - self.stage_at
        stage = self.state.get("stage", "")
        x0, _wanted, text = self._layout()

        a = _ease(self.appear)
        w = self.width_now
        h = PILL_H * (0.55 + 0.45 * a)
        left, top, r = (WIDTH - w) / 2, (HEIGHT - h) / 2, h / 2

        def pill_path(inset=0.0):
            cr.new_sub_path()
            cr.arc(left + w - r, top + r, r - inset, -math.pi / 2, math.pi / 2)
            cr.arc(left + r, top + r, r - inset, math.pi / 2, 3 * math.pi / 2)
            cr.close_path()

        pill_path()
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.90 * min(1.0, a * 2))
        cr.fill()
        pill_path(0.5)
        cr.set_source_rgba(1, 1, 1, 0.16 * a)
        cr.set_line_width(1.0)
        cr.stroke()

        content = max(0.0, (a - 0.45) / 0.55)
        if content <= 0:
            return False
        cr.push_group()
        cr.rectangle(left + 8, top, w - 16, h)
        cr.clip()
        # halftone orb: dot size carries the animation, all white
        ox, oy = left + 18 + ORB_R, HEIGHT / 2
        sizes = glyph(stage, t, since, int(self.state.get("step") or 0), int(self.state.get("steps") or 0))
        for (x, y), v in zip(ORB, sizes):
            radius = DOT_R * (0.32 + 0.68 * v)
            cr.set_source_rgba(1, 1, 1, 0.30 + 0.70 * v)
            cr.arc(ox + x * ORB_R, oy + y * ORB_R, radius, 0, 2 * math.pi)
            cr.fill()
        lx = left + x0
        reveal = _ease(since / 0.3)
        self._label_font(cr)
        cr.set_source_rgba(*GREY, reveal)
        cr.move_to(lx, top + h / 2 - 6)
        cr.show_text(self._label().upper())
        self._font(cr)
        cr.set_source_rgba(*WHITE, 0.95 * _ease(since / 0.25 + 0.3))
        cr.move_to(lx, top + h / 2 + 14)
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
        window = self.get_window()
        if window is not None:
            window.raise_()  # stay above windows that appeared since the last update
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
    owner = int(os.environ.get("RORY_HUD_OWNER") or 0)

    def owner_alive() -> bool:
        # The HUD runs in its own session, so nothing else ends it when Rory exits: check every 3 s.
        if owner:
            try:
                os.kill(owner, 0)
            except ProcessLookupError:
                Gtk.main_quit()
                return False
            except PermissionError:
                pass
        return True
    GLib.timeout_add_seconds(3, owner_alive)
    try:
        Gtk.main()
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
