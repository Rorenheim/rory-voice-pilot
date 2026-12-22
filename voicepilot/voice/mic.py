"""One shared microphone stream (pw-record, raw 16 kHz mono s16) fanned out to listeners.
It runs only while someone holds it: the wake word detector, or a command being recorded."""

import collections
import json
import logging
import os
import subprocess
import threading
import time

from voicepilot.core import config

log = logging.getLogger("voicepilot")

RATE = 16000
CHUNK_BYTES = 1600  # 50 ms
CHUNK_S = CHUNK_BYTES / 2 / RATE
_MISSING_S = 12.0  # without a microphone this long: say so (a headset may just be switching)
_RING_S = 3.0  # covers the wake phrase for the Whisper check


class MicStream:
    def __init__(self):
        self._lock = threading.Lock()
        self._listeners: dict = {}
        self._proc: subprocess.Popen | None = None
        self._retrying = False
        self._watching = False
        self._target = ""
        self._started = 0.0
        self._delay = 0.4
        self._gone_since = 0.0
        self.missing = False       # no microphone is connected
        self.on_missing = None     # called with True / False when that changes
        self.ring: collections.deque = collections.deque(maxlen=int(_RING_S / CHUNK_S))

    def hold(self, who: str, listener) -> None:
        """Start the stream if needed and send every chunk to listener(chunk)."""
        with self._lock:
            self._listeners[who] = listener
            if self._proc is None:
                self._start()
            self._ensure_watch()

    def let_go(self, who: str) -> None:
        with self._lock:
            self._listeners.pop(who, None)
            if not self._listeners:
                self._stop()

    @property
    def running(self) -> bool:
        return self._proc is not None

    def recent(self, seconds: float) -> bytes:
        """Audio from just before now, to keep words said together with the wake phrase."""
        chunks = list(self.ring)
        keep = int(seconds / CHUNK_S)
        return b"".join(chunks[-keep:]) if keep else b""

    def pipewire_ready(self) -> bool:
        runtime = os.environ.get("XDG_RUNTIME_DIR") or config.RUNTIME_DIR
        sock = os.path.join(runtime, "pipewire-0")
        if os.path.exists(sock):
            return True
        try:
            proc = subprocess.run(["pw-cli", "info", "0"], capture_output=True, timeout=2)
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def wait_for_pipewire(self, timeout: float = 45.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.pipewire_ready():
                return True
            time.sleep(0.4)
        log.warning("PipeWire was not ready after %.0f s", timeout)
        return False

    def _run(self, argv: list[str], timeout: float = 2.0) -> str:
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return (proc.stdout or "").strip()

    def _sources(self) -> list[dict]:
        """Capture devices: name, and plugged = False when the socket reports that nothing is in it."""
        try:
            found = json.loads(self._run(["pactl", "-f", "json", "list", "sources"]) or "[]")
        except ValueError:
            found = []
        out = []
        for source in found:
            name = source.get("name") or ""
            if not name or name.endswith(".monitor"):
                continue
            ports = source.get("ports") or []
            active = [p for p in ports if p.get("name") == source.get("active_port")] or ports
            out.append({"name": name, "plugged": not active or any(p.get("availability") != "not available" for p in active)})
        return out

    def pick_source(self) -> str:
        """Configured mic, else the default source, else a Bluetooth headset, USB, anything else.
        A socket with nothing plugged in is no microphone; "" means there is none."""
        wanted = str(config.load().get("mic") or "").strip()
        sources = self._sources()
        names = [s["name"] for s in sources]
        if wanted and wanted in names:
            return wanted  # chosen by hand: some sockets can't tell whether something is plugged in
        usable = [s["name"] for s in sources if s["plugged"]]
        if not usable:
            return ""
        default = self._run(["pactl", "get-default-source"])
        if default in usable:
            return default
        return sorted(usable, key=lambda n: (not n.startswith("bluez"), "usb" not in n.lower()))[0]

    def _linked(self) -> bool:
        links = self._run(["pw-link", "-l"])
        return "pw-record:" in links

    def _note(self, found: bool) -> None:
        """Tell the listener when the microphone is gone for good or back (not on every hiccup)."""
        now = time.monotonic()
        if found:
            self._gone_since = 0.0
        elif not self._gone_since:
            self._gone_since = now
        missing = not found and now - self._gone_since >= _MISSING_S
        if missing == self.missing or (not found and not missing):
            return
        self.missing = missing
        log.info("no microphone is connected" if missing else "a microphone is connected again")
        if self.on_missing is not None:
            threading.Thread(target=self.on_missing, args=(missing,), daemon=True, name="mic-missing").start()

    def _start(self) -> None:
        argv = ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--raw"]
        target = self.pick_source()
        self._target = target
        self._note(bool(target))
        if not target:
            return  # _watch starts it as soon as there is one
        argv += ["--target", target]
        argv.append("-")
        self.ring.clear()
        self._started = time.monotonic()
        self._proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        threading.Thread(target=self._pump, args=(self._proc,), name="mic", daemon=True).start()
        log.info("mic on (%s)", target)

    def _ensure_watch(self) -> None:
        if self._watching:
            return
        self._watching = True
        threading.Thread(target=self._watch, name="mic-watch", daemon=True).start()

    def _watch(self) -> None:
        """Follow the microphone: start when one appears, move when another one is the right one, and
        restart when the source vanished and pw-record stayed up unlinked."""
        misses = 0
        try:
            while True:
                time.sleep(1.5)
                with self._lock:
                    if not self._listeners:
                        return
                    proc = self._proc
                    target = self._target
                    retrying = self._retrying
                if proc is None and not retrying:
                    if self.pick_source():
                        with self._lock:
                            if self._proc is None and self._listeners:
                                self._start()
                    else:
                        self._note(False)
                    continue
                if proc is None or proc.poll() is not None:
                    misses = 0
                    continue
                wanted = self.pick_source()
                lost = wanted != target or not self._linked()
                misses = misses + 1 if lost else 0
                if misses < 2:
                    continue
                log.warning("mic lost its source; restarting")
                with self._lock:
                    if self._proc is proc and self._listeners:
                        self._stop()
                        try:
                            self._start()
                            log.info("mic restarted")
                        except OSError:
                            log.exception("mic restart failed")
                misses = 0
        finally:
            with self._lock:
                self._watching = False
                if self._listeners:
                    self._ensure_watch()

    def _stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.info("mic off")

    def _pump(self, proc: subprocess.Popen) -> None:
        buf = b""
        while True:
            data = proc.stdout.read(CHUNK_BYTES)
            if not data:
                break
            buf += data
            while len(buf) >= CHUNK_BYTES:
                chunk, buf = buf[:CHUNK_BYTES], buf[CHUNK_BYTES:]
                self.ring.append(chunk)
                with self._lock:
                    listeners = list(self._listeners.values())
                for listener in listeners:
                    try:
                        listener(chunk)
                    except Exception:
                        log.exception("mic listener failed")
        with self._lock:
            if self._proc is proc:  # ended on its own, e.g. PipeWire not ready yet
                self._proc = None
                log.warning("mic stream ended")
                if self._listeners and not self._retrying:
                    self._retrying = True
                    threading.Thread(target=self._retry, name="mic-retry", daemon=True).start()

    def _retry(self) -> None:
        # A stream that keeps ending right away (sound isn't up yet at boot) is tried less and less often.
        self._delay = 0.4 if time.monotonic() - self._started > 5.0 else min(self._delay * 2, 8.0)
        delay = self._delay
        try:
            while True:
                time.sleep(delay)
                delay = self._delay = min(delay * 2, 8.0)
                with self._lock:
                    if not self._listeners:
                        return
                    if self._proc is not None:
                        return
                    if not self.pipewire_ready():
                        continue
                    try:
                        self._start()
                        return
                    except OSError:
                        log.exception("mic restart failed")
        finally:
            with self._lock:
                self._retrying = False
                if self._listeners and self._proc is None and self._target:  # without a source _watch waits for one
                    self._retrying = True
                    threading.Thread(target=self._retry_later, name="mic-retry", daemon=True).start()

    def _retry_later(self) -> None:
        time.sleep(0.5)
        self._retry()


mic = MicStream()
