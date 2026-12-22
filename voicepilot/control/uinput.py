"""Virtual keyboard, mouse, and Xbox-style gamepad.
Desktop uses /dev/uinput. Gamescope mouse and keyboard go through libei.
The keyboard map assumes a US layout."""

import logging
import re
import string
import threading
import time

from evdev import AbsInfo, UInput
from evdev import ecodes as e

from voicepilot.control import session as live_session
from voicepilot.control.ei import gamescope_input

log = logging.getLogger("voicepilot")

ABS_MAX = 32767

_US_PLAIN = {
    **{c: getattr(e, f"KEY_{c.upper()}") for c in string.ascii_lowercase},
    **{str(d): getattr(e, f"KEY_{d}") for d in range(10)},
    " ": e.KEY_SPACE, "\n": e.KEY_ENTER, "\t": e.KEY_TAB,
    "-": e.KEY_MINUS, "=": e.KEY_EQUAL, "[": e.KEY_LEFTBRACE, "]": e.KEY_RIGHTBRACE,
    "\\": e.KEY_BACKSLASH, ";": e.KEY_SEMICOLON, "'": e.KEY_APOSTROPHE, "`": e.KEY_GRAVE,
    ",": e.KEY_COMMA, ".": e.KEY_DOT, "/": e.KEY_SLASH,
}
_US_SHIFT = {
    **{c: getattr(e, f"KEY_{c}") for c in string.ascii_uppercase},
    "!": e.KEY_1, "@": e.KEY_2, "#": e.KEY_3, "$": e.KEY_4, "%": e.KEY_5, "^": e.KEY_6,
    "&": e.KEY_7, "*": e.KEY_8, "(": e.KEY_9, ")": e.KEY_0, "_": e.KEY_MINUS, "+": e.KEY_EQUAL,
    "{": e.KEY_LEFTBRACE, "}": e.KEY_RIGHTBRACE, "|": e.KEY_BACKSLASH, ":": e.KEY_SEMICOLON,
    '"': e.KEY_APOSTROPHE, "~": e.KEY_GRAVE, "<": e.KEY_COMMA, ">": e.KEY_DOT, "?": e.KEY_SLASH,
}

# Names the vision model may use for single keys.
PAD_BUTTONS = {
    "a": e.BTN_SOUTH, "south": e.BTN_SOUTH, "cross": e.BTN_SOUTH,
    "b": e.BTN_EAST, "east": e.BTN_EAST, "circle": e.BTN_EAST,
    "x": e.BTN_NORTH, "square": e.BTN_WEST,
    "y": e.BTN_WEST, "triangle": e.BTN_NORTH,
    "west": e.BTN_WEST, "north": e.BTN_NORTH,
    "lb": e.BTN_TL, "l1": e.BTN_TL, "rb": e.BTN_TR, "r1": e.BTN_TR,
    "back": e.BTN_SELECT, "select": e.BTN_SELECT, "view": e.BTN_SELECT,
    "start": e.BTN_START, "menu": e.BTN_START, "guide": e.BTN_MODE, "xbox": e.BTN_MODE,
    "ls": e.BTN_THUMBL, "l3": e.BTN_THUMBL, "rs": e.BTN_THUMBR, "r3": e.BTN_THUMBR,
}
PAD_AXES = {
    "lx": e.ABS_X, "ly": e.ABS_Y, "rx": e.ABS_RX, "ry": e.ABS_RY,
    "lt": e.ABS_Z, "l2": e.ABS_Z, "rt": e.ABS_RZ, "r2": e.ABS_RZ,
}
PAD_STICK_MAX = 32767
PAD_TRIGGER_MAX = 255

KEY_NAMES = {
    "esc": e.KEY_ESC, "escape": e.KEY_ESC, "enter": e.KEY_ENTER, "return": e.KEY_ENTER,
    "space": e.KEY_SPACE, "tab": e.KEY_TAB, "backspace": e.KEY_BACKSPACE, "delete": e.KEY_DELETE,
    "up": e.KEY_UP, "down": e.KEY_DOWN, "left": e.KEY_LEFT, "right": e.KEY_RIGHT,
    "pageup": e.KEY_PAGEUP, "pagedown": e.KEY_PAGEDOWN, "home": e.KEY_HOME, "end": e.KEY_END,
    "shift": e.KEY_LEFTSHIFT, "ctrl": e.KEY_LEFTCTRL, "alt": e.KEY_LEFTALT,
    "back": e.KEY_BACK,
    **{f"f{n}": getattr(e, f"KEY_F{n}") for n in range(1, 13)},
    **{c: getattr(e, f"KEY_{c.upper()}") for c in string.ascii_lowercase},
    **{str(d): getattr(e, f"KEY_{d}") for d in range(10)},
}


def typeable(text: str) -> bool:
    return all(c in _US_PLAIN or c in _US_SHIFT for c in text)


class Devices:
    """Keyboard and pointer stay up. The virtual pad is held for a whole command thread."""

    def __init__(self):
        self._lock = threading.Lock()
        self._kbd: UInput | None = None
        self._ptr: UInput | None = None
        self._pad: UInput | None = None
        self._pad_holds = 0

    def start(self) -> None:
        """Create keyboard/pointer, and Gamescope libei, before Steam or a game chooses devices.

        The virtual pad stays down until a command thread holds it, so Steam does not see a
        controller connect and disconnect on every model step."""
        with self._lock:
            if live_session.session() == "gamescope":
                pass
            else:
                try:
                    self._keyboard()
                    self._pointer()
                except Exception as error:  # noqa: BLE001 - UInputError is no OSError; made on first use instead
                    log.warning("no virtual keyboard or pointer yet, trying again when one is needed: %s", error)
        if live_session.session() == "gamescope":
            if gamescope_input.start(timeout=3.0):
                log.info("gamescope libei input ready")
            else:
                log.warning("gamescope libei input was not ready; will retry on first use")

    def hold_pad(self) -> None:
        """Connect the virtual pad and keep it until release_pad()."""
        with self._lock:
            self._pad_holds += 1
            try:
                self._gamepad()
            except Exception:  # noqa: BLE001 - missing /dev/uinput must not abort the command
                log.exception("could not create the virtual gamepad")

    def release_pad(self) -> None:
        """Drop one hold. The pad disconnects only when the last holder lets go."""
        with self._lock:
            if self._pad_holds > 0:
                self._pad_holds -= 1
            if self._pad_holds == 0:
                self._close_pad_locked()

    def drop_idle_pad(self) -> None:
        """Disconnect a pad that was created mid-thread and is no longer held."""
        with self._lock:
            if self._pad_holds == 0:
                self._close_pad_locked()

    def pad_held(self) -> bool:
        with self._lock:
            return self._pad is not None

    def _ei(self) -> bool:
        return live_session.session() == "gamescope" and gamescope_input.start(timeout=2.5)

    def _keyboard(self) -> UInput:
        if self._kbd is None:
            keys = sorted(set(_US_PLAIN.values()) | set(_US_SHIFT.values()) | set(KEY_NAMES.values())
                          | {e.KEY_LEFTSHIFT, e.KEY_LEFTCTRL, e.KEY_V})
            self._kbd = UInput({e.EV_KEY: keys}, name="voice-pilot keyboard")
            time.sleep(0.4)
        return self._kbd

    def _pointer(self) -> UInput:
        if self._ptr is None:
            caps = {
                e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
                e.EV_ABS: [
                    (e.ABS_X, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                    (e.ABS_Y, AbsInfo(0, 0, ABS_MAX, 0, 0, 0)),
                ],
                e.EV_REL: [e.REL_WHEEL],
            }
            self._ptr = UInput(caps, name="voice-pilot pointer")
            time.sleep(0.4)
        return self._ptr

    def _gamepad(self) -> UInput:
        if self._pad is None:
            caps = {
                e.EV_KEY: sorted(set(PAD_BUTTONS.values())),
                e.EV_ABS: [
                    (e.ABS_X, AbsInfo(0, -PAD_STICK_MAX, PAD_STICK_MAX, 16, 128, 0)),
                    (e.ABS_Y, AbsInfo(0, -PAD_STICK_MAX, PAD_STICK_MAX, 16, 128, 0)),
                    (e.ABS_RX, AbsInfo(0, -PAD_STICK_MAX, PAD_STICK_MAX, 16, 128, 0)),
                    (e.ABS_RY, AbsInfo(0, -PAD_STICK_MAX, PAD_STICK_MAX, 16, 128, 0)),
                    (e.ABS_Z, AbsInfo(0, 0, PAD_TRIGGER_MAX, 0, 0, 0)),
                    (e.ABS_RZ, AbsInfo(0, 0, PAD_TRIGGER_MAX, 0, 0, 0)),
                    (e.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0)),
                    (e.ABS_HAT0Y, AbsInfo(0, -1, 1, 0, 0, 0)),
                ],
            }
            self._pad = UInput(
                caps,
                name="Microsoft X-Box 360 pad",
                vendor=0x045E,
                product=0x028E,
                version=0x0110,
                bustype=e.BUS_USB,
            )
            log.info("virtual gamepad connected")
            time.sleep(0.6)
        return self._pad

    def tap(self, code: int, modifiers: tuple[int, ...] = (), hold: float = 0.03) -> None:
        if self._ei():
            for mod in modifiers:
                gamescope_input.key(mod, True)
            gamescope_input.key(code, True)
            time.sleep(hold)
            gamescope_input.key(code, False)
            for mod in reversed(modifiers):
                gamescope_input.key(mod, False)
            time.sleep(0.012)
            return
        with self._lock:
            kbd = self._keyboard()
            for mod in modifiers:
                kbd.write(e.EV_KEY, mod, 1)
            kbd.write(e.EV_KEY, code, 1)
            kbd.syn()
            time.sleep(hold)
            kbd.write(e.EV_KEY, code, 0)
            for mod in reversed(modifiers):
                kbd.write(e.EV_KEY, mod, 0)
            kbd.syn()
            time.sleep(0.012)

    def type_text(self, text: str) -> None:
        for char in text:
            if char in _US_PLAIN:
                self.tap(_US_PLAIN[char], hold=0.012)
            elif char in _US_SHIFT:
                self.tap(_US_SHIFT[char], (e.KEY_LEFTSHIFT,), hold=0.012)

    def paste(self) -> None:
        self.tap(e.KEY_V, (e.KEY_LEFTCTRL,))

    def key(self, name: str) -> bool:
        parts = [p.strip().lower() for p in name.replace("-", "+").split("+") if p.strip()]
        codes = [KEY_NAMES.get(p) for p in parts]
        if not codes or any(c is None for c in codes):
            return False
        *mods, main = codes
        self.tap(main, tuple(mods), hold=0.06)
        return True

    def move(self, fx: float, fy: float) -> None:
        """Move to a fraction (0..1) of the whole screen."""
        if self._ei() and gamescope_input.pointer_move(fx, fy):
            return
        with self._lock:
            ptr = self._pointer()
            ptr.write(e.EV_ABS, e.ABS_X, int(max(0.0, min(1.0, fx)) * ABS_MAX))
            ptr.write(e.EV_ABS, e.ABS_Y, int(max(0.0, min(1.0, fy)) * ABS_MAX))
            ptr.syn()

    def click(self, fx: float, fy: float, button: str = "left") -> None:
        code = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}.get(button, e.BTN_LEFT)
        self.move(fx, fy)
        time.sleep(0.12)  # games often only react to a click after a hover frame
        if self._ei() and gamescope_input.pointer_button(button, True):
            time.sleep(0.06)
            gamescope_input.pointer_button(button, False)
            return
        with self._lock:
            ptr = self._pointer()
            ptr.write(e.EV_KEY, code, 1)
            ptr.syn()
            time.sleep(0.06)
            ptr.write(e.EV_KEY, code, 0)
            ptr.syn()

    def right_click(self, fx: float, fy: float) -> None:
        self.click(fx, fy, "right")

    def drag(self, fx: float, fy: float, tx: float, ty: float) -> None:
        self.move(fx, fy)
        time.sleep(0.08)
        if self._ei() and gamescope_input.pointer_button("left", True):
            time.sleep(0.05)
            self.move(tx, ty)
            time.sleep(0.05)
            gamescope_input.pointer_button("left", False)
            return
        with self._lock:
            ptr = self._pointer()
            ptr.write(e.EV_KEY, e.BTN_LEFT, 1)
            ptr.syn()
        time.sleep(0.05)
        self.move(tx, ty)
        time.sleep(0.05)
        with self._lock:
            ptr = self._pointer()
            ptr.write(e.EV_KEY, e.BTN_LEFT, 0)
            ptr.syn()

    def scroll(self, fx: float, fy: float, amount: int) -> None:
        self.move(fx, fy)
        time.sleep(0.05)
        if self._ei() and gamescope_input.pointer_scroll(amount):
            return
        with self._lock:
            ptr = self._pointer()
            step = 1 if amount > 0 else -1
            for _ in range(abs(amount)):
                ptr.write(e.EV_REL, e.REL_WHEEL, step)
                ptr.syn()
                time.sleep(0.04)

    def pad_button(self, name: str, hold: float = 0.12) -> bool:
        key = (name or "").strip().lower().replace("button", "").replace("press", "").strip()
        aliases = {
            "d-pad up": "dup", "dpad up": "dup", "up": "dup",
            "d-pad down": "ddown", "dpad down": "ddown", "down": "ddown",
            "d-pad left": "dleft", "dpad left": "dleft", "left": "dleft",
            "d-pad right": "dright", "dpad right": "dright", "right": "dright",
        }
        key = aliases.get(key, key)
        hat = {"dup": (0, -1), "ddown": (0, 1), "dleft": (-1, 0), "dright": (1, 0)}.get(key)
        if hat:
            self.pad_hat(*hat, hold=hold)
            return True
        if key in ("lt", "l2", "rt", "r2"):
            self.pad_trigger(key, 1.0, hold=hold)
            return True
        code = PAD_BUTTONS.get(key)
        if code is None:
            return False
        with self._lock:
            pad = self._gamepad()
            pad.write(e.EV_KEY, code, 1)
            pad.syn()
            time.sleep(max(0.04, hold))
            pad.write(e.EV_KEY, code, 0)
            pad.syn()
        return True

    def steam_screenshot(self) -> None:
        """Steam button + right trigger: Steam's own screenshot shortcut on this kind of pad, in games and on its pages."""
        with self._lock:
            fresh = self._pad is None
            pad = self._gamepad()
            if fresh:
                time.sleep(1.5)  # Steam has to take the new pad on first
            pad.write(e.EV_KEY, e.BTN_MODE, 1)
            pad.syn()
            time.sleep(0.3)
            pad.write(e.EV_ABS, e.ABS_RZ, PAD_TRIGGER_MAX)
            pad.syn()
            time.sleep(0.2)
            pad.write(e.EV_ABS, e.ABS_RZ, 0)
            pad.syn()
            time.sleep(0.15)
            pad.write(e.EV_KEY, e.BTN_MODE, 0)
            pad.syn()

    def pad_hat(self, x: int, y: int, hold: float = 0.12) -> None:
        with self._lock:
            pad = self._gamepad()
            pad.write(e.EV_ABS, e.ABS_HAT0X, int(x))
            pad.write(e.EV_ABS, e.ABS_HAT0Y, int(y))
            pad.syn()
            time.sleep(max(0.04, hold))
            pad.write(e.EV_ABS, e.ABS_HAT0X, 0)
            pad.write(e.EV_ABS, e.ABS_HAT0Y, 0)
            pad.syn()

    def pad_trigger(self, name: str, amount: float = 1.0, hold: float = 0.12) -> None:
        axis = PAD_AXES["lt" if name in ("lt", "l2") else "rt"]
        value = int(max(0.0, min(1.0, amount)) * PAD_TRIGGER_MAX)
        with self._lock:
            pad = self._gamepad()
            pad.write(e.EV_ABS, axis, value)
            pad.syn()
            time.sleep(max(0.04, hold))
            pad.write(e.EV_ABS, axis, 0)
            pad.syn()

    def pad_stick(self, stick: str, x: float, y: float, hold: float = 0.25) -> bool:
        side = (stick or "left").strip().lower()
        if side in ("left", "l", "ls"):
            ax, ay = e.ABS_X, e.ABS_Y
        elif side in ("right", "r", "rs"):
            ax, ay = e.ABS_RX, e.ABS_RY
        else:
            return False
        vx = int(max(-1.0, min(1.0, x)) * PAD_STICK_MAX)
        vy = int(max(-1.0, min(1.0, y)) * PAD_STICK_MAX)
        with self._lock:
            pad = self._gamepad()
            pad.write(e.EV_ABS, ax, vx)
            pad.write(e.EV_ABS, ay, vy)
            pad.syn()
            time.sleep(max(0.05, hold))
            pad.write(e.EV_ABS, ax, 0)
            pad.write(e.EV_ABS, ay, 0)
            pad.syn()
        return True

    def pad_command(self, goal: str) -> tuple[bool, str]:
        """Run a short spoken pad command such as 'press A' or 'left stick up'."""
        text = (goal or "").strip().lower()
        if not text:
            return False, "Say a controller button or stick."
        if re_any_button(text):
            self.pad_button("a", hold=0.16)
            self.pad_button("start", hold=0.16)
            self.key("enter")
            self.key("space")
            return True, "Pressed A, Start, Enter, and Space."
        hold = 0.18
        if "long" in text or "hold" in text:
            hold = 0.7
        stick = None
        if "right stick" in text or "right analog" in text:
            stick = "right"
        elif "left stick" in text or "left analog" in text or "stick" in text:
            stick = "left"
        if stick:
            x = y = 0.0
            if "left" in text:
                x = -1.0
            if "right" in text:
                x = 1.0
            if "up" in text:
                y = -1.0
            if "down" in text:
                y = 1.0
            if x == 0.0 and y == 0.0:
                return False, "Say which way to move the stick."
            self.pad_stick(stick, x, y, hold=hold)
            return True, f"Moved the {stick} stick."
        token = text
        for prefix in ("press ", "hit ", "push ", "tap ", "hold "):
            if token.startswith(prefix):
                token = token[len(prefix):]
        token = token.replace("the ", "").replace(" button", "").strip()
        if self.pad_button(token, hold=hold):
            return True, f"Pressed {token}."
        return False, f'Unknown controller input "{goal}".'

    def _close_pad_locked(self) -> None:
        pad, self._pad = self._pad, None
        if pad is None:
            return
        try:
            pad.close()
        except OSError:
            pass
        log.info("virtual gamepad disconnected")

    def close(self) -> None:
        with self._lock:
            self._pad_holds = 0
            for dev in (self._kbd, self._ptr):
                if dev is not None:
                    try:
                        dev.close()
                    except OSError:
                        pass
            self._kbd = self._ptr = None
            self._close_pad_locked()
        gamescope_input.stop()


def re_any_button(text: str) -> bool:
    return bool(re.search(r"\bany\b", text) and re.search(r"\b(key|button|press|controller)\b", text)) or bool(
        re.search(r"\bpress any\b", text)
    )


devices = Devices()
