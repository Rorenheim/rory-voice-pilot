"""Scenes: a named list of steps, "movie night" = volume 30, HDR on, sound to the TV.

A scene holds tool calls, not clicks, and has no rights of its own: running one puts its steps into the normal
runner, so everything that asks still asks, every step is checked, and "undo that" takes the whole scene back.
What people type or send is never stored, because it could be a password or a private message.
"""

from __future__ import annotations

import re

from voicepilot.agent import store

MAX_STEPS = 10
FRESH_S = 2 * 3600
# typing and messages (private), what is on the screen right now (gone tomorrow), and things about Rory itself
NEVER = {"type_text", "ui_type", "web_type", "press_keys", "game_chat", "steam_message", "message_draft", "mail_draft",
         "mail_send", "calendar_create", "note", "reminder", "ui_click", "ui_key", "ui_scroll", "web_click", "screen_task",
         "scene", "undo", "game_profile", "memory_save_preference", "session_mode"}


def _norm(name: str) -> str:
    words = re.findall(r"\w+", str(name or "").lower())
    return " ".join(w for w in words if w not in ("scene", "the", "my", "a", "called", "named"))


def every() -> list[dict]:
    return [{"name": r["name"], "steps": store.loads(r["steps"], [])} for r in store.rows("SELECT * FROM scenes ORDER BY name")]


def find(name: str) -> dict | None:
    want = _norm(name)
    known = every()
    exact = next((s for s in known if want and _norm(s["name"]) == want), None)
    near = [s for s in known if want and set(want.split()) <= set(_norm(s["name"]).split())]
    return exact or (near[0] if len(near) == 1 else None)


def _keep(steps: list) -> tuple[list, list[str]]:
    """(steps a scene may hold, names of the tools that were left out)."""
    from voicepilot import capabilities

    kept, left = [], []
    for name, args in steps:
        t = capabilities.CAPS.get(name)
        if t is None or name in NEVER or t.domain == "mail":
            left.append(name)
        elif not t.only_reads(args) and [name, args] not in kept:
            kept.append([name, args])
    return kept[:MAX_STEPS], left


def _of_last_request() -> list:
    task = store.row("SELECT id, finished FROM tasks WHERE status='done' ORDER BY id DESC LIMIT 1")
    if not task or store.now() - (task["finished"] or 0) > FRESH_S:
        return []
    return [(s["tool"], store.loads(s["args"], {}) or {}) for s in
            store.rows("SELECT tool, args FROM steps WHERE task_id=? AND status='done' AND tool IS NOT NULL ORDER BY idx", task["id"])]


def _planned(words: str) -> list:
    """The steps these words mean, planned but not run."""
    from voicepilot.agent import engine, steps

    tools = [t for t in steps.allowed_tools(words, {}) if t.name not in NEVER]
    made = steps.plan(words, tools, "", [])
    by_name = {t.name: t for t in tools}
    odd = steps._not_asked_for(words, made["steps"], "do")
    return [(n, a) for n, a in made["steps"] if n in by_name and (n, a) not in odd and not engine._schema_error(by_name[n], a)]


def save(name: str, words: str = "") -> dict:
    title = re.sub(r"\s+", " ", str(name or "")).strip(" .,\"'")[:40]
    if not _norm(title):
        return {"ok": False, "error": "the scene needs a name"}
    kept, left = _keep(_planned(words) if words.strip() else _of_last_request())
    if not kept:
        return {"ok": False, "error": ("typing, clicks and messages can't be part of a scene" if left else
                                       "I couldn't make steps out of that" if words.strip() else
                                       "the last request changed nothing I could save")}
    old = find(title)
    if old and _norm(old["name"]) == _norm(title):
        store.execute("DELETE FROM scenes WHERE name=?", old["name"])
    store.execute("INSERT INTO scenes (name, steps, created) VALUES (?,?,?)", title, store.dumps(kept), store.now())
    note = " I left out typing, clicks or messages; a scene never stores those." if left else ""
    return {"ok": True, "name": title, "steps": [describe(*s) for s in kept],
            "message": f"Saved {title}: {', '.join(describe(*s) for s in kept)}.{note}"}


def describe(name: str, args: dict) -> str:
    said = ", ".join(("on" if v is True else "off" if v is False else str(v)) if k in ("action", "setting", "value", "app", "name",
                     "game", "device") else f"{k} {'on' if v is True else 'off' if v is False else v}"
                     for k, v in args.items() if v not in (None, ""))
    return f"{name.replace('_', ' ')} ({said})" if said else name.replace("_", " ")


def delete(name: str) -> dict:
    found = find(name)
    if not found:
        return _unknown(name)
    store.execute("DELETE FROM scenes WHERE name=?", found["name"])
    return {"ok": True, "message": f"The scene {found['name']} is deleted."}


def _unknown(name: str) -> dict:
    names = [s["name"] for s in every()]
    return {"ok": False, "error": f"there is no scene called {name or 'that'}" +
            (f"; there is {', '.join(names)}" if names else "; you have none yet")}


def expand(steps: list) -> tuple[list, list[str]]:
    """Every "run this scene" replaced by the scene's own steps, and the names of the tools those use.
    An unknown scene stays as it is: the tool then says that it doesn't exist."""
    out, tools = [], []
    for name, args in steps:
        found = find(args.get("name", "")) if name == "scene" and args.get("action") == "run" else None
        if not found:
            out.append((name, args))
            continue
        kept, _left = _keep(found["steps"])  # checked again: the file may be older than the rules
        out += [(n, a) for n, a in kept]
        tools += [n for n, _a in kept]
    return out, tools
