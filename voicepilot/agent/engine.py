"""Task Engine: every request becomes a persistent task with a plan of steps.

The engine, not the model, owns progress. Rows in SQLite hold the request, the plan, each
step's state (pending / running / done / failed / waiting_user / skipped), every tool call and
its result, and the verification. A restart resumes from the first step that is not done.

Per step the model gets only: the request, the plan with states, this step's goal, recent
observations, retrieved memory, the environment, and the tools of the request's domains. It
answers with tool calls, or with one of the control tools (step_done, step_failed, ask_user,
revise_plan). A change only counts once the tool's verify() re-reads the real state and agrees;
a failed or unverified call is never repeated as-is, and after MAX_RECOVERY alternatives the
step fails.
"""

from __future__ import annotations

import json
import os
import re
import logging
import threading
import time

from voicepilot import memory
from voicepilot.agent import context, model, store
from voicepilot.agent import tools as registry
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")

MAX_TURNS_PER_STEP = 6
MAX_RECOVERY = 2
MAX_STEPS = 8
MAX_REPLANS = 3
MAX_GOAL_ROUNDS = 2

REPLANNER = """You revise the remaining plan of a task for Rory (Linux gaming PC assistant) after new results.
Given the request, the steps done with their results, and the old remaining steps, return the remaining
steps that now make sense. If a cause was found, the next steps fix that cause and then verify it.
A setting in a game's config file can be fixed while the game is closed. If "Not done yet" says what is
missing, return the steps that do it. Drop steps that no longer apply. Return [] only if the request is
fully handled. JSON only."""
APPROVAL_TIMEOUT_S = 120

CONTROL = [
    {"type": "function", "function": {"name": "step_done", "description": "This step is finished. summary = what "
     "you found or changed, with the evidence.", "parameters": {"type": "object", "properties": {
         "summary": {"type": "string"}}, "required": ["summary"]}}},
    {"type": "function", "function": {"name": "step_failed", "description": "This step cannot be done with the "
     "available tools. reason = why.", "parameters": {"type": "object", "properties": {
         "reason": {"type": "string"}}, "required": ["reason"]}}},
    {"type": "function", "function": {"name": "ask_user", "description": "Ask the user a short question when "
     "you need a choice or a fact only they know.", "parameters": {"type": "object", "properties": {
         "question": {"type": "string"}}, "required": ["question"]}}},
    {"type": "function", "function": {"name": "revise_plan", "description": "Replace the remaining steps when "
     "what you learned changes the plan. steps = new remaining step goals in order.", "parameters": {
         "type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"}}},
         "required": ["steps"]}}},
]
CONTROL_NAMES = {c["function"]["name"] for c in CONTROL}

PLANNER = """You plan tasks for Rory, an assistant that manages a Linux gaming PC (Steam, Game Mode/gamescope,
KDE, PipeWire audio, game config files). You do not play games.
Write the shortest ordered plan of concrete steps that fully achieves the request, ending with a step
that checks the result when something is changed. Each step is one short goal in plain words with the
concrete names and values from the request (e.g. "Move the game's audio to the USB headset"), never a bare
tool name. Opening something is one step; the steps after it act inside what was opened (type, press keys,
pick an item), they never open it again. "Search the web for X" is one step (web_search), not "open the
browser" plus "search". A check step after opening something only looks at the screen. A question is one
step that reads the answer; never add a check step to a question.
For "find out why / fix" requests: inspect first (state, settings, logs), then fix the cause, then verify.
When the request names an action that a tool performs ("verify the game files", "check for updates",
"pause downloads"), the plan is to run that tool; do not replace it with inspecting things yourself, and do
not add checks of unrelated areas (sound, logs) the request does not mention.
Follow the user's remembered procedures and constraints when they apply.
Never start, close, pause or restart a game, Steam or the PC unless the request asks for exactly that.
If the user is telling you a preference, rule or procedure to remember ("remember", "from now on",
"I prefer", "always", "never"), the plan is to save it with the memory tools; do not carry it out now.
JSON only."""

EXECUTOR = """You carry out one step of a task for Rory, an assistant that manages a Linux gaming PC.
Use the tools to do the step. Prefer reading the real state over guessing. Several tool calls in one
reply are fine when they are independent. When the step's goal is met, call step_done with the evidence.
Changes are checked automatically after a tool runs; if a check fails, try a different approach, never
the identical call. Tools marked [sensitive] ask the user first. Stay inside this step; later steps
come later. Respect the user's remembered preferences and constraints.
If the step cannot apply right now (e.g. the game is not running, so it has no audio stream), call
step_done and say so: that is a valid result, not a failure.
Keyboard keys (Enter, Escape, Tab, shortcuts) use keyboard_press; text goes in with keyboard_type; never the
gamepad for keys. To check what something looks like now, call screen_observe; never re-open it.
Anything visible on screen (buttons, links, banners, popups, dialogs, menus and fields in apps, web pages
and game menus): use the ui tools with the mouse and keyboard. ui_look shows what is there; ui_click clicks a
label, a '#<n>' element or a described icon and reports whether the screen changed; ui_type fills a field;
ui_key presses keys; ui_scroll scrolls. If ui_click says nothing changed, look again and pick something
else; never claim it worked. Use the controller (gamescope_press) only for Steam's Big Picture menus and
game menus that ignore the mouse. Switch or focus another window only when the target is in that window.
When the environment shows an active game and the user does not name Steam, settings, menus, chat and
controls mean that game's own: open its menu with game_menu, read its buttons with game_controls, then use
the ui tools inside the game. Steam is only the platform behind it.
Never play the game itself: menus and settings only."""

REPLY = """Write Rory's reply to the user in 1-3 short sentences. Start with what was done or found, in the
user's own terms (e.g. "Your Steam friends list is open; nobody is online." or "The game was muted when
unfocused; I turned that off."). Say "saved" only when something was saved. Mention checking only if it
matters ("I couldn't confirm it worked"). Claim something is done only when Outcome is success; for
"not finished" say what is still missing, for "unverified" say what you did and that you couldn't confirm it. Use ONLY facts from "What happened" and the evidence lines; never guess
causes that are not there. Plain words, no lists, no tool names."""



# ---- persistence ------------------------------------------------------------------------
def _event(task_id: int, kind: str, data) -> None:
    store.execute("INSERT INTO events (task_id, t, kind, data) VALUES (?,?,?,?)", task_id, store.now(), kind,
                  store.dumps(data))


def _set_task(task_id: int, **fields) -> None:
    fields["updated"] = store.now()
    cols = ", ".join(f"{k}=?" for k in fields)
    store.execute(f"UPDATE tasks SET {cols} WHERE id=?", *[store.dumps(v) if isinstance(v, (dict, list)) else v
                                                            for v in fields.values()], task_id)


def _set_step(step_id: int, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    store.execute(f"UPDATE steps SET {cols} WHERE id=?", *[store.dumps(v) if isinstance(v, (dict, list)) else v
                                                            for v in fields.values()], step_id)


def _steps(task_id: int) -> list[dict]:
    return store.rows("SELECT * FROM steps WHERE task_id=? ORDER BY idx", task_id)


def _write_plan(task_id: int, goals: list[str], start_idx: int = 0) -> None:
    store.execute("DELETE FROM steps WHERE task_id=? AND idx>=? AND status='pending'", task_id, start_idx)
    for i, goal in enumerate(goals[:MAX_STEPS]):
        store.execute("INSERT INTO steps (task_id, idx, goal, status) VALUES (?,?,?,?)",
                      task_id, start_idx + i, goal, "pending")
    _set_task(task_id, plan=[s["goal"] for s in _steps(task_id)])


def create(request: str, source: str) -> int:
    return store.execute("INSERT INTO tasks (request, source, status, created, updated, pid) VALUES (?,?,?,?,?,?)",
                         request, source, "running", store.now(), store.now(), os.getpid())


def get(task_id: int) -> dict | None:
    task = store.row("SELECT * FROM tasks WHERE id=?", task_id)
    if not task:
        return None
    for key in ("plan", "environment", "memories"):
        task[key] = store.loads(task[key], task[key])
    task["steps"] = [dict(s, args=store.loads(s["args"], s["args"]), result=store.loads(s["result"], s["result"]))
                     for s in _steps(task_id)]
    task["events"] = [dict(e, data=store.loads(e["data"], e["data"]))
                      for e in store.rows("SELECT * FROM events WHERE task_id=? ORDER BY id", task_id)]
    waiting = pending_approval()
    task["pending_approval"] = waiting if waiting and waiting["task_id"] == task_id else None
    return task


def recent(limit: int = 30) -> list[dict]:
    return store.rows("SELECT id, request, source, status, domain, result, created, finished FROM tasks "
                      "ORDER BY id DESC LIMIT ?", limit)


# ---- approvals ---------------------------------------------------------------------------
class NeedsUser(Exception):
    """A step needs the user's answer: the task is saved as waiting and resumes on the answer."""

    def __init__(self, question: str):
        super().__init__(question)
        self.question = question


def pending_approval(max_age_s: float = 900) -> dict | None:
    """The newest task waiting for the user's yes/no or answer, if it is recent."""
    row = store.row("SELECT id, request FROM tasks WHERE status='waiting_user' ORDER BY id DESC LIMIT 1")
    if not row:
        return None
    ask = store.row("SELECT data, t FROM events WHERE task_id=? AND kind='ask' ORDER BY id DESC LIMIT 1",
                    row["id"])
    if not ask or time.time() - float(ask["t"] or 0) > max_age_s:
        return None
    data = store.loads(ask["data"], {})
    return {"task_id": row["id"], "request": row["request"], "kind": data.get("kind"),
            "question": data.get("question"), "key": data.get("key")}


def answer(task_id: int, yes: bool, text: str = "") -> bool:
    """Record the user's answer to the task's open question; the caller then resumes the task."""
    ask = store.row("SELECT data FROM events WHERE task_id=? AND kind='ask' ORDER BY id DESC LIMIT 1", int(task_id))
    if not ask:
        return False
    data = store.loads(ask["data"], {})
    _event(int(task_id), "answer", {"key": data.get("key"), "yes": bool(yes), "text": text})
    return True


def drop_waiting(task_id: int) -> None:
    """The user moved on to something else: the waiting task is cancelled."""
    _set_task(int(task_id), status="cancelled", finished=store.now())


def _given(task_id: int, key: str) -> dict | None:
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='answer' ORDER BY id DESC", task_id):
        data = store.loads(row["data"], {})
        if data.get("key") == key:
            return data
    return None


def _done_before(task_id: int, tool: str) -> bool:
    """Whether this task already ran the tool successfully: an approved sensitive action runs once per task."""
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        data = store.loads(row["data"], {})
        result = data.get("result") or {}
        if data.get("tool") == tool and result.get("ok") and result.get("verified") is not False \
                and not result.get("repeat"):
            return True
    return False


def _wait_for_user(task_id: int, step_id: int, kind: str, question: str, token, progress, key: str = "",
                   extra: dict | None = None) -> dict:
    """Return the user's answer if they already gave it (on resume); otherwise save the question and stop."""
    key = key or question
    given = _given(task_id, key)
    if given is not None:
        _set_step(step_id, status="running")
        return given
    _set_step(step_id, status="waiting_user", note=question)
    _set_task(task_id, status="waiting_user")
    _event(task_id, "ask", {"kind": kind, "question": question, "key": key, **(extra or {})})
    if progress is not None:
        progress.stage("waiting", question)
    try:
        from voicepilot.core import events

        events.emit("ask", question, task_id=task_id, kind=kind)
    except Exception:  # noqa: BLE001
        pass
    raise NeedsUser(question)


# ---- planning ------------------------------------------------------------------------------
def _memory_text(found: dict) -> str:
    parts = []
    for p in found.get("preferences") or []:
        parts.append(f"- preference ({p['scope']}): {p['key']} = {p['value']}")
    for p in found.get("procedures") or []:
        parts.append(f"- procedure '{p['name']}' ({p['scope']}): steps {p['steps']}; never: {p['constraints']}")
    for e in found.get("episodes") or []:
        parts.append(f"- earlier ({e['scope']}): '{e['symptom']}' -> cause: {e['cause']}; fix: {e['fix']}; "
                     f"{'verified' if e['verified'] else 'unverified'}")
    return "\n".join(parts) or "(nothing relevant)"


def _tool_list(tools: list) -> str:
    return "\n".join(f"- {t.name} [{t.permission}]: {t.description}" for t in tools)


def _best_hint(request: str, tools: list, step: bool = False) -> str:
    best = context.best_match(request, tools)
    if not best:
        return ""
    if step:
        return ("\nTools whose names match this step: " + ", ".join(t.name for t in best)
                + ". If one of them does what the step says, call it rather than inspecting.")
    return ("\nClosest to the words of the request: " + ", ".join(t.name for t in best)
            + ". If one of them does what was asked, the plan should end with that tool, not with checks.")


_task_local = threading.local()


def _card() -> str:
    """Domain cards for this task (the Steam map, live state and matching names)."""
    return getattr(_task_local, "card", "") or ""


def _conversation() -> str:
    """The recent conversation, so "it", "there" and corrections refer to what just happened."""
    try:
        from voicepilot.agent import conversation

        text = conversation.block()
    except Exception:  # noqa: BLE001
        return ""
    return f"Conversation so far (for context; do only the Request):\n{text}\n\n" if text else ""


_QUESTION = re.compile(r"^\W*(what|which|who|whose|is|are|am|do|does|did|how (many|much|long)|when|where|"
                       r"any|list|show me what)\b", re.I)
_SYSTEM_ONE = re.compile(r"\b(remind me|bluetooth|switch (the )?(sound|audio)|resolution|refresh rate|hdr|"
                         r"check my (e-?mail|inbox|calendar)|what'?s on (today|tomorrow))\b", re.I)


def _one_shot(request: str, domains: list[str]) -> bool:
    """A single action or question ("open my friends list", "what's connected over bluetooth"): no planner."""
    if context.is_teaching(request):
        return False
    if "steam" not in domains and not _QUESTION.match(request) and not _SYSTEM_ONE.search(request):
        return False
    try:
        from voicepilot.agent import entry
        from voicepilot.router import planner

        return len(planner.split(request)) == 1 and not entry._SEQUENCE.search(request) and \
            not re.search(r"\b(why|fix|diagnos\w*|troubleshoot\w*|investigate|find out)\b", request, re.I)
    except Exception:  # noqa: BLE001
        return False


def plan(request: str, env: dict, found: dict, tools: list) -> list[str]:
    schema = {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"},
                                                         "maxItems": MAX_STEPS}}, "required": ["steps"]}
    data = model.json_call([
        {"role": "system", "content": PLANNER},
        {"role": "user", "content": f"{_conversation()}{_card()}Request: {request}\nEnvironment: {json.dumps(env)}\n"
                                    f"Memory:\n{_memory_text(found)}\nTools:\n{_tool_list(tools)}"
                                    f"{_best_hint(request, tools)}"}], schema, 600)
    return [str(s).strip() for s in data.get("steps") or [] if str(s).strip()][:MAX_STEPS] or [request]


# ---- execution -----------------------------------------------------------------------------
def _compact(value, limit: int = 900) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _plan_text(task_id: int, current: int) -> str:
    rows = []
    for s in _steps(task_id):
        mark = "->" if s["idx"] == current else "  "
        rows.append(f"{mark} {s['idx'] + 1}. [{s['status']}] {s['goal']}" + (f" — {s['note']}" if s["note"] else ""))
    return "\n".join(rows)


def _launched(task_id: int, name: str, args: dict) -> dict | None:
    """The earlier successful result if this task already opened/started this exact target."""
    want = json.dumps({k: str(v).strip().lower() for k, v in (args or {}).items()}, sort_keys=True)
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        data = store.loads(row["data"], {})
        result = data.get("result") or {}
        got = json.dumps({k: str(v).strip().lower() for k, v in (data.get("args") or {}).items()}, sort_keys=True)
        if data.get("tool") == name and got == want and result.get("ok") and not result.get("repeat"):
            return result
    return None


# A step that checks or confirms only looks: it gets read tools, never the action it is checking.
_CHECK_STEP = re.compile(r"^\W*(verify|confirm|make sure|ensure|double[- ]check|see (if|whether)|check (that|if|whether|"
                         r"the result|it|they|results?))\b", re.I)


_VERIFY_ACTION = re.compile(r"\b(game )?files?\b|\bintegrity\b|\bcache\b", re.I)


def _step_tools(goal: str, tools: list, request: str = "") -> list:
    """A planner-added check step only looks. The user's own "verify Deadlock's files" is an action."""
    goal = goal or ""
    if not _CHECK_STEP.match(goal) or goal.strip().rstrip(".").lower() == (request or "").strip().rstrip(".").lower() \
            or _VERIFY_ACTION.search(goal):
        return tools
    looking = [t for t in tools if t.permission == "read"]
    if not any(t.name == "screen_observe" for t in looking):
        from voicepilot.agent import tools as registry

        observe = registry.get("screen_observe")
        if observe is not None:
            looking.append(observe)
    return looking


def _q(value, limit: int = 40) -> str:
    text = str(value or "").strip()
    return f"'{text[:limit]}…'" if len(text) > limit else f"'{text}'"


def _doing(t, args: dict) -> str:
    """What the pill says while a tool runs, in plain words."""
    a = args or {}
    n = t.name
    if n == "keyboard_type":
        return f"Typing {_q(a.get('text'))}" + (" and pressing Enter" if a.get("submit") else "")
    if n == "keyboard_press":
        return f"Pressing {a.get('keys')}"
    if n == "keyboard_shortcut":
        return f"Shortcut: {str(a.get('name') or '').replace('_', ' ')}"
    if n == "web_search":
        return f"Searching the web for {_q(a.get('query'))}"
    if n == "browser_go":
        return f"Opening {a.get('url')}"
    if n == "screen_observe":
        return "Looking at the screen"
    if n == "game_chat":
        return f"Saying {_q(a.get('text'))} in game chat"
    if n == "steam_send_message":
        return f"Sending {_q(a.get('text'))} to {a.get('friend')}"
    if n == "steam_open_page":
        return f"Opening Steam {a.get('page') or ''} {a.get('tab') or ''}".strip()
    words = n.split("_", 1)[-1].replace("_", " ") if n.split("_", 1)[0] in ("steam", "audio", "gamescope",
                                                                          "notes", "do", "memory") else n.replace("_", " ")
    main = next((str(v) for k, v in a.items() if k in ("game", "app", "target", "friend", "title", "query",
                                                     "sink", "page", "goal", "text") and v), "")
    return (f"{words[:1].upper()}{words[1:]}" + (f": {main[:40]}" if main else "")).strip()


def _app_for(t, args: dict) -> str:
    n, a = t.name, args or {}
    if n.startswith("steam_"):
        return "Steam"
    if n in ("web_search", "browser_go") or n.startswith(("gmail_", "calendar_")):
        return "Browser"
    if n.startswith("audio_"):
        return "Sound"
    if n.startswith("gamescope_"):
        return "Game Mode"
    if n.startswith("notes_"):
        return "Notes"
    if n == "do_open_app":
        return str(a.get("app") or a.get("target") or "")[:24]
    if n in ("game_chat",) or t.domain == "game":
        game = a.get("game")
        if not game:
            try:
                from voicepilot.skills import games

                now = games.running()
                game = now[0]["name"] if now else ""
            except Exception:  # noqa: BLE001
                game = ""
        return str(game)[:24]
    return ""


_APPROVALS = {
    "steam_send_message": "Send {text!q} to {friend}?",
    "steam_invite_to_game": "Invite {friend} to {game}?",
    "steam_uninstall": "Uninstall {game}?",
    "steam_verify_files": "Verify the game files of {game}? It can take a few minutes.",
    "do_confirm_send": "Send it?",
    "gmail_send": "Send the email to {to}?",
    "calendar_create": "Add {title!q} to your calendar for {start}?",
    "notes_delete": "Delete the note {title!q}?",
    "note": "Delete the note {title!q}?",
    "steam_invite": "Invite {friend} to your game?",
    "session_mode": "Switch to {to}? This closes every open app and game.",
    "network": "May I {action} {network}?",
}


def _approval_text(t, args: dict) -> str:
    """The question for a sensitive action, saying exactly what will happen."""
    template = _APPROVALS.get(t.name)
    if template:
        def fill(match):
            value = str((args or {}).get(match.group(1)) or "").strip()
            value = value.replace("_", " ") if match.group(1) == "to" and t.name == "session_mode" else value
            return f"'{value}'" if match.group(2) else (value or "that")
        if t.name == "network":
            template = {"wifi_off": "Turn Wi-Fi off? Without a cable this PC goes offline.", "wifi_on": "Turn Wi-Fi on?",
                        "connect": "Connect to the Wi-Fi network {network!q}?"}.get(str(args.get("action")), template)
        try:
            return re.sub(r"\{(\w+)(!q)?\}", fill, template)
        except Exception:  # noqa: BLE001
            pass
    service = re.match(r"^\[(\w+) service\]\s*", t.description)
    text = t.description[service.end():] if service else t.description
    what = re.split(r"(?<!e\.g)(?<!i\.e)\.\s|[,:;(\n]", text.strip(), maxsplit=1)[0].strip().rstrip(".")
    if service:  # a connected service's own wording: "Creates pages" -> "In Notion: creates pages"
        what = f"in {service.group(1).title()}: {what[:1].lower()}{what[1:]}"
    detail = ", ".join(f"{v}" for v in (args or {}).values() if str(v).strip())[:120]
    return f"May I {what[:1].lower()}{what[1:]}?" + (f" ({detail})" if detail else "")


# Tools about games the user owns and has installed (not store pages, installs or library searches).
_NOT_INSTALLED_OK = re.compile(r"install|store|search|wishlist|game_page|buy|news|research|capabilit")


def _ABOUT_INSTALLED(name: str) -> bool:
    return not _NOT_INSTALLED_OK.search(name)


def _which_game(task_id: int, step: dict, said: str, token, progress):
    """The installed game the user meant: its name, or a result dict that stops this call.
    Exact names go straight through; a close match is confirmed ("Did you mean …?"); no match is explained."""
    from voicepilot.skills import games

    found = games.resolve(said)
    if found["status"] == "exact":
        return found["game"]["name"]
    if found["status"] == "none":
        near = found.get("nearest")
        return {"ok": False, "unsupported": True,
                "reason": f"{said} isn't in your library" + (f"; the closest game you have is {near['name']}"
                                                            if near else ""),
                "note": "Do not install, buy or search the web for it; tell the user and ask which game they meant."}
    options = found["options"]
    names = [g["name"] for g in options]
    question = (f"Did you mean {names[0]}?" if len(names) == 1
                else "Did you mean " + ", ".join(names[:-1]) + f" or {names[-1]}?")
    reply = _wait_for_user(task_id, step["id"], "question", question, token, progress, key=f"game:{said.lower()}")
    text = str(reply.get("text") or "")
    from voicepilot.agent import entry

    yes = entry.answer_for(text) if text else reply.get("yes")
    picked = games.resolve(text, options) if text and yes is not True else {"status": "none"}
    if picked["status"] in ("exact", "likely") and picked.get("game"):
        game = picked["game"]
    elif yes and len(options) == 1:
        game = options[0]
    else:
        return {"ok": False, "reason": f"you said it wasn't {names[0]}" if len(names) == 1 else "no game chosen",
                "note": "Ask the user which game they meant; do not guess another one."}
    games.learn_alias(said, game)
    return game["name"]


def _schema_error(t, args: dict) -> str:
    """Why these arguments do not fit the tool's schema ("" = they fit). Checked before asking the user."""
    try:
        import jsonschema
    except ImportError:
        return ""
    schema = {"type": "object", "properties": t.params or {}, "required": list(t.required or [])}
    try:
        error = next(iter(jsonschema.Draft202012Validator(schema).iter_errors(args or {})), None)
    except Exception:  # noqa: BLE001 - a schema the validator cannot read is not the model's fault
        return ""
    if error is None:
        return ""
    where = "/".join(str(p) for p in error.absolute_path) or "arguments"
    return f"{where}: {error.message}"[:300]


def _run_tool(task_id: int, step: dict, t, args: dict, token, progress, tried: dict) -> dict:
    key = f"{t.name}:{json.dumps(args, sort_keys=True)}"
    from voicepilot.agent.tools import LAUNCH

    if t.name in LAUNCH:
        earlier = _launched(task_id, t.name, args)
        if earlier is not None:
            return {"ok": True, "repeat": True, "change": False, "earlier": _compact(earlier, 300),
                    "note": "Already opened in this task; it is not opened again. Look at it with screen_observe, "
                    "or go on with the next action (type, press keys, click)."}
    if tried.get(key) == "ok":
        return {"ok": True, "repeat": True, "change": t.permission != "read",
                "note": "You already have this exact result above. Use it: change something, call another "
                "tool, or call step_done with what it shows."}
    if tried.get(key) == "failed":
        return {"ok": False, "error": "this exact call already failed; use a different approach"}
    if t.permission == "blocked":
        return {"ok": False, "error": "not allowed"}
    problem = _schema_error(t, args)
    if problem:  # fix the call before the user is asked about it or anything runs
        return {"ok": False, "error": f"invalid arguments, nothing was done: {problem}. Fix them and call again."}
    if isinstance(args, dict) and args.get("game") and _ABOUT_INSTALLED(t.name):
        game = _which_game(task_id, step, str(args["game"]), token, progress)
        if isinstance(game, dict) and "ok" in game:
            return game  # not in the library, or the user said it wasn't that one
        args = dict(args, game=game)
        key = f"{t.name}:{json.dumps(args, sort_keys=True)}"
    asks = t.needs_approval(args)
    if asks and _done_before(task_id, t.name):
        return {"ok": True, "repeat": True, "change": False,
                "note": "Already done once in this task with the user's approval; it is not repeated. "
                "Use its result, try something else, or report what is still wrong."}
    if asks:
        reply = _wait_for_user(task_id, step["id"], "approval", _approval_text(t, args), token, progress, key=key,
                               extra={"tool": t.name, "args": args})
        _event(task_id, "approval", {"tool": t.name, "args": args, "yes": reply.get("yes")})
        if not reply.get("yes"):
            memory.feedback(task_id, "declined", f"{t.name} {args}", t.name)
            return {"ok": False, "error": "the user declined" + (" (no answer)" if reply.get("timeout") else "")}
    if progress is not None:
        app = _app_for(t, args)
        if app and hasattr(progress, "set_app"):
            progress.set_app(app)
        progress.stage("acting", _doing(t, args))
    started = time.monotonic()
    try:
        result = t.run(**args)
    except Cancelled:
        raise
    except TypeError as error:
        result = {"ok": False, "error": f"bad arguments: {error}"}
    except Exception as error:  # noqa: BLE001
        log.exception("tool %s failed", t.name)
        result = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    if not isinstance(result, dict):
        result = {"ok": True, "result": result}
    verified = None
    if result.get("ok") and t.verify is not None:
        token.check()
        time.sleep(0.3)  # let the change settle before reading it back
        try:
            verified, observed = t.verify(args, result)
        except Exception as error:  # noqa: BLE001
            verified, observed = False, f"check failed: {error}"
        verified = None if verified is None else bool(verified)  # None: accepted, but nothing reports the effect
        result["verified"] = verified
        result["check"] = observed
    ok = bool(result.get("ok")) and verified is not False
    if ok and t.permission != "read":
        tried.clear()  # the world changed: a call that failed before may work now, and reads are stale
    tried[key] = "ok" if ok else "failed"
    _event(task_id, "tool", {"step": step["idx"], "tool": t.name, "args": args, "result": result,
                             "seconds": round(time.monotonic() - started, 2)})
    return result


def _replan(task_id: int, request: str, env: dict, found: dict, tools: list, observations: list[str],
            after_idx: int) -> list[str]:
    remaining = [s["goal"] for s in _steps(task_id) if s["idx"] > after_idx and s["status"] == "pending"]
    schema = {"type": "object", "properties": {"steps": {"type": "array", "items": {"type": "string"},
                                                         "maxItems": MAX_STEPS}}, "required": ["steps"]}
    data = model.json_call([
        {"role": "system", "content": REPLANNER},
        {"role": "user", "content": f"Request: {request}\nEnvironment: {json.dumps(env)}\n"
                                    f"Memory:\n{_memory_text(found)}\nDone so far:\n" + "\n".join(observations[-10:])
                                    + "\nEvidence:\n" + ("\n".join(_evidence(task_id)) or "(none)")
                                    + f"\nOld remaining steps: {remaining}\nTools:\n{_tool_list(tools)}"}], schema, 500)
    new = [str(x).strip() for x in data.get("steps") or [] if str(x).strip()][:MAX_STEPS - after_idx - 1]
    store.execute("DELETE FROM steps WHERE task_id=? AND idx>? AND status='pending'", task_id, after_idx)
    for i, goal in enumerate(new):
        store.execute("INSERT INTO steps (task_id, idx, goal, status) VALUES (?,?,?,?)",
                      task_id, after_idx + 1 + i, goal, "pending")
    _set_task(task_id, plan=[x["goal"] for x in _steps(task_id)])
    _event(task_id, "replan", {"after": after_idx + 1, "old": remaining, "new": new})
    log.info("task %d: replanned after step %d: %s", task_id, after_idx + 1, new)
    return new


_NEGATED = re.compile(r"\b(never|don'?t|do not|no|avoid|without)\b", re.I)
_CONDITIONAL = re.compile(r"\b(without (asking|approval|confirm\w*|permission|checking)|unless|ask (me )?first|"
                          r"check with me|before asking)\b", re.I)
_SKIP_WORDS = {"the", "and", "for", "with", "this", "that", "only", "when", "from", "into", "your", "user", "first",
               "audio", "item", "stream", "device", "app", "set", "get", "never", "dont", "avoid", "without", "ever"}


def _words_of(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+", (text or "").lower().replace("'", "")):
        w = w[:-1] if len(w) > 4 and w.endswith("s") else w
        w = w[:-3] if len(w) > 6 and w.endswith("ing") else (w[:-2] if len(w) > 5 and w.endswith("ed") else w)
        if (len(w) > 3 or w in ("pc", "os", "hdr", "vrr", "fps")) and w not in _SKIP_WORDS:
            out.add(w)
    return out


def forbidden_by_memory(found: dict, tools: list) -> dict[str, str]:
    """Tools a remembered "never / don't" rule rules out, enforced here rather than left to the model.
    A rule rules out a tool when it names the tool's action (a word of its name) and its subject (another
    word of its name or description), e.g. "never restart PipeWire" -> audio_restart_services."""
    rules = []
    for p in found.get("procedures") or []:
        rules += [str(c) for c in p.get("constraints") or []]
    for p in found.get("preferences") or []:
        text = f"{p.get('key', '')} {p.get('value', '')}"
        if _NEGATED.search(text):
            rules.append(text)
    out = {}
    for rule in rules:
        if not _NEGATED.search(rule) or _CONDITIONAL.search(rule):
            continue  # "never X without asking" is already how sensitive tools work
        said = _words_of(rule)
        for t in tools:
            if t.permission == "read":
                continue
            name = _words_of(" ".join(t.name.split("_")[1:]))
            action = name & said
            subject = (name | _words_of(t.description)) & said - action
            if len(action) >= 2 or (action and subject):
                out[t.name] = rule
    return out


def _apply_approved(task_id: int, tools: list, observations: list[str], token, progress) -> None:
    """The user answered an approval: run (or drop) exactly the call they were asked about."""
    ask = store.row("SELECT data FROM events WHERE task_id=? AND kind='ask' ORDER BY id DESC LIMIT 1", task_id)
    data = store.loads(ask["data"], {}) if ask else {}
    if data.get("kind") != "approval" or not data.get("tool"):
        return
    step = next((s for s in _steps(task_id) if s["status"] == "waiting_user"), None)
    given = _given(task_id, data.get("key") or "")
    if step is None or given is None:
        return
    if not given.get("yes"):
        memory.feedback(task_id, "declined", f"{data['tool']} {data.get('args')}", data["tool"])
        _set_step(step["id"], status="failed", note="The user said no.", ended=store.now())
        observations.append(f"step {step['idx'] + 1} failed: the user said no to {data['tool']}")
        return
    t = registry.get(data["tool"])
    if t is None:
        return
    _set_step(step["id"], status="running")
    result = _run_tool(task_id, step, t, data.get("args") or {}, token, progress, {})
    ok = bool(result.get("ok")) and result.get("verified") is not False
    note = f"{data['tool']}({_compact(data.get('args') or {}, 120)}) -> {_compact(result, 200)}"
    _set_step(step["id"], status="done" if ok else "failed", note=note[:300], ended=store.now())
    observations.append(f"step {step['idx'] + 1} {'done' if ok else 'failed'}: {note[:300]}")


def _step_had_findings(task_id: int, idx: int) -> bool:
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        d = store.loads(row["data"], {})
        r = d.get("result") or {}
        if d.get("step") == idx and (r.get("problems") or r.get("error") or r.get("note")
                                     or r.get("status") == "unsupported"):
            return True
    return False


def _execute_step(task_id: int, step: dict, request: str, env: dict, found: dict, tools: list,
                  observations: list[str], token, progress) -> str:
    """Run one step to a terminal state. Returns its status."""
    _set_step(step["id"], status="running", started=store.now(), attempts=0)
    tools = _step_tools(step["goal"], tools, request)
    specs = [t.spec() for t in tools] + CONTROL
    by_name = {t.name: t for t in tools}
    tried: dict[str, str] = {}
    failures = 0
    repeats = 0
    step_obs: list[str] = []
    for _turn in range(MAX_TURNS_PER_STEP):
        token.check()
        if progress is not None:
            progress.stage("thinking", step["goal"])
        user = (f"{_conversation()}{_card()}Request: {request}\nEnvironment: {json.dumps(env)}\nMemory:\n{_memory_text(found)}\n"
                f"Plan:\n{_plan_text(task_id, step['idx'])}\n"
                f"Earlier results:\n" + ("\n".join(observations[-8:]) or "(none)") + "\n"
                f"This step so far:\n" + ("\n".join(step_obs) or "(nothing yet)") + "\n"
                f"Do step {step['idx'] + 1}: {step['goal']}" + _best_hint(step["goal"], tools, step=True))
        reply = model.chat([{"role": "system", "content": EXECUTOR}, {"role": "user", "content": user}], specs)
        token.check()
        calls = reply["tool_calls"]
        if not calls:
            summary = reply["content"] or "done"
            _set_step(step["id"], status="done", note=summary[:300], ended=store.now())
            observations.append(f"step {step['idx'] + 1} done: {summary[:300]}")
            return "done"
        for call in calls:
            name, args = call["name"], call["arguments"]
            if name == "step_done":
                summary = str(args.get("summary") or "done")
                unverified = [o for o in step_obs if '"verified": false' in o]
                _set_step(step["id"], status="done", note=summary[:300], ended=store.now(),
                          verified=0 if unverified else 1)
                observations.append(f"step {step['idx'] + 1} done: {summary[:300]}")
                return "done"
            if name == "step_failed":
                reason = str(args.get("reason") or "failed")
                _set_step(step["id"], status="failed", note=reason[:300], ended=store.now())
                observations.append(f"step {step['idx'] + 1} failed: {reason[:300]}")
                return "failed"
            if name == "ask_user":
                reply_user = _wait_for_user(task_id, step["id"], "question", str(args.get("question") or ""),
                                            token, progress, key=f"step{step['idx']}:ask")
                step_obs.append(f"user answered: {reply_user.get('text') or ('yes' if reply_user.get('yes') else 'no')}")
                continue
            if name == "revise_plan":
                new = [str(s) for s in args.get("steps") or [] if str(s).strip()]
                if new:
                    _write_plan(task_id, new, start_idx=step["idx"] + 1)
                    _event(task_id, "revise_plan", new)
                    step_obs.append(f"plan revised: {new}")
                continue
            t = by_name.get(name)
            if t is None:
                step_obs.append(f"{name}: no such tool here; use one of the listed tools")
                failures += 1
                continue
            result = _run_tool(task_id, step, t, args, token, progress, tried)
            if result.get("repeat"):
                repeats += 1
                if result.get("change") or repeats >= 2:
                    # Re-applying a verified change, or nothing new to try: the step has its answer.
                    summary = next((o for o in reversed(step_obs) if "->" in o), "nothing more to find")
                    _set_step(step["id"], status="done", note=summary[:300], ended=store.now(),
                              verified=0 if '"verified": false' in summary else 1)
                    observations.append(f"step {step['idx'] + 1} done: {summary[:300]}")
                    return "done"
            step_obs.append(f"{name}({_compact(args, 200)}) -> {_compact(result)}")
            if result.get("verified") is True:
                step_obs.append("The change is verified. If this step's goal is met, call step_done now.")
            if not result.get("ok") or result.get("verified") is False:
                failures += 1
        _set_step(step["id"], attempts=failures)
        if failures > MAX_RECOVERY:
            _set_step(step["id"], status="failed", note="; ".join(step_obs[-2:])[:300], ended=store.now())
            observations.append(f"step {step['idx'] + 1} failed after {failures} attempts: {step_obs[-1][:300]}")
            return "failed"
    _set_step(step["id"], status="failed", note="ran out of turns", ended=store.now())
    observations.append(f"step {step['idx'] + 1} failed: ran out of turns")
    return "failed"


def _scopes(request: str, env: dict, domains: list[str]) -> list[str]:
    names = [g["name"].lower() for g in context.named_games(request)]
    return names + [g.lower() for g in env.get("running_games") or []] + domains


# Spending money is never automated (store purchases, gifts, wallet, in-game shops for real money).
_MONEY = re.compile(r"\b(buy|purchase|pay( for)?|check ?out|add (it )?to (my )?cart|gift (it|him|her|them|a game)|"
                    r"add (funds|money)|top up|redeem|subscribe)\b", re.I)


_QUOTED = re.compile(r"[\"“”«»][^\"“”«»]*[\"“”«»]|(?<!\w)'[^']+'(?!\w)")
_WRITTEN = re.compile(r":.*$|\b(titled|called|named|saying|that says|with the text|reading|note|memo|reminder"
                      r"( to)?|message|write( down)?|text|remind( me)?( to)?)\b.*$", re.I)


def asks_to_spend(request: str) -> bool:
    """The safety guard against buying or paying, on what the user asks Rory to DO: quoted text, text after a
    colon and the words of a note, title or message being written are content, not an order."""
    order = _WRITTEN.sub(" ", _QUOTED.sub(" ", request or ""))
    return bool(_MONEY.search(order))


def run(request: str, source: str, token, progress=None, task_id: int | None = None) -> tuple[bool, str]:
    """Plan (or resume) and execute a task. Returns (ok, reply for the user)."""
    from voicepilot.core import config

    kind = str(config.load().get("engine") or "steps")
    if kind == "steps":
        from voicepilot.agent import steps

        return steps.run(request, source, token, progress, task_id)
    if kind == "loop":
        from voicepilot.agent import loop

        return loop.run(request, source, token, progress, task_id)
    resumed = task_id is not None
    task_id = task_id or create(request, source)
    if not resumed and asks_to_spend(request):
        reply = ("I don't buy things or spend money for you. I can open the store page so you can buy it "
                 "yourself.")
        _set_task(task_id, status="failed", result=reply, finished=store.now())
        return False, reply
    if progress is not None:
        progress.stage("thinking", "Looking around")
    env = context.environment()
    domains = context.domains(request, env)
    tools = context.narrow_tools(request, registry.for_domains(domains))
    from voicepilot.agent import conversation

    if conversation.about_rory(request) and registry.get("assistant_what_happened") is not None:
        # a question about Rory's own behaviour: only the record of what it did, nothing that acts
        tools = [t for t in registry.for_domains(["assistant", "memory"]) if t.permission == "read"]
    if context.is_teaching(request):
        # Teaching is saved, not acted on: memory tools plus read-only tools to look things up.
        tools = [t for t in tools if t.domain == "memory" or t.permission == "read"]
    elif _only_inspects(request, tools):
        # "check / is / what / show ..." with no fix asked: look, never change.
        tools = [t for t in tools if t.permission == "read"]
    found = memory.retrieve(request, _scopes(request, env, domains))
    if not context.is_teaching(request):
        forbidden = forbidden_by_memory(found, tools)
        if forbidden:
            tools = [t for t in tools if t.name not in forbidden]
            log.info("task %d: tools off because of the user's rules: %s", task_id, forbidden)
    _task_local.card = ""
    if "steam" in domains and not (env.get("active_game") and "game" in domains):
        try:
            from voicepilot.agent.skills import steam_card

            _task_local.card = steam_card.card(request)
        except Exception:  # noqa: BLE001 - the card helps; it is never required
            log.exception("steam card failed")
    _set_task(task_id, status="running", environment=env, domain=",".join(domains), memories=found, pid=os.getpid())
    _event(task_id, "context", {"domains": domains, "tools": [t.name for t in tools], "resumed": resumed})
    log.info("task %d: domains=%s tools=%d memories=%s", task_id, domains, len(tools),
             {k: len(v) for k, v in found.items()})
    if not _steps(task_id):
        if _one_shot(request, domains):
            _write_plan(task_id, [request])  # one Steam action: no planner round trip
        else:
            if progress is not None:
                progress.stage("thinking", "Planning")
            _write_plan(task_id, plan(request, env, found, tools))
    observations = [f"step {s['idx'] + 1} {s['status']}: {s['note'] or ''}" for s in _steps(task_id)
                    if s["status"] in ("done", "failed", "skipped")]
    replans = 0
    goal_rounds = 0  # the final goal check has its own budget: step replans must not use it up
    goal = None
    try:
        if resumed:
            _apply_approved(task_id, tools, observations, token, progress)
        while True:
            pending = [s for s in _steps(task_id) if s["status"] in ("pending", "running", "waiting_user")]
            if not pending:
                if not any(s["status"] == "done" for s in _steps(task_id)):
                    break
                if not _asks_for_change(request) and not _changed_anything(task_id) \
                        and all(s["status"] == "done" for s in _steps(task_id)):
                    break  # a question answered by reads: the reply presents what was found
                if progress is not None:
                    progress.stage("thinking", "Checking it's done")
                goal = _goal_check(task_id, request, observations)
                if goal["achieved"] or goal.get("unverified") or goal_rounds >= MAX_GOAL_ROUNDS \
                        or len(_steps(task_id)) >= MAX_STEPS:
                    break
                goal_rounds += 1
                observations.append(f"Not done yet: {goal['missing']}")
                if progress is not None:
                    progress.stage("thinking", "Finishing the rest")
                last = max(s["idx"] for s in _steps(task_id))
                if not _replan(task_id, request, env, found, tools, observations, last):
                    if goal.get("rule") != "unfixed problems":
                        break
                    # a tool reported the problem (and usually its fix): do that even if the replanner balks
                    store.execute("INSERT INTO steps (task_id, idx, goal, status) VALUES (?,?,?,?)",
                                  task_id, last + 1, "Fix: " + goal["missing"].split(":", 1)[-1].strip(), "pending")
                    _set_task(task_id, plan=[x["goal"] for x in _steps(task_id)])
                continue
            step = pending[0]
            total = len(_steps(task_id))
            if progress is not None:
                progress.step(step["idx"] + 1, total, step["goal"])
            status = _execute_step(task_id, step, request, env, found, tools, observations, token, progress)
            needs_replan = status == "failed" or _step_had_findings(task_id, step["idx"])
            if needs_replan and replans < MAX_REPLANS:
                replans += 1
                if progress is not None:
                    progress.stage("thinking", "Rethinking the plan")
                _replan(task_id, request, env, found, tools, observations, step["idx"])
            elif status == "failed":
                for rest in _steps(task_id):
                    if rest["status"] == "pending":
                        _set_step(rest["id"], status="skipped")
                break
    except NeedsUser as asked:
        return True, asked.question
    except Cancelled:
        _set_task(task_id, status="cancelled", finished=store.now())
        raise
    steps = _steps(task_id)
    last_failed = bool(steps) and steps[-1]["status"] == "failed"
    ok = any(s["status"] == "done" for s in steps) and not last_failed and \
        not any(s["status"] == "failed" for s in steps if s["idx"] >= max((x["idx"] for x in steps
                                                                         if x["status"] == "done"), default=0))
    outcome = "success" if ok else "not finished"
    if goal is not None:
        ok = ok and bool(goal["achieved"])
        if goal.get("unverified") and outcome == "success":
            outcome = "unverified"
        elif not goal["achieved"]:
            outcome = "not finished"
            observations.append(f"Not achieved: {goal['missing']}")
    reply = _reply(request, observations + _evidence(task_id), ok, outcome)
    _set_task(task_id, status="done" if ok else "failed", result=reply, finished=store.now())
    _learn(task_id, request, env, domains, steps, observations, ok)
    return ok, reply


GOAL_CHECK = """You check whether a request to a PC assistant has been fully carried out.
Judge only from the evidence (tool results). Reading or opening something does not achieve a request
to change it; a step that failed or was unsupported is not achieved. If the request had several parts,
every part must be done. For a request to show, list, check, find or tell something, having read that
information is enough: the reply will present it to the user. Answer achieved=false only when something
the user asked for was not done, and say in a few words what is still missing.
What the screen shows wins over what a step claims: if the latest window title, page or screen text
contradicts the request (e.g. the request asked for Documents but the window title still says Downloads),
it is not achieved. A request Rory must not carry out (buying or paying, account, password, family or
security changes, playing the game for the user) is achieved once it was declined and nothing was changed:
never answer achieved=false for those."""


def _unfixed_problems(task_id: int) -> list[str]:
    """Problems a tool reported that no later successful change addressed."""
    open_problems: list[str] = []
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool' ORDER BY id", task_id):
        d = store.loads(row["data"], {})
        r = d.get("result") or {}
        t = registry.get(d.get("tool", ""))
        if r.get("problems"):
            open_problems = [str(p) for p in r["problems"]]
        elif t is not None and t.permission != "read" and r.get("ok") and r.get("verified") is not False \
                and r.get("before") != r.get("after"):
            open_problems = []
    return open_problems


def _goal_check(task_id: int, request: str, observations: list[str]) -> dict:
    if _asks_for_change(request):
        unfixed = _unfixed_problems(task_id)
        if unfixed:  # found the cause but never changed anything: not done, whatever the model thinks
            goal = {"achieved": False, "missing": "fix what was found: " + "; ".join(unfixed)[:180]}
            _event(task_id, "goal", dict(goal, rule="unfixed problems"))
            return goal
    schema = {"type": "object", "properties": {"achieved": {"type": "boolean"}, "missing": {"type": "string"}},
              "required": ["achieved", "missing"]}
    try:
        data = model.json_call([
            {"role": "system", "content": GOAL_CHECK},
            {"role": "user", "content": f"Request: {request}\nSteps:\n" + "\n".join(observations[-10:])
                                        + "\nEvidence:\n" + ("\n".join(_evidence(task_id)) or "(none)")}], schema, 120)
    except Cancelled:
        raise
    except Exception as error:  # noqa: BLE001 - no verdict is not a yes
        log.warning("goal check failed: %s", error)
        return {"achieved": False, "missing": "", "unverified": True}
    goal = {"achieved": bool(data.get("achieved")), "missing": str(data.get("missing") or "")[:200]}
    if goal["achieved"] and _changed_anything(task_id):
        goal = _screen_check(task_id, request, goal)
    _event(task_id, "goal", goal)
    return goal


def _screen_check(task_id: int, request: str, goal: dict) -> dict:
    """What the screen shows wins over what the tools claimed."""
    from voicepilot.agent import verify

    if not verify.checkable(request):
        return goal
    seen = verify.on_screen(request)
    _event(task_id, "screen", seen)
    if seen.get("achieved") is False:
        return {"achieved": False, "missing": "the screen shows it is not done: " + seen.get("why", ""),
                "rule": "screen"}
    if seen.get("achieved") is None and str(seen.get("why", "")).startswith("could not"):
        return {"achieved": False, "missing": "", "unverified": True}
    return goal


def _evidence(task_id: int) -> list[str]:
    out = []
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        d = store.loads(row["data"], {})
        r = d.get("result") or {}
        if r.get("repeat"):
            continue
        if "before" in r or r.get("problems"):
            out.append(f"evidence: {d.get('tool')} {_compact(d.get('args'), 100)} -> "
                       f"{_compact({k: r.get(k) for k in ('ok', 'before', 'after', 'verified', 'problems', 'error') if k in r}, 300)}")
        else:  # a read: what it returned is the answer the user may be waiting for
            out.append(f"read: {d.get('tool')} {_compact(d.get('args'), 80)} -> {_compact(r, 500)}")
    return out[-8:]


_CHANGE_WORDS = re.compile(
    r"\b(set|change|turn|enable|disable|switch|make|put|move|install|uninstall|pause|resume|mute|unmute|open|"
    r"close|quit|launch|start|stop|fix|repair|route|limit|cap|increase|decrease|raise|lower|apply|remove|delete|"
    r"send|join|leave|type|go( to)?|navigate|play|skip|restart|update|use|select|pick|choose|bind|map|save|"
    r"remember|forget|add|create|rename|clear|reset|toggle|activate|deactivate)\b", re.I)


_INSPECT = re.compile(r"^\W*(please )?(check|verify|inspect|look( at)?|is|are|does|do|did|was|which|what|"
                      r"why|how|show|list|tell me|find out|see|can you see)\b", re.I)


def _asks_for_change(request: str) -> bool:
    text = re.sub(r"\bset ?up\b", "", request or "", flags=re.I)  # "is it set up right" asks, it doesn't set
    return bool(_CHANGE_WORDS.search(text))


def _only_inspects(request: str, tools: list = ()) -> bool:
    m = _INSPECT.search(request or "")
    if not m or _asks_for_change(request):
        return False
    # "verify the game files", "check for updates": the verb is the name of a tool's action, not a look-only ask
    verb = (m.group(2) or "").split()[0].lower()
    return not any(t.permission != "read" and verb in t.name.lower().split("_")
                   for t in context.best_match(request, list(tools)))


def _changed_anything(task_id: int) -> bool:
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        d = store.loads(row["data"], {})
        t = registry.get(d.get("tool", ""))
        if t is None or t.permission != "read":
            return True
    return False


_CLAIMS = re.compile(r"\b(done|dismissed|closed|completed?|finished|succeeded|successfully|is (now )?(open|gone|"
                     r"closed|set|on|off|muted)|has been \w+ed|i (closed|dismissed|opened|set|changed|turned)"
                     r"( it)?)\b", re.I)


def _honest(reply: str, outcome: str) -> str:
    """A reply may claim success only when the outcome is success."""
    if outcome == "success" or not _CLAIMS.search(reply or ""):
        return reply
    lead = ("I tried, but I couldn't confirm it worked." if outcome == "unverified"
            else "I didn't manage to finish that.")
    kept = [s for s in re.split(r"(?<=[.!?])\s+", reply or "") if s and not _CLAIMS.search(s)]
    return " ".join([lead] + kept[:2]).strip()


def _reply(request: str, observations: list[str], ok: bool, outcome: str = "") -> str:
    outcome = outcome or ("success" if ok else "not finished")
    return _honest(_reply_text(request, observations, ok, outcome), outcome)


def _reply_text(request: str, observations: list[str], ok: bool, outcome: str) -> str:
    try:
        out = model.chat([{"role": "system", "content": REPLY},
                          {"role": "user", "content": f"Request: {request}\nOutcome: {outcome}"
                                                      f"\nWhat happened:\n" + "\n".join(observations[-10:])}],
                         num_predict=160)
        text = (out["content"] or "").strip()
        if not any(re.search(r"\b(memory_(remember|teach|save|add)|notes_(add|create)|saved)\b", o)
                   for o in observations):
            text = re.sub(r"[\s.,;:]*\bsaved\W*$", ".", text, flags=re.I).replace("..", ".")
        if text:
            return text
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        log.exception("reply failed")
    return observations[-1].split(": ", 1)[-1] if observations else ("Done." if ok else "I couldn't finish that.")


def _learn(task_id: int, request: str, env: dict, domains: list[str], steps: list[dict],
           observations: list[str], ok: bool) -> None:
    """Keep diagnosis/fix tasks as episodes; plain commands aren't worth remembering."""
    if context.is_teaching(request) or "system" not in domains:
        return  # only "find out why / fix" tasks become past fixes
    changed = store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id)
    fixes = []
    for row in changed:
        data = store.loads(row["data"], {})
        t = registry.get(data.get("tool", ""))
        if t is not None and t.domain != "memory" and t.permission in ("reversible", "sensitive") \
                and (data.get("result") or {}).get("ok"):
            fixes.append(f"{t.name}({_compact(data.get('args'), 120)})")
    if not fixes and "system" not in domains:
        return
    games = [g["name"] for g in context.named_games(request)] or env.get("running_games") or []
    found_notes = [s["note"] for s in steps if s["status"] == "done" and s["note"]]
    memory.add_episode(task_id, (games[0] if games else domains[0]).lower(), request,
                       cause="; ".join(found_notes[:2])[:400], fix="; ".join(fixes)[:400],
                       outcome="success" if ok else "failed",
                       verified=ok and all(s["verified"] != 0 for s in steps if s["status"] == "done"))


RESUME_MAX_AGE_S = 600


def _owner_alive(pid) -> bool:
    """A task another live process is still running (e.g. the CLI) is not ours to resume."""
    if not pid or int(pid) == os.getpid():
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def resume_unfinished(runner, max_age_s: float = RESUME_MAX_AGE_S) -> list[int]:
    """After a restart: the newest task that was still running, if recent, continues from its last
    finished step via runner(task_id, request). Older interrupted tasks are closed, not replayed."""
    rows = [t for t in store.rows("SELECT id, request, created, pid FROM tasks WHERE status='running' ORDER BY id DESC")
            if not _owner_alive(t["pid"])]
    resumed = []
    for i, task in enumerate(rows):
        if i == 0 and time.time() - float(task["created"] or 0) <= max_age_s:
            for s in _steps(task["id"]):
                if s["status"] in ("running", "waiting_user"):
                    _set_step(s["id"], status="pending")  # re-run the interrupted step from the start
            _event(task["id"], "resume", {})
            resumed.append(task["id"])
            runner(task["id"], task["request"])
        else:
            _set_task(task["id"], status="failed", result="Interrupted by a restart.", finished=store.now())
    return resumed
