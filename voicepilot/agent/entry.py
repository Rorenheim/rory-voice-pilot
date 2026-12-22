"""Where the daemon hands over a request: the one way in.

A few things are answered here without a model: notes and help, the answer to a waiting question, a drafted
message, and commands the user has taught. Everything else becomes a task: planned (agent/steps.py), run step by
step with typed tools, checked, and stored.
"""

from __future__ import annotations

import logging
import re
import threading

from voicepilot.core import tasks

log = logging.getLogger("voicepilot")
_warm = threading.Lock()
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
        try:
            from voicepilot import reminders

            reminders.start()
            from voicepilot.core import watchers

            watchers.start()
        except Exception:  # noqa: BLE001
            log.exception("reminders failed to start")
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
                  r"of course|please|correct|right|absolutely|definitely|certainly|fine|granted|permission granted|"
                  r"(?:that'?s|sounds) (?:fine|good|right|ok(?:ay)?|correct)|(?:yes )?you (?:can|may)|i (?:do|allow|approve|confirm)|"
                  r"ya|yah|yea|aye|uh[- ]?huh|mhm)\b", re.I)
_ONLY_YES = re.compile(r"\b(yes|yeah|yea|yep|yup|ya|yah|aye|uh|huh|mhm|sure|ok|okay|do|did|go|ahead|confirm|confirmed|approve|approved|approves|allow|"
                       r"allowed|send|it|that|this|of|course|please|correct|right|absolutely|definitely|certainly|fine|granted|permission|"
                       r"sounds|good|s|you|can|may|i|the|message|thanks|thank|rory|hey|now|just|for|me|and|so|with|have|my)\b|\W", re.I)
_NO = re.compile(r"^\W*(no|nope|nah|don'?t|do not|cancel|stop|never ?mind|deny|denied|not now|leave it)\b", re.I)


def answer_for(text: str) -> bool | None:
    """True / False when the words answer a yes/no question, else None."""
    if _NO.search(text):
        return False
    if _YES.search(text):
        return True
    return None


def anything_waiting() -> dict | None:
    """What a yes or no would be about right now: a question of the agent, or a drafted message."""
    from voicepilot.agent import engine
    from voicepilot.skills import messengers

    return engine.pending_approval() or ({"kind": "draft"} if messengers.pending() else None)


def settles(text: str) -> bool:
    """Only a yes or only a no: nothing more has to follow."""
    from voicepilot.agent import engine

    yes = answer_for(text)
    return yes is True and not _ONLY_YES.sub("", text) or yes is False and engine.is_no(text)


def _verdict(waiting: dict, text: str) -> bool | None:
    """The user's yes or no to a waiting action; None = they want something else. More words than a yes ("okay, open the
    browser") could be a new wish, and a wish must never approve anything."""
    yes = answer_for(text)
    if yes and _ONLY_YES.sub("", text) and not _is_reply(waiting, text, sure=True):
        return None
    return yes


_WAKE_CRUMB = re.compile(r"^\W*(?:(?:hey|hi|hay|okay|ok)\s+(?:rory|rori|rorie|lori)|air\s+rory|a\s+rory|errory|errori|"
                         r"rory|rori)\b[\s,.:;!?-]*", re.I)


def strip_crumbs(text: str) -> str:
    """Drop what is left of the wake word, such as "Air Rory", from the start of a request."""
    out = (text or "").strip()
    for _ in range(3):
        shorter = _WAKE_CRUMB.sub("", out, count=1).strip(" ,.!?")
        if not shorter or shorter == out:
            break
        out = shorter
    return out


REPLY = """A voice assistant asked its user a question and then heard something. Answer true when the words answer that
question, also partly, vaguely or as a correction of what was understood; false when they are a new request of their own
that has nothing to do with the question."""


def _is_reply(waiting: dict, text: str, sure: bool = False) -> bool:
    """Whether the words answer the open question, or start something else."""
    from voicepilot.core import llm

    try:
        data = llm.json_call([{"role": "system", "content": REPLY}, {"role": "user", "content":
                              f'The user had said: "{waiting.get("request")}"\nThe assistant asked: "{waiting.get("question")}"\nNow heard: "{text}"'}],
                             {"type": "object", "properties": {"answers": {"type": "boolean"}}, "required": ["answers"],
                              "additionalProperties": False}, num_predict=20)
    except tasks.Cancelled:
        raise
    except Exception:  # noqa: BLE001 - without a judge the next words count as the answer, but approve nothing
        log.exception("could not tell whether that was an answer")
        return not sure
    return data.get("answers") is not False


def _answered(text: str, task, progress, trace: dict) -> tuple[bool, str] | None:
    """A reply that needs no planning, or None. Every branch is about something already waiting or already taught."""
    from voicepilot.agent import engine
    from voicepilot.notes import voice as quick
    from voicepilot.skills import htpc, macros, messengers, watch

    reply = quick.handle(text)
    if reply is not None:
        trace.update(route="quick", skill="notes/help")
        return True, reply
    yes = answer_for(text)
    waiting = engine.pending_approval()
    if waiting:
        if waiting.get("kind") != "question":
            yes = _verdict(waiting, text)
        if _is_reply(waiting, text) if waiting.get("kind") == "question" else yes is not None:
            return resume(waiting["task_id"], True if yes is None else yes, text, task, progress, trace)
        engine.drop_waiting(waiting["task_id"])  # a new command: the waiting action is dropped, never approved
    if messengers.pending() or messengers.looks_like_confirm(text):
        if messengers.looks_like_confirm(text) or (yes and len(text.split()) <= 3):
            trace.update(route="draft", skill="confirm_send")
            return messengers.confirm()
        if messengers.looks_like_cancel(text) or (yes is False and len(text.split()) <= 3):
            trace.update(route="draft", skill="cancel_send")
            return messengers.cancel()
    elif yes is not None and len(text.split()) <= 3:
        return False, "Nothing is waiting for an answer."
    if htpc.blocked(text):
        trace.update(route="blocked", skill="blocked")
        return False, "That action is blocked."
    taught = watch.match(text)
    if taught:
        trace.update(route="learned", skill="learned", macro=taught.get("command"))
        return macros.replay(taught)
    return None


def run(text: str, task, progress, trace: dict) -> tuple[bool, str]:
    from voicepilot.agent import engine

    text = strip_crumbs(text)
    answered = _answered(text, task, progress, trace)
    if answered is not None:
        if trace.get("route") != "engine":  # resume() has said its own reply
            speak(answered[1], task, trace)
        return answered
    warm()
    trace.update(route="engine", skill="engine")
    ok, reply = engine.run(text, "voice", task.token, progress=progress)
    recent = engine.recent(1)
    if recent:
        trace["task_id"] = recent[0].get("id")
        if recent[0].get("request") == engine.HIDDEN:  # dictated into a password field: the request log forgets it too
            for key in ("text", "stt_raw", "resolved", "audio"):
                if trace.get(key):
                    trace[key] = engine.HIDDEN
    if not ok:
        from voicepilot.agent import unknown

        # The planner already chose among every tool, screen control included. Clicking around on its own after a
        # failure does things nobody asked for, so the request is only noted as a gap.
        unknown.log_gap(text, unknown._tried(trace.get("task_id")), "failed", trace.get("task_id"))
    speak(reply, task, trace)
    return ok, reply


def speak(reply: str, task, trace: dict) -> None:
    """Say the answer or question out loud for spoken requests (typed ones only show it)."""
    if trace.get("source") not in ("wake", "button", "followup") or not reply:
        return
    from voicepilot.voice import tts

    if not tts.enabled():
        return
    first = re.split(r"(?<=[.!?])\s+", reply.strip())
    tts.speak(" ".join(first[:2])[:260], cancel=task.token)
    trace["spoke"] = True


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
    ok, reply = engine.run(found["request"], found["source"] or "voice", task.token, progress=progress,
                           task_id=task_id)
    speak(reply, task, trace)
    return ok, reply
