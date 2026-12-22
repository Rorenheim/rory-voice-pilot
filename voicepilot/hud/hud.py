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

from voicepilot.hud.text import short  # noqa: E402

IDLE_EXIT_S = 60
HIDE_AFTER_DONE_S = 2.0
HIDE_AFTER_FAIL_S = 4.0
SLIDE_S = 0.28          # old line slides up and out, new one slides in
MORPH_S = 0.30          # the orb melts from one stage's animation into the next
SPRING_K, SPRING_C = 210.0, 22.0   # the pill's width: quick, with a slight overshoot
FAST_MS, CALM_MS = 16, 33          # frame time while something moves / while it only idles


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
CARD_W, CARD_MIN_W, CARD_PAD = 340, 290, 20   # the note card, in the top right corner (unscaled)
CARD_LINES = 10                  # per page
TITLE_H, LINE_H, FOOTER_H, BULLET_W = 28, 20, 26, 14
MIN_W, MAX_W = 150, 600
FADE_W = 34          # a line wider than the pill dissolves over this many px

WHITE = (1.0, 1.0, 1.0)
LABELS = {
    "listening": "Listening", "transcribing": "Hearing", "thinking": "Thinking",
    "acting": "Working", "looking": "Looking", "speaking": "Speaking",
    "done": "Done", "failed": "Couldn't do it", "waiting": "Waiting for you",
}

# The orb: 37 dots on a hex grid (a centre and three rings), unit radius 1.
RINGS = 3
ORB = []
for q in range(-RINGS, RINGS + 1):
    for r in range(-RINGS, RINGS + 1):
        if abs(q + r) <= RINGS:
            ORB.append(((q + r / 2) / RINGS, (r * 0.866) / RINGS))
ORB_R = 16.0          # orb radius in px (unscaled)
DOT_R = 2.15          # largest dot radius
GLOW, GLOW_TINT = 0.20, (0.86, 0.92, 1.0)   # the halo around a fully lit dot


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def _seg_dist(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    k = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - ax - k * dx, py - ay - k * dy)


CHECK = ((-2 / 3, 0.0), (-1 / 3, 0.577), (1 / 3, -0.577))   # legs along the hex grid's 60 degree lines
CHECK_DX = 1 / 6      # no tick on the grid is centred, so it is drawn this much further right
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


def _user_scale() -> float:
    try:
        from voicepilot.core import config

        return max(0.5, min(2.0, float(config.load().get("hud_scale") or 1.0)))
    except Exception:  # noqa: BLE001
        return 1.0


class Pill(Gtk.Window):
    def __init__(self, gamescope: bool):
        super().__init__(type=Gtk.WindowType.POPUP)  # override-redirect: above fullscreen windows
        self.gamescope = gamescope
        self.state: dict = {}
        self.scale = 1.0
        self.t0 = time.monotonic()
        self.stage_at = self.t0
        self.appear = 0.0          # 0 = a dot, 1 = full pill
        self.rect_path = ""        # where the pill's place on screen is written, so Rory doesn't read or click itself
        self.rect_told: list | None = None
        self.leaving = False
        self.width_now = float(PILL_H)
        self.width_target = float(MIN_W)
        self.hide_source = 0
        self.tick_source = 0
        self.measure = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        self.pill_on = False       # a progress state is showing (vs only a note)
        self.note: dict | None = None
        self.note_title = ""
        self.note_pages: list[list[tuple[str, bool, bool]]] = []   # (text, indented, has a bullet)
        self.note_page = 0
        self.note_page_at = 0.0
        self.note_appear = 0.0
        self.note_h = 0.0          # glides to the height of the page shown
        self.card_w = float(CARD_W)
        self.note_at = (0.0, 0.0)  # the card's corner in the window, in real pixels
        self.geo_h = 1080
        self.text_now = ""         # the line on the pill, and the one sliding out
        self.text_prev = ""
        self.text_at = 0.0
        self.width_speed = 0.0
        self.lift = 0.0            # 0 = the line alone, 1 = raised to make room for the steps
        self.step_pos = 0.0        # the step marker glides between dots
        self.dots_now = [0.0] * len(ORB)
        self.dots_from = self.dots_now
        self.tick_now = self.tick_from = 0.0   # how far the orb has become the done tick
        self.tick_at = 0.0
        self.tick_ms = CALM_MS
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
        # HTPC: read from the couch. 1.25x at 1080p, 1.67x at 1440p, 2.5x on a 4K TV,
        # times the user's hud_scale setting.
        self.scale = max(1.0, min(3.5, geo.height / 1080 * 1.25 * _user_scale()))
        self.geo_h = geo.height
        # The window spans the screen's width (clicks pass through it): the pill sits in the middle,
        # a note in the right corner. gamescope also needs this, it ignores move().
        top = max(12, geo.height // 45)
        self.offset = ((geo.width - WIDTH * self.scale) / 2, float(top))
        beside = (geo.width / 2 - top) / self.scale - MAX_W / 2 - 12   # room right of the widest pill
        self.card_w = float(max(CARD_MIN_W, min(CARD_W, beside)))
        pill_h = HEIGHT * self.scale
        note_y = top + (HEIGHT - PILL_H) / 2 * self.scale
        if beside < CARD_MIN_W:  # a narrow screen: under the pill's row instead
            note_y = top + pill_h
        self.note_at = (geo.width - top - self.card_w * self.scale, note_y)
        height = top + pill_h
        if self.note:
            height = max(height, note_y + max(map(self._page_height, self.note_pages or [[]])) * self.scale + 2)
        width, height = int(geo.width), int(math.ceil(height))
        self.set_size_request(width, height)
        self.resize(width, height)
        self.move(geo.x, geo.y)

    def _realized(self, *_args) -> None:
        self.get_window().input_shape_combine_region(cairo.Region(), 0, 0)  # click-through
        if self.gamescope:
            _set_gamescope_overlay(self)

    # ---- text
    def _line(self) -> str:
        st = self.state
        return short(st.get("stage", ""), st.get("title") or "", st.get("detail") or "", st.get("step_text") or "")

    def _steps(self) -> tuple[int, int]:
        steps = int(self.state.get("steps") or 0)
        return (int(self.state.get("step") or 0), steps) if steps >= 2 else (0, 0)

    @staticmethod
    def _smooth(cr) -> None:
        """Whole-pixel glyph positions make sliding text jitter."""
        opts = cairo.FontOptions()
        opts.set_antialias(cairo.ANTIALIAS_GRAY)
        opts.set_hint_style(cairo.HINT_STYLE_NONE)
        opts.set_hint_metrics(cairo.HINT_METRICS_OFF)
        cr.set_font_options(opts)

    def _font(self, cr) -> None:
        self._smooth(cr)
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(14.5)

    def _label_font(self, cr) -> None:
        self._smooth(cr)
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(11.5)

    def _layout(self) -> tuple[float, float, str]:
        """Content x start, the wanted pill width, and the (possibly shortened) text line."""
        x0 = 18 + ORB_R * 2 + 16
        self._font(self.measure)
        text = self._line()
        text_w = self.measure.text_extents(text).x_advance
        _step, steps = self._steps()
        dots_w = steps * 10 + 10
        return x0, min(MAX_W, max(MIN_W, x0 + max(text_w, dots_w) + 26)), text

    # ---- drawing
    @staticmethod
    def _show_line(cr, x, y, text, edge, alpha) -> None:
        """Draw text in plain white; only a line that does not fit dissolves before `edge`."""
        over = x + cr.text_extents(text).x_advance - edge
        if alpha <= 0 or edge <= x + 1:
            return
        if over > 0:
            ink = cairo.LinearGradient(edge - min(FADE_W, 3 * over), 0, edge, 0)
            ink.add_color_stop_rgba(0, *WHITE, alpha)
            ink.add_color_stop_rgba(1, *WHITE, 0)
            cr.set_source(ink)
        else:
            cr.set_source_rgba(*WHITE, alpha)
        cr.move_to(x, y)
        cr.show_text(text)

    @staticmethod
    def _surface(cr, path, alpha) -> None:
        """Flat black with an even hairline."""
        path(0.0)
        cr.set_source_rgba(0, 0, 0, 0.92 * alpha)
        cr.fill()
        path(0.5)
        cr.set_source_rgba(1, 1, 1, 0.14 * alpha)
        cr.set_line_width(1.0)
        cr.stroke()

    def _draw(self, _widget, cr) -> bool:
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        if self.note_appear > 0:
            cr.save()
            cr.translate(*self.note_at)
            cr.scale(self.scale, self.scale)
            self._draw_note(cr)
            cr.restore()
        if not self.pill_on:
            return False
        cr.translate(*self.offset)
        cr.scale(self.scale, self.scale)
        now = time.monotonic()
        t, since = now - self.t0, now - self.stage_at
        stage = self.state.get("stage", "")
        x0, _wanted, text = self._layout()

        a = _ease(self.appear)
        h = PILL_H * (0.55 + 0.45 * a)
        w = min(WIDTH - 4.0, max(h, self.width_now))
        left, top, r = (WIDTH - w) / 2, (HEIGHT - h) / 2, h / 2
        if stage == "failed" and since < 0.5:      # a small shake of the head
            left += 5 * math.sin(since * 34) * (1 - since / 0.5) ** 2

        def pill_path(inset=0.0):
            cr.new_sub_path()
            cr.arc(left + w - r, top + r, r - inset, -math.pi / 2, math.pi / 2)
            cr.arc(left + r, top + r, r - inset, math.pi / 2, 3 * math.pi / 2)
            cr.close_path()

        shown = min(1.0, a * 2)
        self._surface(cr, pill_path, shown)

        content = max(0.0, (a - 0.45) / 0.55)
        if content <= 0:
            return False
        cr.push_group()
        pill_path(1.0)
        cr.clip()
        # halftone orb: dot size carries the animation, all white
        ox, oy = left + 18 + ORB_R, HEIGHT / 2
        sizes = glyph(stage, t, since, int(self.state.get("step") or 0), int(self.state.get("steps") or 0))
        mix = _ease(since / MORPH_S)
        self.dots_now = [old + (v - old) * mix for old, v in zip(self.dots_from, sizes)]
        # the tick stands alone: unlit dots fade out, or the shifted grid would look off centre
        self.tick_now = self.tick_from + ((stage == "done") - self.tick_from) * mix
        for (x, y), v in zip(ORB, self.dots_now):
            radius = DOT_R * (0.32 + 0.68 * v)
            rest = 0.22 * (1 - self.tick_now)
            lit = v if stage != "done" else max(0.0, (v - 0.1 * mix) / (1 - 0.1 * mix))
            cr.set_source_rgba(1, 1, 1, rest + (1 - rest) * lit)
            dx, dy = ox + (x + CHECK_DX * self.tick_now) * ORB_R, oy + y * ORB_R
            cr.arc(dx, dy, radius, 0, 2 * math.pi)
            cr.fill()
            if lit > 0.3:                          # lit dots shed a little light
                halo = cairo.RadialGradient(dx, dy, radius * 0.8, dx, dy, radius * 3.4)
                strength = GLOW * ((lit - 0.3) / 0.7) ** 2
                halo.add_color_stop_rgba(0, *GLOW_TINT, strength)
                halo.add_color_stop_rgba(0.4, *GLOW_TINT, strength * 0.35)
                halo.add_color_stop_rgba(1, *GLOW_TINT, 0)
                cr.set_source(halo)
                cr.arc(dx, dy, radius * 3.4, 0, 2 * math.pi)
                cr.fill()
        if stage == "done" and since < 0.6:        # one ring leaves the orb
            out = _ease(since / 0.6)
            cr.set_source_rgba(*WHITE, 0.35 * (1 - out))
            cr.set_line_width(1.5)
            cr.arc(ox, oy, ORB_R + 10 * out, 0, 2 * math.pi)
            cr.stroke()
        lx, edge = left + x0, left + w - 16
        step, steps = self._steps()
        base = top + h / 2 + 5.0 * (1 - self.lift)
        self._font(cr)
        slide = min(1.0, (now - self.text_at) / SLIDE_S) if self.text_at else 1.0
        e = _ease(slide)
        if slide < 1.0 and self.text_prev:
            self._show_line(cr, lx, base - 11 * e, self.text_prev, edge, 0.95 * (1 - e) ** 2)
        self._show_line(cr, lx, base + 11 * (1 - e), text, edge, 0.96 * e)
        if steps:
            self._draw_steps(cr, lx, base + 13, step, steps, now)
        cr.pop_group_to_source()
        cr.paint_with_alpha(content)
        return False

    def _draw_steps(self, cr, x, y, step, steps, now) -> None:
        """One dot per plan step. The current one is a longer capsule that glides on as steps
        finish; the dots it leaves behind stay filled."""
        pulse = 0.5 + 0.5 * math.sin(now * 3.6)
        cx = x
        for i in range(1, steps + 1):
            here = max(0.0, 1 - abs(i - self.step_pos))   # 1 on the current step
            filled = 0.80 if i < self.step_pos else 0.24
            alpha = filled + (0.80 + 0.20 * pulse - filled) * here
            length, r = 10 * here, 2.2
            cr.new_sub_path()
            cr.arc(cx + r + length, y, r, -math.pi / 2, math.pi / 2)
            cr.arc(cx + r, y, r, math.pi / 2, 3 * math.pi / 2)
            cr.close_path()
            cr.set_source_rgba(*WHITE, alpha * self.lift)
            cr.fill()
            cx += 10 + length

    def _moving(self, now: float) -> bool:
        """Something is in transition, so it needs the fast frame rate."""
        return (self.leaving or (self.pill_on and self.appear < 1)
                or abs(self.width_speed) > 1
                or now - self.text_at < SLIDE_S or now - self.stage_at < 0.6
                or 0.01 < self.lift < 0.99
                or self._note_moving(now)
                or (self.note_appear < 1 if self.note is not None else self.note_appear > 0))

    def tell_rect(self, shown: bool) -> None:
        """The pill's place as fractions of the screen [left, top, right, bottom], for perceive/screen.py."""
        rect = None
        if shown and self.offset:
            width, height = max(1, self.get_allocated_width()), max(1, self.geo_h)
            half = max(self.width_now, self.width_target, PILL_H) / 2 + 6
            left, top = self.offset
            rect = [round(v, 3) for v in ((left + (WIDTH / 2 - half) * self.scale) / width, top / height,
                                          (left + (WIDTH / 2 + half) * self.scale) / width,
                                          (top + HEIGHT * self.scale) / height)]
        if rect == self.rect_told or not self.rect_path:
            return
        self.rect_told = rect
        try:
            with open(self.rect_path + ".new", "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "rect": rect}, handle)
            os.replace(self.rect_path + ".new", self.rect_path)
        except OSError:
            pass

    def _tick(self) -> bool:
        self.tell_rect(self.pill_on or self.appear > 0)
        now = time.monotonic()
        step = min(0.05, max(0.001, now - self.tick_at))
        self.tick_at = now
        glide = 1 - math.exp(-step * 12)
        if self.leaving:
            self.appear = max(0.0, self.appear - step / 0.30)
            self._spring(PILL_H, step)
            if self.appear <= 0:
                self.leaving = False
                self.pill_on = False
        elif self.pill_on:
            self.appear = min(1.0, self.appear + step / 0.35)
            target = self.width_target if self.appear > 0.25 else PILL_H
            self._spring(target, step)
            at, steps = self._steps()
            self.lift += ((1.0 if steps else 0.0) - self.lift) * glide
            self.step_pos += (at - self.step_pos) * glide
        if self.note is not None:
            self.note_appear = min(1.0, self.note_appear + step / 0.30)
            self.note_h += (self._page_height(self._page()) - self.note_h) * glide
        elif self.note_appear > 0:
            self.note_appear = max(0.0, self.note_appear - step / 0.20)
            if self.note_appear <= 0:
                self.note_pages = []
                self._place()  # shrink back to the pill alone
        self.queue_draw()
        if not self.pill_on and self.appear <= 0 and self.note is None and self.note_appear <= 0:
            self.hide()
            self.tell_rect(False)
            self.tick_source = 0
            return False
        if not self.pill_on and self.appear <= 0 and self.note is not None \
                and self.note_appear >= 1 and not self._note_moving(now):
            self.tick_source = 0  # only a still card: stop redrawing until something changes
            return False
        wanted = FAST_MS if self._moving(now) else CALM_MS
        if wanted != self.tick_ms:
            self.tick_ms = wanted
            self.tick_source = GLib.timeout_add(wanted, self._tick)
            return False
        return True

    def _spring(self, target: float, step: float) -> None:
        self.width_speed += (SPRING_K * (target - self.width_now) - SPRING_C * self.width_speed) * step
        self.width_now += self.width_speed * step

    def _kick(self) -> None:
        if not self.tick_source:
            self.tick_at = time.monotonic()
            self.tick_ms = FAST_MS
            self.tick_source = GLib.timeout_add(FAST_MS, self._tick)

    # ---- the note card
    def _note_fonts(self, cr, title: bool) -> None:
        self._smooth(cr)
        cr.select_font_face("Noto Sans", cairo.FONT_SLANT_NORMAL,
                            cairo.FONT_WEIGHT_BOLD if title else cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(14.5 if title else 13.5)

    def _wrap(self, text: str) -> list[tuple[str, bool, bool]]:
        self._note_fonts(self.measure, False)

        def wide(piece: str) -> float:
            return self.measure.text_extents(piece).x_advance

        lines: list[tuple[str, bool, bool]] = []
        for para in (text or "").split("\n"):
            words = para.split()
            item = len(words) > 1 and words[0] in ("-", "*", "•", "–")
            if item:
                words = words[1:]
            room = self.card_w - 2 * CARD_PAD - (BULLET_W if item else 0)
            rows, line = [], ""
            for word in words:
                trial = f"{line} {word}".strip()
                if wide(trial) <= room:
                    line = trial
                    continue
                if line:
                    rows.append(line)
                while wide(word) > room and len(word) > 1:
                    cut = len(word) - 1
                    while cut > 1 and wide(word[:cut]) > room:
                        cut -= 1
                    rows.append(word[:cut])
                    word = word[cut:]
                line = word
            rows.append(line)
            lines += [(row, item, item and n == 0) for n, row in enumerate(rows)]
        return lines

    def _relayout_note(self) -> None:
        lines = self._wrap(self.note.get("body", "")) if self.note else []
        room = (self.geo_h * 0.8 - self.note_at[1]) / self.scale - 2 * CARD_PAD - TITLE_H - FOOTER_H
        per_page = max(3, min(CARD_LINES, int(room // LINE_H)))
        self.note_pages = []
        while lines:
            if not lines[0][0]:   # a page does not start with an empty line
                lines = lines[1:]
                continue
            page, lines = lines[:per_page], lines[per_page:]
            while not page[-1][0]:
                page.pop()
            self.note_pages.append(page)
        self.note_pages = self.note_pages or [[]]
        self.note_page = max(0, min(self.note_page, len(self.note_pages) - 1))

    def _page(self) -> list[tuple[str, bool, bool]]:
        return self.note_pages[self.note_page] if self.note_pages else []

    def _page_height(self, page: list) -> float:
        text = TITLE_H + len(page) * LINE_H if page else TITLE_H - 8
        return 2 * CARD_PAD + text - 6 + (FOOTER_H if len(self.note_pages) > 1 else 0)

    def _note_moving(self, now: float) -> bool:
        return self.note is not None and (abs(self._page_height(self._page()) - self.note_h) > 0.3
                                          or now - self.note_page_at < SLIDE_S)

    def _draw_note(self, cr) -> None:
        a = _ease(self.note_appear)
        w, h, r = self.card_w, self.note_h, 20
        cr.translate(0, -8 * (1 - a))

        def card_path(inset=0.0):
            cr.new_sub_path()
            cr.arc(w - r, r, r - inset, -math.pi / 2, 0)
            cr.arc(w - r, h - r, r - inset, 0, math.pi / 2)
            cr.arc(r, h - r, r - inset, math.pi / 2, math.pi)
            cr.arc(r, r, r - inset, math.pi, 3 * math.pi / 2)
            cr.close_path()

        self._surface(cr, card_path, a)
        cr.save()
        card_path(1.0)
        cr.clip()
        y = CARD_PAD + 11
        self._note_fonts(cr, True)
        self._show_line(cr, CARD_PAD, y, self.note_title, w - CARD_PAD, 0.96 * a)
        self._note_fonts(cr, False)
        turn = _ease((time.monotonic() - self.note_page_at) / SLIDE_S)
        y += TITLE_H + 5 * (1 - turn)
        for text, indented, bullet in self._page():
            if bullet:
                cr.set_source_rgba(*WHITE, 0.40 * a * turn)
                cr.arc(CARD_PAD + 3, y - 4.6, 1.8, 0, 2 * math.pi)
                cr.fill()
            cr.set_source_rgba(*WHITE, 0.74 * a * turn)
            cr.move_to(CARD_PAD + (BULLET_W if indented else 0), y)
            cr.show_text(text)
            y += LINE_H
        pages = len(self.note_pages)
        if pages > 1:
            y = h - CARD_PAD
            self._label_font(cr)
            hint = f"{self.note_page + 1} of {pages}"
            if self.note_page < pages - 1:
                hint += "  ·  say “next page”"
            cr.set_source_rgba(*WHITE, 0.42 * a)
            cr.move_to(CARD_PAD, y + 2)
            cr.show_text(hint)
        cr.restore()

    # ---- state
    def update(self, state: dict) -> None:
        stage = state.get("stage", "")
        if stage == "note":
            self.note = {"title": state.get("title") or "Note", "body": state.get("body") or ""}
            self.note_title = self.note["title"]
            self.note_page = 0
            self.note_page_at = time.monotonic()
            self._place()  # sets the scale and screen height the layout needs
            self._relayout_note()
            self._place()
            if self.note_appear <= 0:
                self.note_h = self._page_height(self._page())
            self.show_all()
            window = self.get_window()
            if window is not None:
                window.raise_()
            self._kick()
            return
        if stage == "note_hide":
            self.note = None
            self._kick()
            return
        if stage == "note_page":
            if self.note is not None:
                page = max(0, min(len(self.note_pages) - 1, self.note_page + int(state.get("delta") or 1)))
                if page != self.note_page:
                    self.note_page, self.note_page_at = page, time.monotonic()
                    self._kick()
            return
        if self.hide_source:
            GLib.source_remove(self.hide_source)
            self.hide_source = 0
        if state.get("stage") == "hide":
            self._leave()
            return
        if state.get("stage") != self.state.get("stage"):
            self.stage_at = time.monotonic()
            self.dots_from, self.tick_from = self.dots_now, self.tick_now
        had_steps = self._steps()[1] if self.pill_on else 0
        self.state = state
        if not had_steps:  # a new plan: the marker starts in place, not gliding from the last one
            self.step_pos = float(self._steps()[0])
        line = self._line()
        if line != self.text_now:
            self.text_prev, self.text_now = (self.text_now if self.pill_on else ""), line
            self.text_at = time.monotonic()
        self.width_target = self._layout()[1]
        self.leaving = False
        if not self.pill_on:
            self.pill_on = True
            self._reset()
        if not self.get_visible():
            self._reset()
            self._place()
            self.show_all()
        window = self.get_window()
        if window is not None:
            window.raise_()  # stay above windows that appeared since the last update
        self._kick()
        if state.get("finished") or state.get("stage") in ("done", "failed"):
            wait = HIDE_AFTER_FAIL_S if state.get("stage") == "failed" else HIDE_AFTER_DONE_S
            self.hide_source = GLib.timeout_add(int(wait * 1000), self._auto_hide)

    def _reset(self) -> None:
        """Back to the small dot the pill grows from."""
        self.appear, self.width_now, self.width_speed = 0.0, float(PILL_H), 0.0
        self.lift = 1.0 if self._steps()[1] else 0.0
        self.dots_from, self.tick_from = [0.0] * len(ORB), 0.0

    def _leave(self) -> None:
        if self.get_visible() and self.pill_on:
            self.leaving = True
            self._kick()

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
    pill.rect_path = argv[1] + ".rect"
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
