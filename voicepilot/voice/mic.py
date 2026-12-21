"""One shared microphone stream (pw-record, raw 16 kHz mono s16) fanned out to listeners.
It runs only while someone holds it: the wake word detector, or a command being recorded."""

import collections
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
_RING_S = 3.0  # covers the wake phrase for the Whisper check


class MicStream:
    def __init__(self):
        self._lock = threading.Lock()
        self._listeners: dict = {}
        self._proc: subprocess.Popen | None = None
        self._retrying = False
        self._watching = False
        self._target = ""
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

    def _sources(self) -> list[str]:
        names = []
        for line in self._run(["pactl", "list", "short", "sources"]).splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            name = parts[1]
            if name.endswith(".monitor"):
                continue
            names.append(name)
        return names

    def pick_source(self) -> str:
        """Configured mic, else the default source, else any real capture device."""
        wanted = str(config.load().get("mic") or "").strip()
        sources = self._sources()
        if wanted and (wanted in sources or not sources):
            return wanted
        default = self._run(["pactl", "get-default-source"])
        if default and not default.endswith(".monitor") and (default in sources or not sources):
            return default
        return sources[0] if sources else ""

    def _linked(self) -> bool:
        links = self._run(["pw-link", "-l"])
        return "pw-record:" in links

    def _start(self) -> None:
        argv = ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--raw"]
        target = self.pick_source()
        self._target = target
        if target:
            argv += ["--target", target]
        argv.append("-")
        self.ring.clear()
        self._proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        threading.Thread(target=self._pump, args=(self._proc,), name="mic", daemon=True).start()
        log.info("mic on%s", f" ({target})" if target else "")

    def _ensure_watch(self) -> None:
        if self._watching:
            return
        self._watching = True
        threading.Thread(target=self._watch, name="mic-watch", daemon=True).start()

    def _watch(self) -> None:
        """Restart capture if the source vanished and pw-record stayed up unlinked."""
        misses = 0
        try:
            while True:
                time.sleep(1.5)
                with self._lock:
                    if not self._listeners:
                        return
                    proc = self._proc
                    target = self._target
                if proc is None or proc.poll() is not None:
                    misses = 0
                    continue
                wanted = self.pick_source()
                lost = (not self._linked()) or (wanted and target and wanted != target)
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
        delay = 0.4
        try:
            while True:
                time.sleep(delay)
                delay = min(delay * 2, 5.0)
                with self._lock:
                    if not self._listeners:
                        return
                    if self._proc is not None:
                        return
                    if not self.pipewire_ready():
                        continue
                    try:
                        self._start()
                        log.info("mic restarted")
                        return
                    except OSError:
                        log.exception("mic restart failed")
        finally:
            with self._lock:
                self._retrying = False
                if self._listeners and self._proc is None:
                    self._retrying = True
                    threading.Thread(target=self._retry_later, name="mic-retry", daemon=True).start()

    def _retry_later(self) -> None:
        time.sleep(0.5)
        self._retry()


mic = MicStream()
