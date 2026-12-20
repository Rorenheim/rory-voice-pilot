"""Gamescope mouse and keyboard through libei (the EIS socket named {wayland}-ei)."""

from __future__ import annotations

import ctypes
import logging
import os
import select
import threading
import time

from voicepilot.control import session as live_session
from voicepilot.perceive.screen import last_size

log = logging.getLogger("voicepilot")

EI_DEVICE_CAP_POINTER = 1 << 0
EI_DEVICE_CAP_POINTER_ABSOLUTE = 1 << 1
EI_DEVICE_CAP_KEYBOARD = 1 << 2
EI_DEVICE_CAP_SCROLL = 1 << 4
EI_DEVICE_CAP_BUTTON = 1 << 5

EI_EVENT_CONNECT = 1
EI_EVENT_DISCONNECT = 2
EI_EVENT_SEAT_ADDED = 3
EI_EVENT_SEAT_REMOVED = 4
EI_EVENT_DEVICE_ADDED = 5
EI_EVENT_DEVICE_REMOVED = 6
EI_EVENT_DEVICE_PAUSED = 7
EI_EVENT_DEVICE_RESUMED = 8

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112


def _helper() -> ctypes.CDLL | None:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "libvp_ei.so")
    try:
        helper = ctypes.CDLL(path)
    except OSError:
        log.warning("libvp_ei.so is missing; Gamescope libei bind is unavailable")
        return None
    helper.vp_ei_bind.argtypes = [ctypes.c_void_p]
    helper.vp_ei_bind.restype = None
    return helper


def _load() -> ctypes.CDLL | None:
    try:
        lib = ctypes.CDLL("libei.so.1")
    except OSError:
        log.warning("libei.so.1 is not available")
        return None
    lib.ei_new_sender.restype = ctypes.c_void_p
    lib.ei_new_sender.argtypes = [ctypes.c_void_p]
    lib.ei_unref.restype = ctypes.c_void_p
    lib.ei_unref.argtypes = [ctypes.c_void_p]
    lib.ei_configure_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.ei_setup_backend_socket.restype = ctypes.c_int
    lib.ei_setup_backend_socket.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.ei_get_fd.restype = ctypes.c_int
    lib.ei_get_fd.argtypes = [ctypes.c_void_p]
    lib.ei_dispatch.argtypes = [ctypes.c_void_p]
    lib.ei_get_event.restype = ctypes.c_void_p
    lib.ei_get_event.argtypes = [ctypes.c_void_p]
    lib.ei_now.restype = ctypes.c_uint64
    lib.ei_now.argtypes = [ctypes.c_void_p]
    lib.ei_event_unref.restype = ctypes.c_void_p
    lib.ei_event_unref.argtypes = [ctypes.c_void_p]
    lib.ei_event_get_type.restype = ctypes.c_int
    lib.ei_event_get_type.argtypes = [ctypes.c_void_p]
    lib.ei_event_get_seat.restype = ctypes.c_void_p
    lib.ei_event_get_seat.argtypes = [ctypes.c_void_p]
    lib.ei_event_get_device.restype = ctypes.c_void_p
    lib.ei_event_get_device.argtypes = [ctypes.c_void_p]
    lib.ei_seat_ref.restype = ctypes.c_void_p
    lib.ei_seat_ref.argtypes = [ctypes.c_void_p]
    lib.ei_seat_unref.restype = ctypes.c_void_p
    lib.ei_seat_unref.argtypes = [ctypes.c_void_p]
    lib.ei_seat_has_capability.restype = ctypes.c_bool
    lib.ei_seat_has_capability.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.ei_seat_bind_capabilities.restype = None
    lib.ei_device_ref.restype = ctypes.c_void_p
    lib.ei_device_ref.argtypes = [ctypes.c_void_p]
    lib.ei_device_unref.restype = ctypes.c_void_p
    lib.ei_device_unref.argtypes = [ctypes.c_void_p]
    lib.ei_device_has_capability.restype = ctypes.c_bool
    lib.ei_device_has_capability.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.ei_device_get_region.restype = ctypes.c_void_p
    lib.ei_device_get_region.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    lib.ei_region_get_x.restype = ctypes.c_uint32
    lib.ei_region_get_x.argtypes = [ctypes.c_void_p]
    lib.ei_region_get_y.restype = ctypes.c_uint32
    lib.ei_region_get_y.argtypes = [ctypes.c_void_p]
    lib.ei_region_get_width.restype = ctypes.c_uint32
    lib.ei_region_get_width.argtypes = [ctypes.c_void_p]
    lib.ei_region_get_height.restype = ctypes.c_uint32
    lib.ei_region_get_height.argtypes = [ctypes.c_void_p]
    lib.ei_device_start_emulating.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    lib.ei_device_frame.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
    lib.ei_device_pointer_motion_absolute.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_double]
    lib.ei_device_button_button.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_bool]
    lib.ei_device_scroll_discrete.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_int32]
    lib.ei_device_keyboard_key.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_bool]
    return lib


class GamescopeInput:
    """Sender for Gamescope's EIS socket. Connects on first use and after a session switch."""

    def __init__(self):
        self._lock = threading.RLock()
        self._lib = _load()
        self._helper = _helper()
        self._ei = None
        self._seat = None
        self._ptr = None
        self._kbd = None
        self._ptr_ready = False
        self._kbd_ready = False
        self._ptr_emulating = False
        self._kbd_emulating = False
        self._socket = ""
        self._seq = 1
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ready = threading.Event()

    def available(self) -> bool:
        return self._lib is not None and self._helper is not None and live_session.session() == "gamescope"

    def ready(self) -> bool:
        return self._ptr_ready or self._kbd_ready

    def start(self, timeout: float = 4.0) -> bool:
        if not self.available():
            return False
        with self._lock:
            wanted = live_session.gamescope_ei_socket() or ""
            if self._ei and self._socket == wanted and self.ready():
                return True
            self._disconnect_locked()
            if not wanted:
                return False
            if not self._connect_locked(wanted):
                return False
        return self._ready.wait(timeout)

    def stop(self) -> None:
        with self._lock:
            self._disconnect_locked()

    def pointer_move(self, fx: float, fy: float) -> bool:
        if not self.start():
            return False
        with self._lock:
            if not self._ptr or not self._ptr_ready:
                return False
            x, y = self._absolute(fx, fy)
            self._mark_emulating(self._ptr, "ptr")
            self._lib.ei_device_pointer_motion_absolute(self._ptr, float(x), float(y))
            self._frame(self._ptr)
            return True

    def pointer_button(self, button: str, press: bool) -> bool:
        if not self.start():
            return False
        code = {"left": BTN_LEFT, "right": BTN_RIGHT, "middle": BTN_MIDDLE}.get(button, BTN_LEFT)
        with self._lock:
            if not self._ptr or not self._ptr_ready:
                return False
            self._mark_emulating(self._ptr, "ptr")
            self._lib.ei_device_button_button(self._ptr, int(code), bool(press))
            self._frame(self._ptr)
            return True

    def pointer_scroll(self, amount: int) -> bool:
        if not self.start():
            return False
        with self._lock:
            if not self._ptr or not self._ptr_ready:
                return False
            self._mark_emulating(self._ptr, "ptr")
            steps = 120 if amount > 0 else -120
            for _ in range(abs(int(amount))):
                self._lib.ei_device_scroll_discrete(self._ptr, 0, steps)
                self._frame(self._ptr)
                time.sleep(0.04)
            return True

    def key(self, code: int, press: bool) -> bool:
        if not self.start():
            return False
        with self._lock:
            if not self._kbd or not self._kbd_ready:
                return False
            self._mark_emulating(self._kbd, "kbd")
            self._lib.ei_device_keyboard_key(self._kbd, int(code), bool(press))
            self._frame(self._kbd)
            return True

    def _connect_locked(self, socket_name: str) -> bool:
        assert self._lib is not None
        ei = self._lib.ei_new_sender(None)
        if not ei:
            return False
        self._lib.ei_configure_name(ei, b"voice-pilot")
        err = self._lib.ei_setup_backend_socket(ei, socket_name.encode("utf-8"))
        if err != 0:
            log.warning("libei could not connect to %s (%s)", socket_name, err)
            self._lib.ei_unref(ei)
            return False
        self._ei = ei
        self._socket = socket_name
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._loop, name="ei", daemon=True)
        self._thread.start()
        log.info("libei connecting to %s", socket_name)
        return True

    def _disconnect_locked(self) -> None:
        self._stop.set()
        ei, self._ei = self._ei, None
        self._ready.clear()
        self._ptr_ready = self._kbd_ready = False
        if self._ptr and self._lib:
            self._lib.ei_device_unref(self._ptr)
        if self._kbd and self._lib:
            self._lib.ei_device_unref(self._kbd)
        if self._seat and self._lib:
            self._lib.ei_seat_unref(self._seat)
        self._ptr = self._kbd = self._seat = None
        self._socket = ""
        if ei and self._lib:
            self._lib.ei_unref(ei)
        thread, self._thread = self._thread, None
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                ei = self._ei
                lib = self._lib
            if not ei or not lib:
                return
            fd = lib.ei_get_fd(ei)
            try:
                select.select([fd], [], [], 0.2)
            except (OSError, ValueError):
                return
            with self._lock:
                if self._ei is not ei:
                    return
                lib.ei_dispatch(ei)
                while True:
                    event = lib.ei_get_event(ei)
                    if not event:
                        break
                    try:
                        self._handle(event)
                    finally:
                        lib.ei_event_unref(event)

    def _handle(self, event: int) -> None:
        kind = self._lib.ei_event_get_type(event)
        if kind == EI_EVENT_CONNECT:
            log.info("libei connected")
            return
        if kind == EI_EVENT_DISCONNECT:
            log.warning("libei disconnected")
            self._ptr_ready = self._kbd_ready = False
            self._ready.clear()
            return
        if kind == EI_EVENT_SEAT_ADDED:
            seat = self._lib.ei_event_get_seat(event)
            if not seat:
                return
            if self._seat:
                self._lib.ei_seat_unref(self._seat)
            self._seat = self._lib.ei_seat_ref(seat)
            caps = []
            for cap in (
                EI_DEVICE_CAP_POINTER_ABSOLUTE,
                EI_DEVICE_CAP_BUTTON,
                EI_DEVICE_CAP_SCROLL,
                EI_DEVICE_CAP_KEYBOARD,
                EI_DEVICE_CAP_POINTER,
            ):
                if self._lib.ei_seat_has_capability(seat, cap):
                    caps.append(cap)
            if caps and self._helper:
                self._helper.vp_ei_bind(self._seat)
            elif caps:
                log.warning("skipping libei bind; helper library is missing")
            return
        if kind == EI_EVENT_DEVICE_ADDED:
            device = self._lib.ei_event_get_device(event)
            if not device:
                return
            if self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_POINTER_ABSOLUTE) or self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_BUTTON):
                if self._ptr:
                    self._lib.ei_device_unref(self._ptr)
                self._ptr = self._lib.ei_device_ref(device)
            if self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_KEYBOARD):
                if self._kbd:
                    self._lib.ei_device_unref(self._kbd)
                self._kbd = self._lib.ei_device_ref(device)
            return
        if kind == EI_EVENT_DEVICE_RESUMED:
            device = self._lib.ei_event_get_device(event)
            if device and self._ptr and (
                int(device) == int(self._ptr)
                or self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_POINTER_ABSOLUTE)
                or self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_BUTTON)
            ):
                self._ptr_ready = True
                self._mark_emulating(self._ptr, "ptr")
            if device and self._kbd and (
                int(device) == int(self._kbd)
                or self._lib.ei_device_has_capability(device, EI_DEVICE_CAP_KEYBOARD)
            ):
                self._kbd_ready = True
                self._mark_emulating(self._kbd, "kbd")
            if self._ptr_ready or self._kbd_ready:
                self._ready.set()
                log.info("libei devices ready pointer=%s keyboard=%s", self._ptr_ready, self._kbd_ready)
            return
        if kind == EI_EVENT_DEVICE_PAUSED:
            device = self._lib.ei_event_get_device(event)
            if device and self._ptr and int(device) == int(self._ptr):
                self._ptr_ready = False
                self._ptr_emulating = False
            if device and self._kbd and int(device) == int(self._kbd):
                self._kbd_ready = False
                self._kbd_emulating = False
            return
        if kind == EI_EVENT_DEVICE_REMOVED:
            device = self._lib.ei_event_get_device(event)
            if device and self._ptr and int(device) == int(self._ptr):
                self._lib.ei_device_unref(self._ptr)
                self._ptr = None
                self._ptr_ready = False
                self._ptr_emulating = False
            if device and self._kbd and int(device) == int(self._kbd):
                self._lib.ei_device_unref(self._kbd)
                self._kbd = None
                self._kbd_ready = False
                self._kbd_emulating = False

    def _mark_emulating(self, device: int, which: str) -> None:
        flag = "_ptr_emulating" if which == "ptr" else "_kbd_emulating"
        if getattr(self, flag):
            return
        self._lib.ei_device_start_emulating(device, self._seq)
        self._seq += 1
        setattr(self, flag, True)

    def _frame(self, device: int) -> None:
        self._lib.ei_device_frame(device, self._lib.ei_now(self._ei))

    def _absolute(self, fx: float, fy: float) -> tuple[float, float]:
        fx = max(0.0, min(1.0, fx))
        fy = max(0.0, min(1.0, fy))
        width, height = last_size()
        x0 = y0 = 0
        if self._ptr:
            region = self._lib.ei_device_get_region(self._ptr, 0)
            if region:
                x0 = int(self._lib.ei_region_get_x(region))
                y0 = int(self._lib.ei_region_get_y(region))
                rw = int(self._lib.ei_region_get_width(region))
                rh = int(self._lib.ei_region_get_height(region))
                if 0 < rw < 100000 and 0 < rh < 100000:
                    width, height = rw, rh
        return x0 + fx * max(1, width - 1), y0 + fy * max(1, height - 1)


gamescope_input = GamescopeInput()
