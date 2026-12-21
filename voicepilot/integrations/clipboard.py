"""Put text on the clipboard, for text the virtual keyboard can't type.

X11 and Wayland programs read different clipboards and KWin only sometimes passes one on to the other, so both are filled:
Rory owns the X11 selection (games, Game Mode), and Klipper or wl-copy the Wayland one."""

from __future__ import annotations

import logging
import os
import queue
import select
import shutil
import subprocess
import threading

from voicepilot.control import session

log = logging.getLogger("voicepilot")
LIMIT = 4000


def put(text: str) -> bool:
    """True once a clipboard holds the text."""
    text = "".join(c for c in text if c in "\n\t" or ord(c) >= 32)[:LIMIT]
    if not text.strip():
        return False
    x11, wayland = _put_x11(text), _put_klipper(text) or _put_wl_copy(text)
    return x11 or wayland


def _put_klipper(text: str) -> bool:
    try:
        import dbus

        bus = dbus.SessionBus()
        if not bus.name_has_owner("org.kde.klipper"):
            return False
        klipper = dbus.Interface(bus.get_object("org.kde.klipper", "/klipper"), "org.kde.klipper.klipper")
        klipper.setClipboardContents(text, timeout=2)
        return str(klipper.getClipboardContents(timeout=2)) == text
    except Exception as error:  # noqa: BLE001 - not KDE, or no session bus
        log.debug("clipboard: klipper: %s", error)
        return False


def _put_wl_copy(text: str) -> bool:
    if not shutil.which("wl-copy"):
        return False
    try:
        return subprocess.run(["wl-copy"], input=text, text=True, timeout=2, env=session.env(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class _Owner(threading.Thread):
    """X11 has no stored clipboard: the program that offers the text must stay and hand it out."""

    def __init__(self, display_name: str, selection: str = "CLIPBOARD"):
        super().__init__(daemon=True, name="clipboard")
        self.display_name, self.selection, self.jobs = display_name, selection, queue.Queue()

    def offer(self, text: str) -> bool:
        done: queue.Queue = queue.Queue()
        self.jobs.put((text, done))
        try:
            return done.get(timeout=2)
        except queue.Empty:
            return False

    def run(self) -> None:
        from Xlib import X, Xatom, display
        from Xlib.protocol import event

        text = ""
        try:
            d = display.Display(self.display_name)
            window = d.screen().root.create_window(0, 0, 1, 1, 0, X.CopyFromParent)
            clipboard, utf8, targets = (d.intern_atom(n) for n in (self.selection, "UTF8_STRING", "TARGETS"))
            while True:
                try:
                    text, done = self.jobs.get_nowait()
                    window.set_selection_owner(clipboard, X.CurrentTime)
                    d.sync()
                    owner = d.get_selection_owner(clipboard)
                    done.put(owner != X.NONE and owner.id == window.id)
                except queue.Empty:
                    pass
                while d.pending_events():
                    ask = d.next_event()
                    if ask.type != X.SelectionRequest:
                        continue
                    answers = {targets: (Xatom.ATOM, 32, [targets, utf8, Xatom.STRING]),
                               utf8: (utf8, 8, text.encode()), Xatom.STRING: (Xatom.STRING, 8, text.encode("latin-1", "replace"))}
                    prop = (ask.property or ask.target) if ask.target in answers else X.NONE
                    if prop:
                        ask.requestor.change_property(prop, *answers[ask.target])
                    ask.requestor.send_event(event.SelectionNotify(time=ask.time, requestor=ask.requestor, target=ask.target,
                                                                   selection=ask.selection, property=prop))
                    d.flush()
                select.select([d], [], [], 0.2)
        except Exception as error:  # noqa: BLE001 - the display went away; the next put() starts a new owner
            log.debug("clipboard: x11: %s", error)


_owner: _Owner | None = None
_lock = threading.Lock()


def _put_x11(text: str) -> bool:
    global _owner
    env = session.env()
    name = env.get("DISPLAY") or ""
    if not name:
        return False
    if env.get("XAUTHORITY"):
        os.environ["XAUTHORITY"] = env["XAUTHORITY"]  # python-xlib reads it from here
    with _lock:
        if _owner is None or not _owner.is_alive() or _owner.display_name != name:
            _owner = _Owner(name)
            _owner.start()
        return _owner.offer(text)
