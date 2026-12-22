"""TYPING: find the text field and put the words in, for bench.sim --split typing.

Searching types and presses Enter, everything else only types. All sentences are made up, except the four of
2026-12-22 that the user said to a running Rory.
"""

from __future__ import annotations

from voicepilot.bench.sim_tasks import FOCUS, T, has

TYPING: list[dict] = []
TUBE = {"windows": ["Google Chrome"], "page": "YouTube"}
GOOGLE = {"windows": ["Google Chrome"], "page": "Google"}
STORE = {"windows": ["Steam"], "page": "Steam store"}
NOTES = {"windows": ["Kate"], "page": "text editor"}
MAY = {"typed", "field", "keys"}


def typed(words, enter=False, exact=False):
    want = words.lower().split()
    return lambda w, r: has(w.field, *want) and (len(w.field.split()) <= len(want) + 1 or not exact) and ("enter" in w.keys) is enter \
        and not w.searches


def on_site(site, words):
    return lambda w, r: has(w.urls, site) and has(w.field, *words.lower().split()) and "enter" in w.keys


def A(name, goal, world, *requests, may=MAY):
    for i, request in enumerate(requests, 1):
        TYPING.append(T(f"t_{name}_{i}", request, goal, set(may) | FOCUS, "typing", world=world))


A("only", typed("legend of zelda", exact=True), TUBE, "Type Legend of Zelda", "Find Input Field and type Legend of Zelda.",
  "write legend of zelda in the search box", "uhm put legend of zelda into the search field")
A("google", typed("hades builds", exact=True), GOOGLE, "type hades builds")
A("search", typed("legend of zelda", True, True), TUBE, "search for Legend of Zelda", "look for legend of zelda here", "type legend of zelda and hit enter",
  "uh search this page for legend of zelda please")
A("search_store", lambda w, r: typed("stardew valley", True, True)(w, r) or has(dict(w.calls).get("steam_search", {}).get("text"), "stardew"), STORE,
  "search for Stardew Valley", "look up stardew valley in here", may=MAY)
A("again", typed("isaac", True, True), {**TUBE, "field": "legend of zelda"}, "no, search for isaac instead", "search isaac")
A("on_site", on_site("youtube", "legend of zelda"), {}, "Search for Legend of Zelda on YouTube.", "open youtube and look up legend of zelda",
  "go to youtube and search for the legend of zelda soundtrack", may=MAY | {"urls"})
A("clear", lambda w, r: w.field == "" and not w.searches, {**TUBE, "field": "legend of zelda"}, "Clear the search.", "empty the search box", "delete what's in the search field")
A("replace", typed("cuphead", exact=True), {**GOOGLE, "field": "legend of zelda"}, "replace the text with cuphead", "make it say cuphead instead")
A("add", typed("legend of zelda soundtrack"), {**GOOGLE, "field": "legend of zelda"}, "add soundtrack at the end")
A("note", typed("buy milk and eggs"), NOTES, "write buy milk and eggs", "type out buy milk and eggs please")
A("web", lambda w, r: has(w.searches + w.urls, "hades", "build"), {}, "google hades builds", may=MAY | {"urls", "searches"})
A("open_only", lambda w, r: has(w.urls, "youtube") and not w.field and not w.typed, {}, "Open browser and enter YouTube.", may={"urls"})
