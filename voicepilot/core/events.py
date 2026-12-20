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


def _append(event: dict) -> None:
    global _next_id
    event["id"] = _next_id
    _next_id += 1
    _events.append(event)
    del _events[:-_KEEP]


def emit(kind: str, message: str, **extra) -> None:
    """kind: listening | heard | working | step | done | error | info

    Inside a task, working/step/info/heard only update that task's single progress line
    (no new event, no toast). Outside a task they are plain events, as before."""
    from voicepilot.core import progress as _progress

    current = _progress.current()
    if current is not None and kind in ("working", "step", "info", "heard"):
        log.info("[%s] %s", kind, message)
        if kind == "heard":
            current.set_title(message)
        else:
            current.detail(message)
        return
    with _cond:
        event = {"kind": kind, "message": message, "time": time.time(), **extra}
        _append(event)
        if kind == "heard":
            _status["last_text"] = message
        if kind in ("done", "error"):
            _status["last_result"] = message
        _status["updated"] = event["time"]
        _cond.notify_all()
    log.info("[%s] %s", kind, message)
    if _desktop_notify_wanted(kind):
        _notify(message, kind)


def task(state: dict) -> None:
    """Replace the task's progress event: readers only ever see its latest state."""
    with _cond:
        _events[:] = [e for e in _events if not (e.get("kind") == "task" and e.get("task") == state["task"])]
        event = {"kind": "task", "message": state.get("detail") or state.get("title") or "",
                 "time": time.time(), **state}
        _append(event)
        _status["task"] = state
        if state.get("finished"):
            _status["last_result"] = state.get("detail") or ""
        if state.get("title"):
            _status["last_text"] = state["title"]
        _status["updated"] = event["time"]
        _cond.notify_all()
    from voicepilot.hud import client as _hud
    _hud.update(state)
    if state.get("finished") and _desktop_notify_wanted("done"):
        _notify(f"{state.get('title') or 'Done'} — {state.get('detail') or ''}".strip(" —"),
                "done" if state.get("stage") == "done" else "error")


def set_state(state: str) -> None:
    with _cond:
        previous = _status.get("state")
        _status["state"] = state
        _cond.notify_all()
    from voicepilot.hud import client as _hud
    if state == "listening":
        _hud.listening()
    elif state == "idle" and previous == "listening":
        _hud.hide()  # listening ended without a command
    elif state == "off":
        _hud.stop()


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
    # One desktop notification per task (its result) and plain errors; no step spam.
    if kind not in ("done", "error"):
        return False
    from voicepilot.hud import client as _hud
    if _hud.visible():
        return False
    return time.monotonic() - _last_reader > 90 and shutil.which("notify-send") is not None


def _notify(message: str, kind: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-a", "Rory",
             "-t", "4000",
             "-u", "critical" if kind == "error" else "low",
             "Rory", message],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass
