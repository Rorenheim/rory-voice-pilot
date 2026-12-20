"""Push-to-talk: read key/button events from every input device (passive, never grabbed)."""

import logging
import selectors
import threading
import time

import evdev
from evdev import ecodes as e

from voicepilot.core import config

log = logging.getLogger("voicepilot")

_RESCAN_S = 5.0


class Listener(threading.Thread):
    def __init__(self, on_press, on_release):
        super().__init__(name="ptt", daemon=True)
        self.on_press = on_press
        self.on_release = on_release
        self._sel = selectors.DefaultSelector()
        self._devices: dict[str, evdev.InputDevice] = {}
        self._held: dict[str, set[int]] = {}  # device name -> codes held now
        self._active = False
        self._learn: dict | None = None
        self._learn_done = threading.Event()

    # ---- devices -------------------------------------------------------
    def _rescan(self) -> None:
        paths = set(evdev.list_devices())
        for path in list(self._devices):
            if path not in paths:
                self._drop(path)
        for path in paths - set(self._devices):
            try:
                dev = evdev.InputDevice(path)
            except OSError:
                continue
            if dev.name.startswith("voice-pilot") or e.EV_KEY not in dev.capabilities():
                dev.close()
                continue
            self._devices[path] = dev
            self._sel.register(dev, selectors.EVENT_READ)

    def _drop(self, path: str) -> None:
        dev = self._devices.pop(path, None)
        if dev is None:
            return
        try:
            self._sel.unregister(dev)
        except (KeyError, ValueError):
            pass
        try:
            dev.close()
        except OSError:
            pass

    def device_names(self) -> list[str]:
        return sorted({d.name for d in self._devices.values()})

    # ---- learning ------------------------------------------------------
    def learn(self, timeout: float = 10.0) -> dict | None:
        """Wait for the user to press (and release) a button or chord; return {device, codes, names}."""
        self._learn = {"device": "", "peak": set(), "held": set()}
        self._learn_done.clear()
        got = self._learn_done.wait(timeout)
        result, self._learn = self._learn, None
        if not got or not result or not result["peak"]:
            return None
        codes = sorted(result["peak"])
        names = []
        for code in codes:
            name = e.KEY.get(code) or e.BTN.get(code) or str(code)
            names.append(name[0] if isinstance(name, list) else name)
        return {"device": result["device"], "codes": codes, "names": names}

    def _learn_event(self, dev_name: str, code: int, value: int) -> None:
        learn = self._learn
        if learn is None:
            return
        if value == 1:
            if not learn["held"]:
                learn["device"] = dev_name
                learn["peak"] = set()
            learn["held"].add(code)
            if len(learn["held"]) > len(learn["peak"]):
                learn["peak"] = set(learn["held"])
        elif value == 0:
            learn["held"].discard(code)
            if not learn["held"] and learn["peak"]:
                self._learn_done.set()

    # ---- main loop -----------------------------------------------------
    def _chord_held(self, cfg_ptt: dict) -> bool:
        codes = set(cfg_ptt.get("codes") or [])
        if not codes:
            return False
        want = cfg_ptt.get("device") or ""
        if want:
            held = self._held.get(want, set())
        else:
            held = set().union(*self._held.values()) if self._held else set()
        return codes <= held

    def run(self) -> None:
        last_scan = 0.0
        while True:
            now = time.monotonic()
            if now - last_scan > _RESCAN_S:
                self._rescan()
                last_scan = now
            try:
                ready = self._sel.select(timeout=_RESCAN_S)
            except OSError:
                ready = []
            cfg_ptt = config.load()["ptt"]
            for key, _mask in ready:
                dev = key.fileobj
                try:
                    batch = list(dev.read())
                except BlockingIOError:
                    continue
                except OSError:  # unplugged
                    self._held.pop(dev.name, None)
                    self._drop(dev.path)
                    continue
                for event in batch:
                    if event.type != e.EV_KEY or event.value == 2:
                        continue
                    held = self._held.setdefault(dev.name, set())
                    if event.value == 1:
                        held.add(event.code)
                    else:
                        held.discard(event.code)
                    if self._learn is not None:
                        self._learn_event(dev.name, event.code, event.value)
                        continue
                    pressed = self._chord_held(cfg_ptt)
                    if pressed and not self._active:
                        self._active = True
                        self._fire(self.on_press)
                    elif not pressed and self._active:
                        self._active = False
                        self._fire(self.on_release)

    @staticmethod
    def _fire(callback) -> None:
        try:
            callback()
        except Exception:
            log.exception("push-to-talk callback failed")
