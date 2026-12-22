"""Find a game in the Steam store by name. Steam's public store search: no account, no key, only the name is sent."""

from __future__ import annotations

import difflib
import json
import os
import re
import urllib.parse
import urllib.request

URL = "https://store.steampowered.com/api/storesearch/?"
_EXTRAS = re.compile(r"\b(soundtrack|ost|demo|dlc|artbook|season pass|playtest|dedicated server)\b", re.I)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _search(term: str) -> list[dict]:
    query = urllib.parse.urlencode({"term": term, "l": "english", "cc": _country()})
    with urllib.request.urlopen(URL + query, timeout=6) as res:
        return json.load(res).get("items") or []


def _country() -> str:
    """The store's country decides the currency. From the system's locale; the US store when it has none."""
    m = re.search(r"_([A-Z]{2})", os.environ.get("LC_ALL") or os.environ.get("LC_MONETARY") or os.environ.get("LANG") or "")
    return m.group(1) if m else "US"


def price(item: dict) -> str:
    p = item.get("price")
    if not p:
        return ""  # free, not out yet, or not sold on its own: the store page says which
    text = f"{p['final'] / 100:.2f} {p.get('currency', '')}".strip()
    if p.get("final", 0) < p.get("initial", 0):
        text += f" (instead of {p['initial'] / 100:.2f})"
    return text


def find(name: str) -> dict:
    try:
        items = [i for i in _search(name) if i.get("type") in ("app", None)]
    except (OSError, ValueError) as error:
        return {"ok": False, "retry": True, "error": f"the Steam store didn't answer ({type(error).__name__})"}
    if not _EXTRAS.search(name):
        items = [i for i in items if not _EXTRAS.search(i["name"])] or items
    want = _norm(name)
    ranked = sorted(items, key=lambda i: -(difflib.SequenceMatcher(None, want, _norm(i["name"])).ratio()
                                            + (0.5 if _norm(i["name"]).startswith(want) else 0)))
    if not ranked or difflib.SequenceMatcher(None, want, _norm(ranked[0]["name"])).ratio() < 0.5 \
            and want not in _norm(ranked[0]["name"]):
        return {"ok": False, "outcome": "declined", "reason": f"the Steam store has no game called {name}"}
    best = ranked[0]
    return {"ok": True, "game": best["name"], "appid": int(best["id"]), "price": price(best)}
