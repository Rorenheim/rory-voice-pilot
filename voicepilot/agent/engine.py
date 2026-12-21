"""Tasks: every request is a row in SQLite with its steps, tool calls, questions and results.

steps.py plans a request and carries it out. This module holds what a task needs around that: saving its state so a
restart can resume it, asking the user and waiting for a yes, matching the game they meant, running one tool with
its approval and its check, and judging whether work on the screen is really finished.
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


HIDDEN = "(not kept: it was meant for a password field)"


def forget_words(task_id: int) -> None:
    """The user dictated into a password field: nothing of what they said stays in the database."""
    _set_task(task_id, request=HIDDEN, plan=None)
    store.execute("UPDATE steps SET goal=?, args=NULL, note=NULL, result=NULL WHERE task_id=?", HIDDEN, task_id)
    store.execute("DELETE FROM events WHERE task_id=?", task_id)


def _steps(task_id: int) -> list[dict]:
    return store.rows("SELECT * FROM steps WHERE task_id=? ORDER BY idx", task_id)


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


# ---- execution -----------------------------------------------------------------------------
def _compact(value, limit: int = 900) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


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
    "bluetooth": "Pair this PC with {device}?",
}


def _approval_text(t, args: dict) -> str:
    """The question for a sensitive action, saying exactly what will happen."""
    if t.name == "power":
        from voicepilot.core import watchers

        return watchers.question(str(args.get("action") or ""), str(args.get("when") or ""))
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
    from voicepilot.agent import undo

    back = undo.before(t, args)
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
    if ok:
        undo.keep(task_id, t, args, back, result)
    tried[key] = "ok" if ok else "failed"
    _event(task_id, "tool", {"step": step["idx"], "tool": t.name, "args": args, "result": result,
                             "seconds": round(time.monotonic() - started, 2)})
    return result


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
    """Plan (or resume) and carry out a task. Returns (ok, reply for the user)."""
    from voicepilot.agent import steps

    return steps.run(request, source, token, progress, task_id)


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
