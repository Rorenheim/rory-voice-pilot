"""The conversation thread: what was said and done in the last few minutes.

Without it every utterance is a brand-new task, so "not in settings, in Steam", "do that" or "type it
there" mean nothing. The thread lives while a task runs or for thread_idle_s (1.5 min, a setting) after the last
exchange; then it resets and the next request starts fresh.

resolve() turns a follow-up or correction into a standalone request (one small model call, only when the
words actually lean on the thread). block() is the short "Conversation so far" text the planner and
executor see. record() is called once per finished request.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque

from voicepilot.core import config

log = logging.getLogger("voicepilot")

MAX_TURNS = 6
_lock = threading.Lock()

# Words that only make sense with what came before.
_FOLLOWUP = re.compile(
    r"^\W*(no|nope|not|don'?t|do not|instead|actually|also|and|now|then|again|same|try again|you didn'?t|"
    r"wrong|that'?s (wrong|not)|not that|the other|another|more|less|undo|go back|back|next|previous|"
    r"do (it|that|this)|that one|this one|it|there|him|her|them|why|what about|how about|ok(ay)? (now|so|and))\b"
    r"|\b(it|that|this|there|him|her|them|those|these|the same|one more|instead|again|the (first|second|third|"
    r"last|other) one|previous|you (just )?(opened|did|said|made|created)|i (said|meant|asked))\b",
    re.I,
)
_RESET = re.compile(r"^\W*(start over|new topic|forget (that|it|this)|never ?mind( all that)?|something else)\W*$",
                    re.I)


class Thread:
    def __init__(self) -> None:
        self.turns: deque = deque(maxlen=MAX_TURNS)
        self.focus: dict = {}
        self.last = 0.0
        self.busy = False

    def empty(self) -> bool:
        return not self.turns


_thread = Thread()


def _idle_s() -> float:
    return float(config.load().get("thread_idle_s") or 90)


def current() -> Thread:
    """The live thread, reset first if it went quiet for too long."""
    global _thread
    with _lock:
        if _thread.turns and not _thread.busy and time.monotonic() - _thread.last > _idle_s():
            log.info("conversation: idle for %.0f s, starting a new one", time.monotonic() - _thread.last)
            _thread = Thread()
        return _thread


def reset() -> None:
    global _thread
    with _lock:
        _thread = Thread()


def begin() -> None:
    with _lock:
        _thread.busy = True
        _thread.last = time.monotonic()


def record(trace: dict) -> None:
    """One finished request: what the user said, what Rory did and replied."""
    text = str(trace.get("text") or "").strip()
    asked = _asked_for_ok(trace.get("task_id")) if trace.get("ok") else ""
    if not text:  # the answer came from the panel: the turn that asked now has its result
        with _lock:
            for turn in _thread.turns:
                if trace.get("task_id") and turn.get("task_id") == trace.get("task_id"):
                    turn.update(rory=str(trace.get("result") or "")[:240], ok=bool(trace.get("ok")))
        return
    if asked:  # a model that reads the question itself repeats it instead of doing the step
        trace = {**trace, "result": "(not done yet: waiting for the user's yes)"}
    turn = {"user": text, "rory": str(trace.get("result") or "")[:240], "ok": bool(trace.get("ok")),
            "route": trace.get("route"), "task_id": trace.get("task_id"),
            "resolved": trace.get("resolved") or ""}
    tools = _task_tools(trace.get("task_id"))
    if tools:
        turn["did"] = tools
    with _lock:
        _thread.turns.append(turn)
        _thread.busy = False
        _thread.last = time.monotonic()
        _update_focus(turn, tools)


def _asked_for_ok(task_id) -> bool:
    if not task_id:
        return False
    try:
        from voicepilot.agent import engine

        waiting = engine.pending_approval()
        return bool(waiting and waiting["task_id"] == task_id and waiting.get("kind") != "question")
    except Exception:  # noqa: BLE001 - the thread is a hint
        return False


def _task_tools(task_id) -> list[str]:
    if not task_id:
        return []
    try:
        from voicepilot.agent import store

        out = []
        for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool' ORDER BY id", int(task_id)):
            data = store.loads(row["data"], {})
            if (data.get("result") or {}).get("repeat"):
                continue
            args = data.get("args") or {}
            short = ", ".join(f"{k}={str(v)[:40]}" for k, v in args.items())
            out.append(f"{data.get('tool')}({short})")
        return out[-6:]
    except Exception:  # noqa: BLE001 - the thread is a hint, never a failure
        return []


def _update_focus(turn: dict, tools: list[str]) -> None:
    for call in tools:
        name, _, rest = call.partition("(")
        args = dict(re.findall(r"(\w+)=([^,)]*)", rest))
        if name in ("web_search", "browser_go"):
            _thread.focus["app"] = "browser"
            _thread.focus["page"] = args.get("query") or args.get("url") or ""
        elif name in ("app_open", "app_start"):
            _thread.focus["app"] = args.get("name") or ""
        elif name.startswith("steam_"):
            _thread.focus["app"] = "Steam"
            if args.get("page"):
                _thread.focus["page"] = args["page"] + (f" / {args['tab']}" if args.get("tab") else "")
            if args.get("friend"):
                _thread.focus["friend"] = args["friend"]
            if args.get("game"):
                _thread.focus["game"] = args["game"]
        elif name.startswith("notes_") and args.get("title"):
            _thread.focus["note"] = args["title"]


def block(limit_chars: int = 1600) -> str:
    """'Conversation so far' for prompts; empty when there is nothing to lean on."""
    thread = current()
    if thread.empty():
        return ""
    lines = []
    for turn in thread.turns:
        did = f" [did: {'; '.join(turn['did'])}]" if turn.get("did") else ""
        lines.append(f"User: {turn['user']}\nRory: {turn['rory'] or ('done' if turn['ok'] else 'failed')}{did}")
    if thread.focus:
        lines.append("Currently in focus: " + ", ".join(f"{k}={v}" for k, v in thread.focus.items() if v))
    text = "\n".join(lines)
    return text[-limit_chars:]


def leans_on_thread(text: str) -> bool:
    return bool(_FOLLOWUP.search(text or "")) and not current().empty()


def wants_reset(text: str) -> bool:
    return bool(_RESET.match(text or ""))


REWRITE = """You turn the user's latest words into one standalone request for Rory, a PC and Steam voice
assistant, using the conversation so far. Resolve "it", "that", "there", "him", "the other one", corrections
("no, not in settings, in Steam") and complaints ("you didn't press enter, do that") into the concrete thing
the user wants done NOW, with real names from the conversation. Keep the user's exact words for any text to
type or send. If the latest words are already a complete new request unrelated to the conversation, return
them unchanged. kind: "followup" (continues or uses the last thing), "correction" (the last result was wrong;
redo it the right way), or "new". JSON only.
Examples:
- After "Go to my friends list in Steam" / "Opening your Steam friends list": "who of them is online?" ->
  {"request": "Which of my Steam friends are online?", "kind": "followup"}
- After "Go to my friends list in Steam" / "Opened Steam Friends & Chat settings": "Not in settings, but in
  Steam" -> {"request": "Open my Steam friends list itself, not the Friends & Chat settings tab", "kind":
  "correction"}
- After "Search for cats on the web" / "Searched": "You didn't press enter. Do that." -> {"request": "Press
  Enter in the browser's search box", "kind": "correction"}
- After "Open Discord": "send Alex hi there" -> {"request": "Send the message 'hi there' to Alex in
  Discord", "kind": "followup"}"""
_SCHEMA = {"type": "object", "properties": {
    "request": {"type": "string"},
    "kind": {"type": "string", "enum": ["followup", "correction", "new"]}},
    "required": ["request", "kind"]}


_AGAIN = re.compile(r"^\W*(?:(?:sorry|uh+m?|um+|wait|rory|please|can you|could you)\W+)*(?:(?:say|tell me|repeat) (?:that|it)(?: again| once more)?|"
                    r"say again|come again|what did you (?:just )?say|what was that|pardon(?: me)?|i didn'?t (?:hear|catch) (?:that|you))"
                    r"(?:\W+(?:please|again))*\W*$", re.I)


def said_before(text: str) -> str | None:
    """The last reply, when the user asks to hear it again. None = they ask for something else."""
    if not _AGAIN.match(text or ""):
        return None
    turns = current().turns
    return next((t["rory"] for t in reversed(turns) if t.get("rory")), None) or "I haven't said anything yet."


def resolve(text: str) -> tuple[str, str]:
    """(standalone request, kind). Unchanged and "new" unless the words lean on the thread."""
    if not leans_on_thread(text):
        return text, "new"
    try:
        from voicepilot.agent import engine, entry

        if entry.answer_for(text) is not None and len(text.split()) <= 3:
            return text, "new"  # a bare yes / no is an answer, never an action to invent
        from voicepilot.discovery import onboarding

        if onboarding.active():
            return text, "new"  # an answer to a setup question
        if engine.pending_approval():
            return text, "new"  # an answer to Rory's question goes to the waiting step, untouched
    except Exception:  # noqa: BLE001
        pass
    from voicepilot.core import llm

    try:
        data = llm.json_call([
            {"role": "system", "content": REWRITE},
            {"role": "user", "content": f"Conversation so far:\n{block()}\n\nLatest words: {text}"},
        ], _SCHEMA, num_predict=160)
    except Exception:  # noqa: BLE001 - fall back to the words as said
        log.exception("conversation: rewrite failed")
        return text, "new"
    request = str((data or {}).get("request") or "").strip()
    kind = str((data or {}).get("kind") or "new")
    if not request or len(request) > 400:
        return text, "new"
    problem = rewrite_problem(text, request, block())
    if problem:
        log.info("conversation: rewrite %r -> %r rejected (%s)", text, request, problem)
        return text, "new"
    log.info("conversation: %r -> %r (%s)", text, request, kind)
    return request, kind


_GLUE = {"a", "an", "the", "it", "its", "that", "this", "these", "those", "there", "here", "them", "him", "her",
         "his", "their", "they", "he", "she", "one", "ones", "other", "same", "again", "too", "also", "and", "or",
         "but", "not", "no", "nope", "yes", "do", "did", "does", "done", "don't", "didn't", "you", "your", "i", "me",
         "my", "we", "us", "our", "to", "in", "on", "at", "of", "for", "with", "from", "by", "up", "out", "is", "are",
         "was", "were", "be", "been", "back", "once", "more", "so", "then", "now", "just", "please", "ok", "okay", "what", "who", "which",
         "why", "how", "about", "instead", "actually", "said", "meant", "asked", "want", "wanted", "can", "could",
         "should", "would", "will", "go", "get", "make", "made", "let", "let's", "hey", "rory", "thing", "something"}


# "No, you still didn't click on it, you need to ...": words about what went wrong, not about what is wanted.
_COMPLAINT = re.compile(r"^\W*(?:no|nope|wrong|hey)?[\s,.!]*(?:you|it|that|this|rory)\s+(?:still\s+|just\s+|again\s+)*"
                        r"(?:failed|fail|did ?n[o']?t|didnt|have ?n[o']?t|were ?n[o']?t|was ?n[o']?t|never|got it wrong|missed)\b", re.I)
_WHINE = {"still", "failed", "fail", "fails", "failing", "need", "needs", "have", "has", "haven't", "wrong", "didnt", "wasn't", "never",
          "nothing", "happened", "happens", "work", "worked", "working", "missed", "got", "properly", "correctly", "use", "using", "try", "tried"}


def is_complaint(text: str) -> bool:
    return bool(_COMPLAINT.search(text or ""))


def _content(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w not in _GLUE and len(w) > 1]


def _kept(word: str, words: set[str]) -> bool:
    return any(w == word or (min(len(w), len(word)) >= 4 and (w.startswith(word[:4]) and word.startswith(w[:4])))
               for w in words)


def rewrite_problem(said: str, rewritten: str, thread: str) -> str:
    """Why a rewrite must not replace the user's words ("" = it is fine):
    - it dropped something the user named (their own words always win over the conversation), or
    - it added a name that is neither in the user's words nor anywhere in the conversation."""
    out_words = set(_content(rewritten))
    needless = _WHINE if is_complaint(said) else set()
    dropped = [w for w in _content(said) if w not in needless and not _kept(w, out_words)]
    if dropped:
        return "dropped " + ", ".join(dropped[:3])
    seen = set(_content(said)) | set(_content(thread))
    names = re.findall(r"(?<![.!?]\s)(?<!^)\b[A-Z][\w'&-]+", rewritten)
    invented = [n for n in names if not _kept(n.lower(), seen)]
    if invented:
        return "added " + ", ".join(invented[:3])
    return ""


def not_english(text: str) -> bool:
    """Mostly non-Latin letters: Rory understands English only, so it must not act on a guess."""
    letters = [c for c in text or "" if c.isalpha()]
    if len(letters) < 4:
        return False
    latin = sum(1 for c in letters if "a" <= c.lower() <= "z")
    return latin / len(letters) < 0.6


# Questions about Rory's own behaviour are answered from what it actually did, never from general knowledge.
_ABOUT_ME = re.compile(r"\b(why|what|how|when|did|were|was)\b[^.?!]{0,40}\b(you|rory|u)\b|"
                       r"\b(you|rory)\b[^.?!]{0,20}\b(just|did|do|doing|done|said|opened|closed)\b", re.I)


_QUOTED = re.compile(r"[\"“]|\b(?:say|saying|says|tell|write|type|send|message|reply|ask|search|google|note)\b", re.I)


def about_rory(text: str) -> bool:
    text = _QUOTED.split(text or "", maxsplit=1)[0]  # "say how are you doing?" asks a friend, not Rory
    return bool(_ABOUT_ME.search(text or "")) and bool(re.search(r"\?|^\W*(why|what|how|did|were)\b", text or "",
                                                                   re.I))


def _register() -> None:
    from voicepilot.agent import tools as registry

    @registry.tool("assistant_what_happened", "assistant",
                   "What Rory itself did recently in this conversation: each request, the actions it took "
                   "(tools and arguments) and what it replied. Use it to answer questions about Rory's own "
                   "behaviour (\"why did you…\", \"what did you just do\"); explain from these facts only.", {}, [])
    def assistant_what_happened() -> dict:
        thread = current()
        turns = [{"user": t["user"], "rory": t["rory"], "ok": t["ok"], "did": t.get("did") or []}
                 for t in thread.turns]
        if not turns:
            try:
                from voicepilot.agent import engine

                for task in reversed(engine.recent(3)):
                    turns.append({"user": task.get("request"), "rory": task.get("result"),
                                  "did": _task_tools(task.get("id"))})
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "turns": turns[-6:], "focus": thread.focus}


try:
    _register()
except Exception:  # noqa: BLE001 - the registry may load later
    pass
