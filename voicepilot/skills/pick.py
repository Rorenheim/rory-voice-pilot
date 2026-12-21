"""What should I play? Up to three installed games with a reason, picked by code from Steam's own numbers.

How long a game takes comes from a web search result whose title names exactly this game. It is looked up for a few
candidates only, kept for good, and never guessed: an unknown length is said to be unknown.
"""

from __future__ import annotations

import random
import re
import time
from concurrent.futures import ThreadPoolExecutor

from voicepilot.agent import store

LOOK_UP = 6
_HOURS = re.compile(r"(?:main story\W+|main objectives,? .{0,80}?about )(\d+)(½|\.5)?\s*hours?", re.I)


def _plain(name: str) -> str:
    return " ".join(re.findall(r"\w+", name.lower().replace("™", "").replace("®", "")))


def _from_hits(name: str, hits: list[dict]) -> float | None:
    for hit in hits:
        title = re.match(r"\s*How long is (.+?)\?", hit.get("title") or "", re.I)
        if title and _plain(title.group(1)) == _plain(name):
            found = _HOURS.search(hit.get("snippet") or "")
            if found:
                return int(found.group(1)) + (0.5 if found.group(2) else 0)
    return None


def hours(name: str) -> float | None:
    """Main story length in hours, None when no page says it."""
    key = f"game_hours:{_plain(name)}"
    row = store.row("SELECT value, updated FROM environment_facts WHERE key=?", key)
    if row and (store.loads(row["value"]) is not None or time.time() - (row["updated"] or 0) < 7 * 86400):
        return store.loads(row["value"])
    from voicepilot.skills import websearch

    hits = websearch.search(f"{name} HowLongToBeat main story hours", limit=6)
    found = _from_hits(name, hits)
    if hits:  # no answer from any search engine is not the same as "nobody knows"
        store.execute("INSERT OR REPLACE INTO environment_facts (key, value, source, updated) VALUES (?,?,?,?)", key,
                      store.dumps(found), "howlongtobeat", time.time())
    return found


def _reason(game: dict) -> str:
    if not game.get("hours"):
        return "you haven't played it yet"
    if game["hours"] < 2:
        return "you only tried it briefly"
    last = game.get("last") or 0
    return f"you last played it in {time.strftime('%B %Y', time.localtime(last))}" if last else "it has been a while"


def suggest(games: list[dict], max_hours: float | None = None, length=hours) -> dict:
    """games: [{"name", "hours" played, "last" played}], installed ones."""
    if not games:
        return {"ok": False, "error": "no installed game fits"}
    groups = [[g for g in games if not g.get("hours")], [g for g in games if 0 < (g.get("hours") or 0) < 2],
              sorted((g for g in games if (g.get("hours") or 0) >= 2 and time.time() - (g.get("last") or 0) > 30 * 86400),
                     key=lambda g: g.get("last") or 0)]
    for group in groups[:2]:
        random.shuffle(group)
    pool = [g for group in groups for g in group] or list(games)
    pool = pool[:LOOK_UP if max_hours else 3]
    with ThreadPoolExecutor(3) as many:
        lengths = list(many.map(lambda g: length(g["name"]), pool))
    rows = [{"name": g["name"], "why": _reason(g), "hours_to_finish": h} for g, h in zip(pool, lengths)]
    if max_hours:
        rows = [r for r in rows if r["hours_to_finish"] and r["hours_to_finish"] <= max_hours] \
            or [r for r in rows if r["hours_to_finish"] is None]
        if not rows:
            return {"ok": True, "games": [], "message": f"I checked {len(pool)} of your installed games; all take longer than "
                    f"{max_hours:g} hours."}
    rows = rows[:3]
    said = [f"{r['name']}: {r['why']}, " + (f"about {r['hours_to_finish']:g} hours" if r["hours_to_finish"] else
                                            "I don't know how long it takes") for r in rows]
    return {"ok": True, "games": rows, "message": ". ".join(said) + "."}
