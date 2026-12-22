"""The user's notes: kept in rory.db, listed in the Decky panel, shown on screen by the HUD as a card.

A shown note stays on screen until it is hidden (by voice, the talk button, the panel or another note).
"""

from __future__ import annotations

import re

from voicepilot.agent import store

_FILLER = {"my", "the", "a", "an", "note", "notes", "show", "open", "display", "put", "up", "on", "screen",
           "please", "me", "for", "about", "of", "to", "in", "from", "that", "this", "with", "called", "named"}
_NEWEST = {"last", "latest", "newest", "recent", "just", "it", "one", "saved", "made", "took", "new"}
_shown: dict = {"id": None}


def _tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _FILLER or len(w) < 2:
            continue
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])
    return out


def _row(note: dict | None) -> dict | None:
    if note is None:
        return None
    return {k: note[k] for k in ("id", "title", "body", "scope", "created", "updated", "shown_at")}


def all_notes(query: str = "") -> list[dict]:
    rows = store.rows("SELECT * FROM notes ORDER BY updated DESC")
    if query:
        want = _tokens(query)
        rows = [r for r in rows if want & _tokens(f"{r['title']} {r['scope']} {r['body']}")] or []
    return [_row(r) for r in rows]


def get(note_id: int) -> dict | None:
    return _row(store.row("SELECT * FROM notes WHERE id=?", int(note_id)))


def find(title: str) -> dict | None:
    """The note whose title (or scope) best matches the words; the newest wins a tie. Empty = newest note."""
    rows = store.rows("SELECT * FROM notes ORDER BY updated DESC")
    if not rows:
        return None
    want = _tokens(title)
    if not want or want <= _NEWEST:
        return _row(rows[0])
    best, best_score = None, 0
    for r in rows:
        title_words, scope_words = _tokens(r["title"]), _tokens(r["scope"])
        score = 3 * len(want & title_words) + 2 * len(want & scope_words)
        score += len(want & _tokens(r["body"]))
        if score > best_score:
            best, best_score = r, score
    return _row(best)


def title_for(body: str, scope: str = "global") -> str:
    if scope and scope != "global":
        return f"{scope} note"
    words = re.findall(r"\S+", body or "")
    return (" ".join(words[:5]).rstrip(",.;:") + ("…" if len(words) > 5 else "")) or "Note"


def create(title: str, body: str, scope: str = "global") -> dict:
    now = store.now()
    scope = (scope or "global").strip() or "global"
    title = (title or "").strip() or title_for(body, scope)
    note_id = store.execute("INSERT INTO notes (title, body, scope, created, updated) VALUES (?, ?, ?, ?, ?)",
                            title, (body or "").strip(), scope, now, now)
    return get(note_id)


def update(note_id: int, title: str | None = None, body: str | None = None, scope: str | None = None) -> dict | None:
    note = get(note_id)
    if note is None:
        return None
    store.execute("UPDATE notes SET title=?, body=?, scope=?, updated=? WHERE id=?",
                  (title if title is not None else note["title"]).strip() or note["title"],
                  body if body is not None else note["body"],
                  (scope if scope is not None else note["scope"]) or "global", store.now(), int(note_id))
    fresh = get(note_id)
    if _shown["id"] == fresh["id"]:
        show(fresh["id"])  # keep the card on screen in step with the edit
    return fresh


def append(note_id: int, text: str) -> dict | None:
    note = get(note_id)
    if note is None:
        return None
    body = (note["body"].rstrip() + "\n" if note["body"].strip() else "") + text.strip()
    return update(note_id, body=body)


def delete(note_id: int) -> bool:
    if get(note_id) is None:
        return False
    if _shown["id"] == int(note_id):
        hide()
    store.execute("DELETE FROM notes WHERE id=?", int(note_id))
    return True


def show(note_id: int) -> dict | None:
    from voicepilot.hud import client

    note = get(note_id)
    if note is None:
        return None
    store.execute("UPDATE notes SET shown_at=? WHERE id=?", store.now(), int(note_id))
    _shown["id"] = note["id"]
    client.show_note(note["title"], note["body"])
    return note


def show_list(query: str = "") -> list[dict]:
    """A card with the titles of all notes, or of those about something."""
    from voicepilot.hud import client

    found = all_notes(query)
    if found:
        _shown["id"] = 0  # a card that is no single note
        client.show_note("Your notes", "\n".join(f"• {n['title']}" for n in found[:12]))
    return found


def hide() -> bool:
    from voicepilot.hud import client

    was = _shown["id"] is not None or client.note_visible()
    _shown["id"] = None
    client.hide_note()
    return was


def shown() -> int | None:
    from voicepilot.hud import client

    return _shown["id"] if client.note_visible() else None


def page(delta: int) -> bool:
    from voicepilot.hud import client

    if not client.note_visible():
        return False
    client.note_page(delta)
    return True
