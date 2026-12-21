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


def warm_in_background() -> None:
    threading.Thread(target=warm, daemon=True, name="agent-warm").start()


def use_engine(text: str) -> bool:
    if not config.load().get("agent_engine", True):
        return False
    from voicepilot.router import planner, rules
    from voicepilot.skills import answers, htpc, messengers, watch

    text = planner.strip_crumbs(text)
    if htpc.blocked(text) or messengers.pending():
        return False
    if _SEQUENCE.search(text) or len(planner.split(text)) >= 2:
        return True
    if rules.match(text) or watch.match(text):
        return False
    if answers.looks_like_game_fact(text) or answers.looks_like_question(text):
        return False
    return True


def run(text: str, task, progress, trace: dict) -> tuple[bool, str]:
    from voicepilot.agent import engine

    warm()
    trace.update(route="engine", skill="engine")
    ok, reply = engine.run(text, "voice", task.token, progress=progress)
    recent = engine.recent(1)
    if recent:
        trace["task_id"] = recent[0].get("id")
    return ok, reply
