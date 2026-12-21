"""Tasks that can be cancelled at once, and a manager where a new task replaces the running one.

A CancelToken is a threading.Event, so older code that takes `cancel` and calls
`cancel.is_set()` keeps working. Cancelling also runs cleanup callbacks registered with
on_cancel(): kill a subprocess, close an Ollama stream, stop speech, release held input.
Code deep in a call stack finds its task's token with current_token().
"""

import itertools
import logging
import threading
import time

log = logging.getLogger("voicepilot")


def _cancel_message(reason: str) -> str:
    if reason == "replaced":
        return "Replaced by a new command."
    if reason == "stalled":
        return "I'm stuck on that."
    return "Stopped."


class Cancelled(BaseException):
    """Raised by CancelToken.check() and sleep() once the task was cancelled.

    A BaseException (like KeyboardInterrupt), so the many `except Exception:` blocks in
    older skill code cannot swallow a cancel and carry on."""


class CancelToken(threading.Event):
    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._callbacks: list = []
        self.reason = ""

    def set(self, reason: str = "") -> None:  # noqa: A003 - keeps the Event API
        with self._lock:
            if self.is_set():
                return
            self.reason = reason or "cancelled"
            super().set()
            callbacks, self._callbacks = self._callbacks, []
        for callback in reversed(callbacks):
            try:
                callback()
            except Exception:
                log.exception("cancel cleanup failed")

    cancel = set

    def on_cancel(self, callback):
        """Run callback when cancelled (now, if already cancelled). Returns a remover."""
        with self._lock:
            if not self.is_set():
                self._callbacks.append(callback)
                def remove():
                    with self._lock:
                        if callback in self._callbacks:
                            self._callbacks.remove(callback)
                return remove
        callback()
        return lambda: None

    def check(self) -> None:
        if self.is_set():
            raise Cancelled(self.reason)

    def sleep(self, seconds: float) -> None:
        if self.wait(max(0.0, seconds)):
            raise Cancelled(self.reason)


_local = threading.local()
_NEVER = CancelToken()  # for code that runs outside any task


def current_token() -> CancelToken:
    return getattr(_local, "token", None) or _NEVER


def current_task():
    return getattr(_local, "task", None)


_ids = itertools.count(1)


def abandonable(fn, *args, **kwargs):
    """Run blocking I/O that cannot be interrupted (DNS, connect, read) in a helper thread.

    The caller returns at once with Cancelled when the task is cancelled; the helper thread
    is left to finish or time out on its own. Outside a task it just calls fn."""
    token = current_token()
    if token is _NEVER:
        return fn(*args, **kwargs)
    box: dict = {}

    def work():
        try:
            box["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - handed back to the caller
            box["error"] = exc
        finally:
            done.set()

    done = threading.Event()
    remove = token.on_cancel(done.set)
    threading.Thread(target=work, daemon=True, name="abandonable").start()
    try:
        done.wait()
    finally:
        remove()
    token.check()
    if "error" in box:
        raise box["error"]
    return box.get("value")


class Task:
    def __init__(self, fn, title: str, source: str):
        self.id = next(_ids)
        self.fn = fn
        self.title = title
        self.source = source
        self.token = CancelToken()
        self.thread: threading.Thread | None = None
        self.result: tuple[bool, str] | None = None
        self.started = time.monotonic()
        self.done = threading.Event()

    @property
    def alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()


class TaskManager:
    """Exactly one current task. submit() cancels the current one and starts the new one."""

    UNWIND_S = 0.3

    def __init__(self, on_finish=None):
        self._lock = threading.Lock()
        self.current: Task | None = None
        self.on_finish = on_finish  # (task, ok, message, error) -> None

    @property
    def busy(self) -> bool:
        task = self.current
        return task is not None and task.alive

    def cancel(self, reason: str = "stopped") -> bool:
        with self._lock:
            task = self.current
        if task is None or not task.alive:
            return False
        task.token.set(reason)
        return True

    def submit(self, fn, title: str = "", source: str = "api") -> Task:
        """fn(task) -> (ok, message). A task still running is cancelled first."""
        with self._lock:
            old = self.current
            task = Task(fn, title, source)
            self.current = task
        if old is not None and old.alive:
            old.token.set("replaced")
            old.done.wait(self.UNWIND_S)
            if old.alive:
                log.warning("task %s did not stop within %.1f s; starting task %s anyway",
                            old.id, self.UNWIND_S, task.id)
        task.thread = threading.Thread(target=self._run, args=(task,), name=f"task-{task.id}", daemon=True)
        task.thread.start()
        return task

    def _run(self, task: Task) -> None:
        _local.token = task.token
        _local.task = task
        ok, message, error = False, "", None
        try:
            ok, message = task.fn(task)
            if task.token.is_set():
                ok, message = False, _cancel_message(task.token.reason)
        except Cancelled:
            ok = False
            message = _cancel_message(task.token.reason)
        except Exception as exc:  # the task failed; the service keeps running
            log.exception("task %s failed", task.id)
            ok, message, error = False, f"Failed: {exc}", exc
        finally:
            task.result = (ok, message)
            _local.token = None
            _local.task = None
            task.done.set()
            if self.on_finish is not None:
                try:
                    self.on_finish(task, ok, message, error)
                except Exception:
                    log.exception("task finish hook failed")
