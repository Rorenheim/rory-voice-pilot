"""Search Steam's library or store from Big Picture's search box.

The same field searches games and profiles. Results open on /search with All, Library,
Friends, Store and Tools tabs, so a library or store request can land on the matching tab.
"""

from __future__ import annotations

import re
import time

from voicepilot.router.registry import Context, skill

_WEB = re.compile(r"\b(google|search\s+(?:the\s+)?web|search\s+online|look\s+up\s+online|find\s+online|"
                  r"on\s+the\s+internet)\b", re.I)
_SEARCH = re.compile(r"\b(search|find|look\s+for|go\s+to\s+search|open\s+search)\b", re.I)
_STORE = re.compile(r"\b(store|shop)\b", re.I)
_LIBRARY = re.compile(r"\b(library|my games|installed(?:\s+games)?)\b", re.I)
_STEAM = re.compile(r"\b(steam|library|store|my games|installed)\b", re.I)
_FILLER = re.compile(
    r"^(?:please\s+)?(?:go\s+to\s+search(?:\s+and)?\s+)?(?:search|find|look\s+for)\s+"
    r"(?:the\s+)?(?:steam\s+)?(?:library|store|shop)?\s*(?:for\s+|about\s+)?",
    re.I,
)
_TRAIL = re.compile(
    r"\s+(?:in|on|from)\s+(?:my\s+|the\s+)?(?:steam\s+)?(?:library|store|shop|games).*$",
    re.I,
)
_EMPTY = {"", "for", "about", "something", "search", "a game", "the game"}


def looks_like_web(said: str) -> bool:
    return bool(_WEB.search(said or ""))


def looks_like(said: str) -> bool:
    """A Steam library, store, or Steam search request, not a web search."""
    text = said or ""
    if looks_like_web(text) or not _SEARCH.search(text):
        return False
    return bool(_STEAM.search(text) or re.search(r"\b(go to|open)\s+search\b", text, re.I))


def parse_request(said: str) -> dict | None:
    if not looks_like(said):
        return None
    where = "store" if _STORE.search(said) and not _LIBRARY.search(said) else (
        "library" if _LIBRARY.search(said) else "")
    query = _TRAIL.sub("", _FILLER.sub("", said.strip(" .!?"))).strip(" .!?")
    query = re.sub(r"^(?:for|about)\s+", "", query, flags=re.I).strip(" .!?")
    if query.lower() in _EMPTY or query.lower() == where or re.fullmatch(
            r"(?:go to |open )?search", query, re.I):
        query = ""
    return {"where": where, "query": query}


def _type_query(query: str) -> bool:
    from voicepilot.skills import steamdom

    snap = steamdom.snapshot()
    field = next((item for item in snap.get("items") or []
                  if item.get("role") in ("input", "searchbox")
                  or "search" in (item.get("label") or "").lower()), None)
    if field is None:
        return False
    return steamdom.act(field["id"], "type", query).startswith("ok")


def _open_tab(where: str) -> bool:
    from voicepilot.skills import steamdom

    if where not in ("library", "store"):
        return True
    want = where.upper()
    snap = steamdom.snapshot()
    tab = next((item for item in snap.get("items") or []
                if item.get("role") == "tab" and (item.get("label") or "").upper() == want), None)
    if tab is None:
        return False
    return steamdom.act(tab["id"]).startswith("ok")


def search(query: str, where: str = "") -> tuple[bool, str]:
    from voicepilot.skills import steamdom, steamui

    if not steamdom.available():
        return False, "Steam's interface isn't reachable. Is Steam open in Big Picture or Game Mode?"
    if where == "store":
        steamui.navigate("/steamweb")
        time.sleep(0.4)
    elif where == "library":
        steamui.navigate("/library")
        time.sleep(0.4)
    if not query:
        return True, "Opened Steam search."
    if not _type_query(query):
        return False, "I couldn't find Steam's search box."
    time.sleep(0.8)
    if where:
        _open_tab(where)
        time.sleep(0.35)
    route = steamui.current_route() or ""
    place = f"Steam {where}" if where else "Steam"
    if where and where not in route.lower() and "/search" in route:
        _open_tab(where)
        time.sleep(0.3)
        route = steamui.current_route() or route
    if "/search" in route:
        return True, f"Searched {place} for {query}."
    return False, f"Steam search did not open for {query}."


@skill("steam_search", 'search Steam, the library, or the store. "target" = library, store, or "" for Steam search. '
       '"text" = the game or words to find. Use this for "search my library" or "search the store", not the web.')
def steam_search_skill(ctx: Context):
    parsed = parse_request(ctx.text) or {}
    where = (ctx.field("target") or parsed.get("where") or "").lower()
    if where not in ("library", "store"):
        where = parsed.get("where") or ""
    query = ctx.field("text") or parsed.get("query") or ""
    if query.lower() in _EMPTY:
        query = parsed.get("query") or ""
    return search(query, where)
