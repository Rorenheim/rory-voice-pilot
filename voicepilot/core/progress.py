"""One progress line per task. Updates replace the task's state instead of adding events,
so the HUD and the panel show a single line that keeps changing. The history of a task's
states is its "thread" in the request log."""

import threading
import time

from voicepilot.core import events

STAGES = ("listening", "transcribing", "thinking", "acting", "looking", "speaking", "done", "failed")

_local = threading.local()


def current() -> "Progress | None":
    return getattr(_local, "progress", None)


def bind(progress: "Progress | None") -> None:
    """Make progress the target of legacy events.emit("working", ...) calls in this thread."""
    _local.progress = progress


class Progress:
    def __init__(self, task_id: int, source: str, title: str = ""):
        self.task_id = task_id
        self.source = source
        self.title = title
        self.stage_name = ""
        self.detail_text = ""
        self.step_i = 0
        self.step_n = 0
        self.step_text = ""  # the plan step's own words, for the pill
        self.app_name = ""
        self.started = time.monotonic()
        self.history: list[dict] = []
        self.finished = False
        self._lock = threading.Lock()

    def _state(self) -> dict:
        return {
            "task": self.task_id,
            "source": self.source,
            "title": self.title,
            "stage": self.stage_name,
            "detail": self.detail_text,
            "step": self.step_i,
            "steps": self.step_n,
            "step_text": self.step_text,
            "app": self.app_name,
            "elapsed": round(time.monotonic() - self.started, 2),
            "finished": self.finished,
        }

    def _publish(self, changed: bool) -> None:
        if not changed:
            return
        state = self._state()
        self.history.append({"t": state["elapsed"], "stage": state["stage"], "detail": state["detail"],
                             "step": state["step"], "steps": state["steps"], "app": state["app"]})
        events.task(state)

    def set_title(self, title: str) -> None:
        with self._lock:
            changed = bool(title) and title != self.title
            self.title = title or self.title
            self._publish(changed)

    def stage(self, name: str, detail: str = "") -> None:
        with self._lock:
            if self.finished:
                return
            changed = name != self.stage_name or detail != self.detail_text
            self.stage_name, self.detail_text = name, detail
            if name not in ("acting", "looking", "thinking", "waiting"):
                self.step_i = self.step_n = 0
                self.step_text = ""  # a plan's step counter survives thinking between actions
            self._publish(changed)

    def detail(self, text: str) -> None:
        with self._lock:
            if self.finished:
                return
            changed = text != self.detail_text
            self.detail_text = text
            self._publish(changed)

    def set_app(self, name: str) -> None:
        """The app or place the current action works in ("Steam", "Browser", the game's name)."""
        with self._lock:
            if self.finished or not name or name == self.app_name:
                return
            self.app_name = name
            self._publish(True)

    def step(self, i: int, n: int, detail: str = "") -> None:
        with self._lock:
            if self.finished:
                return
            changed = (i, n, detail) != (self.step_i, self.step_n, self.detail_text)
            self.step_i, self.step_n = i, n
            if detail:
                self.detail_text = detail
                self.step_text = detail
            self._publish(changed)

    def wait(self, question: str) -> None:
        """The task stopped at a question: it is not done, and says so until the answer comes or let_go()."""
        self.stage("waiting", question)

    def let_go(self) -> None:
        """No answer came: the pill may leave. The question itself can still be answered."""
        with self._lock:
            if not self.finished:
                self.finished = True
                self._publish(True)

    def finish(self, ok: bool, message: str) -> None:
        with self._lock:
            if self.finished:
                return
            self.finished = True
            self.stage_name = "done" if ok else "failed"
            self.detail_text = message
            self._publish(True)
