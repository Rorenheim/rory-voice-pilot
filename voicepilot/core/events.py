"""In-memory event list for toasts. Readers long-poll with the last id they saw."""

import logging
import shutil
import subprocess
import threading
import time

log = logging.getLogger("voicepilot")

_cond = threading.Condition()
_events: list[dict] = []
_next_id = 1
_status = {"state": "idle", "last_text": "", "last_result": "", "updated": 0.0}
_KEEP = 50


def emit(kind: str, message: str, **extra) -> None:
    """kind: listening | heard | working | step | done | error | info"""
    global _next_id
    with _cond:
        event = {"id": _next_id, "kind": kind, "message": message, "time": time.time(), **extra}
        _next_id += 1
        _events.append(event)
        del _events[:-_KEEP]
        if kind == "heard":
            _status["last_text"] = message
        if kind in ("done", "error"):
            _status["last_result"] = message
        _status["updated"] = event["time"]
        _cond.notify_all()
    log.info("[%s] %s", kind, message)
    if _desktop_notify_wanted(kind):
        _notify(message, kind)


def set_state(state: str) -> None:
    with _cond:
        _status["state"] = state
        _cond.notify_all()


def status() -> dict:
    with _cond:
        return dict(_status, last_id=_next_id - 1)


def since(last_id: int, timeout: float) -> list[dict]:
    deadline = time.monotonic() + max(0.0, min(timeout, 30.0))
    with _cond:
        while True:
            fresh = [e for e in _events if e["id"] > last_id]
            remaining = deadline - time.monotonic()
            if fresh or remaining <= 0:
                return fresh
            _cond.wait(remaining)


# Desktop notifications only when no Decky frontend has asked for events recently,
# so the same toast does not show twice in Game Mode.
_last_reader = 0.0


def mark_reader() -> None:
    global _last_reader
    _last_reader = time.monotonic()


def _desktop_notify_wanted(kind: str) -> bool:
    if kind not in ("listening", "heard", "working", "step", "done", "error", "info"):
        return False
    return time.monotonic() - _last_reader > 90 and shutil.which("notify-send") is not None


def _notify(message: str, kind: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Rory",
             "-t", "2500" if kind in ("working", "step") else "4000",
             "-u", "critical" if kind == "error" else "low",
             "Rory", message],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass
