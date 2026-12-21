"""Where the daemon hands a request to the v3 engine.

Single commands that a rule or a learned command already handles keep the fast path (no model, under
0.1 s). Everything else, including every multi-step request, becomes an engine task: planned, run step
by step with typed tools, verified, and stored.
"""

from __future__ import annotations

import logging
import re
import threading

from voicepilot.core import config

log = logging.getLogger("voicepilot")
_warm = threading.Lock()
# Sequencing words: any of these means several actions, so the engine plans them.
_SEQUENCE = re.compile(r"->|→|>|\b(then|after that|afterwards|and after|once (that'?s|it'?s) done|followed by|"
                       r"next|finally)\b|\band (also |then )?(open|go|set|change|turn|close|quit|launch|start|"
                       r"type|click|search|find|join|send|message|pause|resume|switch|enable|disable|make|put|"
                       r"move|take|play|mute|unmute)\b", re.I)
_ready = False


def warm() -> None:
    """Load the tool registry (and start the MCP servers) once, off the request path if possible."""
    global _ready
    with _warm:
        if _ready:
            return
        from voicepilot.agent import tools

        tools.load()
        _ready = True
    try:
        from voicepilot.discovery import scan

        if scan.games_changed():
            log.info("discovery: installed games changed: %s", scan.refresh_games())
    except Exception:  # noqa: BLE001 - discovery must never block requests
        log.exception("discovery refresh failed")


def warm_in_background(pilot=None) -> None:
    """Load tools off the request path; then continue a task a restart interrupted, if it is recent."""
    def job():
        warm()
        if pilot is None:
            return
        from voicepilot.agent import engine

        def runner(task_id, request):
            log.info("resuming task %d after a restart: %s", task_id, request)
            pilot.submit(lambda task, trace, progress: _continue(task_id, request, task, progress, trace),
                         "resume", title=request)
        try:
            engine.resume_unfinished(runner)
        except Exception:  # noqa: BLE001
            log.exception("resuming tasks failed")
    threading.Thread(target=job, daemon=True, name="agent-warm").start()


def _continue(task_id: int, request: str, task, progress, trace: dict) -> tuple[bool, str]:
    from voicepilot.agent import engine

    trace.update(route="engine", skill="engine", task_id=task_id, resumed=True, text=request)
    return engine.run(request, "voice", task.token, progress=progress, task_id=task_id)


_YES = re.compile(r"^\W*(yes|yeah|yep|yup|sure|ok(ay)?|do it|go ahead|confirm(ed)?|approve[ds]?|allow(ed)?|send it|"
                  r"of course|please do|correct|right)\b", re.I)
_NO = re.compile(r"^\W*(no|nope|nah|don'?t|do not|cancel|stop|never ?mind|deny|denied|not now|leave it)\b", re.I)


def answer_for(text: str) -> bool | None:
    """True / False when the words answer a yes/no question, else None."""
    if _NO.search(text):
        return False
    if _YES.search(text):
        return True
    return None


def use_engine(text: str) -> bool:
    if not config.load().get("agent_engine", True):
        return False
    from voicepilot.notes import voice as quick

    if quick.matches(text):
        return True  # notes and "what can you do" are answered in run() without the LLM
    from voicepilot.agent import engine

    waiting = engine.pending_approval()
    if waiting:
        if waiting.get("kind") == "question" or answer_for(text) is not None:
            return True  # it answers the waiting task
        engine.drop_waiting(waiting["task_id"])  # a new command replaces the waiting one
    elif answer_for(text) is not None and len(text.split()) <= 3:
        return False  # a bare yes/no with nothing waiting is not a task (the old path handles drafts)
    from voicepilot.router import planner, rules
    from voicepilot.skills import answers, htpc, messengers, watch

    text = planner.strip_crumbs(text)
    if htpc.blocked(text) or messengers.pending():
        return False
    from voicepilot.agent import context

    if context.is_teaching(text):
        return True  # preferences, procedures and corrections are learned by the engine
    if _SEQUENCE.search(text) or len(planner.split(text)) >= 2:
        return True
    if rules.match(text) or watch.match(text):
        return False
    if answers.looks_like_game_fact(text) or answers.looks_like_question(text):
        return False
    return True


def run(text: str, task, progress, trace: dict) -> tuple[bool, str]:
    from voicepilot.agent import engine

    from voicepilot.notes import voice as quick

    reply = quick.handle(text)
    if reply is not None:
        trace.update(route="quick", skill="notes/help")
        return True, reply
    warm()
    trace.update(route="engine", skill="engine")
    waiting = engine.pending_approval()
    if waiting:
        yes = answer_for(text)
        return resume(waiting["task_id"], True if yes is None else yes, text, task, progress, trace)
    ok, reply = engine.run(text, "voice", task.token, progress=progress)
    recent = engine.recent(1)
    if recent:
        trace["task_id"] = recent[0].get("id")
    return ok, reply


def resume(task_id: int, yes: bool, text: str, task, progress, trace: dict) -> tuple[bool, str]:
    """Record the user's answer and carry on with the waiting task from its saved state."""
    from voicepilot.agent import engine

    warm()
    found = engine.get(int(task_id))
    if not found or found["status"] != "waiting_user":
        return False, "Nothing is waiting for an answer."
    engine.answer(task_id, yes, text)
    trace.update(route="engine", skill="engine", task_id=task_id, answer="yes" if yes else "no")
    if progress is not None:
        progress.set_title(found["request"])
    return engine.run(found["request"], found["source"] or "voice", task.token, progress=progress, task_id=task_id)
