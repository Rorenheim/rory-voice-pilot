"""Notes tools for the agent. A shown note stays on screen until notes_hide (or the talk button)."""

from __future__ import annotations

from voicepilot import notes
from voicepilot.agent.tools import tool


def _running_game() -> str:
    try:
        from voicepilot.skills import games

        running = games.running()
        return running[0]["name"] if running else ""
    except Exception:  # noqa: BLE001
        return ""


def _brief(note: dict) -> dict:
    return {"id": note["id"], "title": note["title"], "scope": note["scope"], "body": note["body"][:400]}


@tool("notes_create", "notes", "Save a new note for the user, with their words kept as said. title = short name "
      "(empty = made from the text), body = the note text, scope = the game it is for (empty = the running game, "
      "or general).",
      {"title": {"type": "string"}, "body": {"type": "string"}, "scope": {"type": "string"}}, ["body"],
      permission="reversible",
      verify=lambda args, result: (bool(result.get("id") and notes.get(result["id"])), "note saved"))
def notes_create(body: str, title: str = "", scope: str = "") -> dict:
    scope = scope or _running_game() or "global"
    note = notes.create(title, body, scope)
    return {"ok": True, **_brief(note)}


@tool("notes_append", "notes", "Add text to the end of an existing note. title = which note (loose match), "
      "text = what to add.", {"title": {"type": "string"}, "text": {"type": "string"}}, ["title", "text"],
      permission="reversible")
def notes_append(title: str, text: str) -> dict:
    note = notes.find(title)
    if note is None:
        return {"ok": False, "error": f"no note matches {title!r}"}
    return {"ok": True, **_brief(notes.append(note["id"], text)), "verified": True}


@tool("notes_list", "notes", "List the user's notes (titles and the start of each), optionally only those about "
      "a query.", {"query": {"type": "string"}}, [])
def notes_list(query: str = "") -> dict:
    found = notes.all_notes(query)
    return {"ok": True, "count": len(found), "notes": [_brief(n) | {"body": n["body"][:120]} for n in found[:20]]}


@tool("notes_show", "notes", "Show a note on screen as a card over everything, game included; it stays until "
      "hidden. title = which note (loose match; empty = the newest, \"all\" = the list of all notes).", {"title": {"type": "string"}}, [])
def notes_show(title: str = "") -> dict:
    if title.strip().lower() in ("all", "all notes", "list", "notes"):
        found = notes.show_list()
        return {"ok": bool(found), "shown": "your notes", "titles": [n["title"] for n in found[:12]], "verified": bool(found),
                **({} if found else {"error": "no notes yet"})}
    note = notes.find(title)
    if note is None:
        there = [n["title"] for n in notes.all_notes()[:8]]
        return {"ok": False, "error": f"no note matches {title!r}; the notes are: {', '.join(there)}" if there else "no notes yet"}
    notes.show(note["id"])
    return {"ok": True, "shown": note["title"], "body": note["body"][:400], "verified": True}


@tool("notes_hide", "notes", "Take the note card off the screen.")
def notes_hide() -> dict:
    return {"ok": True, "hidden": notes.hide()}


@tool("notes_delete", "notes", "Delete a note for good. title = which note (loose match).",
      {"title": {"type": "string"}}, ["title"], permission="sensitive")
def notes_delete(title: str) -> dict:
    note = notes.find(title)
    if note is None:
        return {"ok": False, "error": f"no note matches {title!r}"}
    notes.delete(note["id"])
    return {"ok": True, "deleted": note["title"], "verified": True}
