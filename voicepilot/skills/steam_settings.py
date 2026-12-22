"""Open, read or change any Steam setting from a plain request.

1. lookup() scores every page, submenu and control of the crawled catalog against the words that were said.
2. The model picks among the best few and says what to do: on / off / flip a toggle, set a dropdown, choice, slider or
   text to a value, pick something "different", or press a button.
3. Rory opens the page, finds the control by its label, applies the change, reads the state back
   and reports "Startup Movie: Special Delivery -> Startup".
Only step 2 uses the model; everything that touches Steam is exact.
"""

from __future__ import annotations

import difflib
import logging
import math
import re
import time

from voicepilot.core import llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token
from voicepilot.skills import steamdom, steamui

log = logging.getLogger("voicepilot")

CHANGES = ["on", "off", "flip", "set", "different", "press"]
_FORBIDDEN = re.compile(r"\b(delete|remove|reset|factory|format|sign out|log out|uninstall|forget|power)\b", re.I)
KINDS = {"checkbox": "toggle", "switch": "toggle", "combobox": "dropdown", "slider": "slider", "input": "text"}

# ---- the catalog, by what people say --------------------------------------------------------

# Words people use for words Steam uses.
SAME = {"boot": "startup", "splash": "startup", "colour": "color", "vibration": "rumble", "vibrate": "rumble",
        "gamepad": "controller", "sound": "audio", "sounds": "audio", "sleeps": "sleep", "mic": "microphone",
        "popup": "toast", "popups": "toast", "pops": "toast", "video": "movie", "wakeup": "wake",
        "fps": "frame", "bitrate": "speed", "recordings": "recording", "record": "recording",
        "recorded": "recording", "dimming": "dim", "resolutions": "resolution"}
_EMPTY = set("a an the my your our this that these it its to of on off in at for and or with from by is are be do does "
             "i me we you can could would please want wanna need let lets make put set turn switch change use enable "
             "disable open show go take get uh uhm um like just now again too also what whats which how when long after "
             "setting settings option options page tab menu steam steams into up down not no dont more less value "
             "called here there thing something".split())


def _words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "").replace("screen saver", "screensaver")
                        .replace("wi-fi", "wifi")):
        w = SAME.get(w, w)
        out.append(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w)
    return out


def _content(text: str) -> list[str]:
    return [w for w in _words(text) if w not in _EMPTY]


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 4:
        return False
    if {a, b} == {"store", "storage"}:
        return False
    return a.startswith(b) or b.startswith(a) or difflib.SequenceMatcher(None, a, b).ratio() >= 0.84


def entries() -> list[dict]:
    """Everything in Steam's settings that can be named: tabs, submenus, controls, groups of choices."""
    out = []
    for tab in steamdom.load_catalog().get("tabs") or []:
        label = tab.get("label") or ""
        out.append({"kind": "tab", "tab": label, "nested": "", "name": label, "about": ""})
        groups: dict = {}
        seen: set = set()
        for c in tab.get("controls") or []:
            nested, role = c.get("nested") or "", c.get("role") or ""
            about = f"{c.get('section') or ''} {nested}"
            if role == "page":
                out.append({"kind": "submenu", "tab": label, "nested": nested, "name": nested, "about": ""})
            elif role == "radio":
                section = c.get("section") or "Choice"
                section = "Startup Movie" if section == "Not Downloaded" else section
                if (nested, section) not in groups:
                    groups[nested, section] = {"kind": "choice", "tab": label, "nested": nested, "name": section,
                                               "about": nested, "options": [], "section": section}
                    out.append(groups[nested, section])
                groups[nested, section]["options"].append(c["label"])
            else:
                name = steamdom.called(label, c)
                if name == "text":  # a field without a name can't be asked for
                    continue
                if (nested, name) in seen and role == "button":
                    continue
                seen.add((nested, name))
                out.append({"kind": KINDS.get(role, "button"), "tab": label, "nested": nested, "name": name,
                            "about": about, "label": c.get("label") or name, "section": c.get("section") or ""})
    return out


def lookup(text: str, limit: int = 8, kinds: tuple = ()) -> list[tuple[float, dict]]:
    """The settings the words may mean, best first, with a score from 0 to 1."""
    said = _content(text)
    if not said:
        return []
    rows = [e for e in entries() if not kinds or e["kind"] in kinds]
    names = [set(_content(e["name"])) or set(_words(e["name"])) for e in rows]
    count: dict[str, int] = {}
    for own in names:
        for w in own:
            count[w] = count.get(w, 0) + 1

    def weight(w: str) -> float:
        return math.log(1 + len(rows) / count.get(w, 1 if any(_same(w, o) for o in count) else len(rows)))
    scored = []
    for e, own in zip(rows, names):
        around = set(_words(f"{e['tab']} {e['about']} {' '.join(e.get('options') or [])}"))
        name_hit = sum(weight(w) for w in own if any(_same(w, s) for s in said))
        if not name_hit and not any(_same(s, a) for s in said for a in around):
            continue
        total = sum(weight(w) for w in own) or 1.0
        known = [s for s in dict.fromkeys(said) if any(_same(s, o) for o in own | around)]
        used = sum(weight(s) for s in known) / (sum(weight(s) for s in dict.fromkeys(said)) or 1.0)
        score = 0.6 * name_hit / total + 0.4 * used
        if any(len(option := set(_words(o))) > 1 and option <= set(_words(text)) for o in e.get("options") or []):
            score = max(score, 0.95)  # one of its choices was said in full: "the frog deck boot screen"
        scored.append((round(score, 3), e))
    scored.sort(key=lambda row: (-row[0], row[1]["kind"] not in ("tab", "submenu"), len(row[1]["name"])))
    return scored[:limit]


def page_named(text: str, tab: str = "") -> dict | None:
    """The settings tab or submenu the words name completely, or None."""
    said = _words(text)
    whole = []
    for e in entries():
        if e["kind"] not in ("tab", "submenu") or tab and e["tab"].lower() != tab.lower():
            continue
        own = [w for w in _words(e["name"]) if w not in ("on", "from", "my")]
        if own and all(any(_same(w, x) for x in said) for w in own):
            whole.append((len(own), e))
    if whole:
        return max(whole, key=lambda row: row[0])[1]
    heard = re.findall(r"[a-z]+", text.lower())  # "this play settings": one name, heard as two words
    split = [e for e in entries() if e["kind"] == "tab" and (not tab or e["tab"].lower() == tab.lower()) and " " not in e["name"] and len(e["name"]) > 5
             and any(difflib.SequenceMatcher(None, a + b, e["name"].lower()).ratio() >= 0.79 for a, b in zip(heard, heard[1:]) if len(a) > 2 and len(b) > 2)]
    if len(split) == 1:
        return split[0]
    near = [(s, e) for s, e in lookup(text, 3, ("tab", "submenu")) if not tab or e["tab"].lower() == tab.lower()]
    return near[0][1] if near and near[0][0] >= 0.62 else None


def where(entry: dict) -> str:
    return " > ".join(dict.fromkeys(p for p in (entry["tab"], entry.get("nested"), entry["name"]) if p))


def _soundex(text: str) -> str:
    letters = re.sub(r"[^a-z]", "", (text or "").lower())
    if not letters:
        return ""
    mapping = {**{c: "1" for c in "bfpv"}, **{c: "2" for c in "cgjkqsxz"}, **{c: "3" for c in "dt"},
               "l": "4", **{c: "5" for c in "mn"}, "r": "6"}
    first = letters[0].upper()
    digits = []
    prev = mapping.get(letters[0], "")
    for char in letters[1:]:
        if char in "hw":
            continue
        digit = mapping.get(char, "")
        if digit and digit != prev:
            digits.append(digit)
        prev = digit
    return (first + "".join(digits) + "000")[:4]


def _similar(a: str, b: str) -> float:
    a, b = a.lower().strip(), b.lower().strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.9
    score = difflib.SequenceMatcher(None, a, b).ratio()
    compact_a, compact_b = a.replace(" ", ""), b.replace(" ", "")
    if compact_a and compact_b:
        score = max(score, difflib.SequenceMatcher(None, compact_a, compact_b).ratio())
    if len(compact_a) >= 4 and len(compact_b) >= 4 and _soundex(a) == _soundex(b) and compact_a[:1] == compact_b[:1]:
        score = max(score, 0.86)
    return score


def _best(items: list[dict], label: str) -> dict | None:
    scored = sorted(((_similar(i.get("label") or i.get("value") or "", label), i) for i in items),
                    key=lambda p: p[0], reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 0.6 else None


def _ensure_here(tab: str, nested: str = "") -> dict:
    """Stay on the intended settings tab or nested page, then return a fresh snapshot."""
    steamdom.dismiss_dialog()
    if tab and not steamdom.on_settings_tab(tab):
        steamdom.restore_settings(tab, nested)
    elif nested:
        snap = steamdom.snapshot()
        parent = any((i.get("label") or "").strip().lower() == nested.strip().lower()
                     and i.get("role") in ("button", "link") for i in snap.get("items") or [])
        if parent:
            steamdom.open_nested(nested)
    return steamdom.snapshot()


def _radio_on(snap: dict, label: str) -> dict | None:
    for item in snap.get("items") or []:
        if item.get("role") == "radio" and item.get("on") and _similar(item.get("label") or "", label) >= 0.9:
            return item
    return None


def _pick_radio(goal: str, radios: list[dict], value: str) -> dict | None:
    target = _best(radios, value)
    if target is not None:
        return target
    names = [r.get("label") or "" for r in radios if r.get("label")]
    if not names or not value:
        return None
    try:
        data = llm.json_call([
            {"role": "system", "content":
             "Pick the Steam settings choice the user meant. Speech recognition may have misheard the name. "
             "JSON only."},
            {"role": "user", "content": f"Request: {goal}\nWanted: {value}\nOptions: {names}"},
        ], {"type": "object", "properties": {"option": {"type": "string", "enum": names}}, "required": ["option"]}, timeout=30, num_predict=30, role="quick")
    except Exception:  # noqa: BLE001
        log.exception("steam setting: choice pick failed")
        return None
    return next((r for r in radios if r.get("label") == data.get("option")), None)


def _state(item: dict) -> str:
    if "on" in item:
        return "on" if item["on"] else "off"
    return item.get("value") or ""


def _apply_choice(snap: dict, section: str, change: str, value: str, goal: str = "",
                  tab: str = "", nested: str = "", options: list | None = None) -> tuple[bool, str]:
    token = current_token()

    def choices(seen: dict) -> list[dict]:
        found = [i for i in seen.get("items") or [] if i.get("role") == "radio"]
        return [i for i in found if not options or i.get("label") in options or i.get("section") == section] or found
    radios = choices(snap)
    current = next((i for i in radios if i.get("on")), None)
    if change == "different":
        same = [i for i in radios if not i.get("on") and i.get("section") == (current or {}).get("section")]
        target = (same or [i for i in radios if not i.get("on")] or [None])[0]
    else:
        target = _pick_radio(goal or value, radios, value)
    if target is None:
        return False, f"I couldn't find “{value}” there."
    if target is current and change not in ("different",) and not set(_words(str(current["label"]))) & set(_words(f"{value} {goal}")):
        return False, f"I couldn't find “{value or goal}” there."  # what is set already is not what was asked for
    label = target.get("label") or value
    pending_download = (target.get("section") or "").lower().startswith("not downloaded")
    deadline = time.monotonic() + (10.0 if pending_download else 4.0)
    clicks = 0
    while time.monotonic() < deadline and clicks < 4:
        token.check()
        snap = _ensure_here(tab, nested) if tab else steamdom.snapshot()
        if snap.get("mode") == "menu":
            steamdom.back()
            time.sleep(0.3)
            continue
        now = _radio_on(snap, label)
        if now:
            before = f"{current['label']} → " if current else ""
            if tab:
                steamdom.refresh_tab(tab)
            return True, f"{section or now.get('section') or 'Choice'}: {before}{label}."
        target = _best(choices(snap), label)
        if target is None:
            time.sleep(0.35)
            continue
        steamdom.act(target["id"])
        clicks += 1
        time.sleep(0.55)
        snap = steamdom.snapshot()
        if tab and not steamdom.on_settings_tab(tab):
            steamdom.restore_settings(tab, nested)
    snap = _ensure_here(tab, nested) if tab else steamdom.snapshot()
    if _radio_on(snap, label):
        before = f"{current['label']} → " if current else ""
        if tab:
            steamdom.refresh_tab(tab)
        return True, f"{section or 'Choice'}: {before}{label}."
    return False, f"Steam didn't accept “{label}”."


def _apply_dropdown(item: dict, change: str, value: str, goal: str) -> tuple[bool, str]:
    before = item.get("value") or ""
    steamdom.act(item["id"])
    time.sleep(0.5)
    menu = steamdom.snapshot()
    if menu.get("mode") != "menu":
        return False, f"The “{item['label']}” list didn't open."
    options = menu["items"]
    if change == "different":
        target = next((o for o in options if not o.get("on") and o["label"].lower() != "cancel"), None)
    else:
        target = _best(options, value)
        if target is None:
            names = [o["label"] for o in options if o["label"].lower() != "cancel"]
            data = llm.json_call([
                {"role": "system", "content": "Pick the option that matches the request. JSON only."},
                {"role": "user", "content": f"Request: {goal}\nOptions: {names}"},
            ], {"type": "object", "properties": {"option": {"type": "string", "enum": names}}, "required": ["option"]}, timeout=30, num_predict=30, role="quick")
            target = next((o for o in options if o["label"] == data.get("option")), None)
    if target is None:
        steamdom.choose("Cancel")
        return False, f"“{value}” isn't an option for {item['label']}."
    steamdom.act(target["id"])
    time.sleep(0.4)
    return True, f"{item['label']}: {before} → {target['label']}."


def _apply_slider(item: dict, value: str, name: str = "") -> tuple[bool, str]:
    low, high = float(item.get("min") or 0), float(item.get("max") or 100)
    now = float(item.get("value") or low)
    text = value.lower()
    number = re.search(r"-?\d+(\.\d+)?", text)
    if "max" in text or "full" in text or "highest" in text:
        target = high
    elif "min" in text or "lowest" in text:
        target = low
    elif number and re.search(r"\b(up|more|increase|raise|\+)", text):
        target = now + float(number.group())
    elif number and re.search(r"\b(down|less|decrease|lower|-)", text):
        target = now - abs(float(number.group()))
    elif number:
        target = float(number.group())
    else:
        return False, f"What value should {name or item['label']} be?"
    target = max(low, min(high, target))
    steamdom.act(item["id"], "slider", str(target))
    time.sleep(0.4)
    after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == item["label"]), {}).get("value")
    try:
        near = abs(float(after) - target) <= max(1.0, (high - low) * 0.06)  # sliders with steps snap to the nearest one
    except (TypeError, ValueError):
        near = False
    return near, f"{name or item['label']}: {item.get('value')} → {after}." if near else \
        f"Steam didn't change {name or item['label']}."


PICK = """Someone tells their TV what to change in Steam's settings. Pick the line that is meant, and what to do with it.
Lines are 'number: place > setting (kind)'. The words come from speech recognition and may be misheard; think about meaning.
change: on, off or flip for a toggle; set for a choice, dropdown, slider or text, with value = the option, number or text
wanted; different = any other option than now; press for a button. line = -1 when none of the lines is meant. JSON only."""
WHICH = """Someone asks about one of Steam's settings. Pick the line the question is about. The words come from speech
recognition and may be misheard. line = -1 when none of the lines is meant. JSON only."""


def _listed(hits: list[dict]) -> str:
    lines = []
    for i, e in enumerate(hits):
        kind = "choice of: " + ", ".join(e["options"][:12]) if e["kind"] == "choice" else e["kind"]
        lines.append(f"{i}: {where(e)} ({kind})")
    return "\n".join(lines)


def _choose(system: str, goal: str, hits: list[dict], extra: dict) -> dict:
    schema = {"type": "object", "properties": {"line": {"type": "integer", "minimum": -1, "maximum": len(hits) - 1}, **extra},
              "required": ["line", *extra]}
    try:
        return llm.json_call([{"role": "system", "content": system},
                              {"role": "user", "content": f"They said: {goal}\n\n{_listed(hits)}"}],
                             schema, timeout=40, num_predict=60, role="quick") or {}
    except ValueError:
        return {}


def _picked(data: dict, hits: list[dict]) -> dict | None:
    line = data.get("line")
    return hits[line] if isinstance(line, int) and 0 <= line < len(hits) else None


def open_page(tab: str, submenu: str = "") -> tuple[bool, str]:
    """Open a settings tab, or a submenu on it, and look whether Steam really shows it."""
    if not steamdom.open_settings_tab(tab):
        return False, f"Steam didn't open the {tab} settings."
    if not submenu:
        return True, f"The {tab} settings are open."
    if not steamdom.open_nested(submenu):
        return False, f"I couldn't find {submenu} on the {tab} page."
    return True, f"{submenu} is open."


def _find(entry: dict) -> dict | None:
    """The control on the page that is open now."""
    items = steamdom.snapshot().get("items") or []
    label, section = entry.get("label") or entry["name"], entry.get("section") or ""
    exact = [i for i in items if (i.get("label") or "") == label and i.get("role") != "tab"]
    return next((i for i in exact if (i.get("section") or "") == section), None) or (exact[0] if exact else None) \
        or _best([i for i in items if (i.get("section") or "") == section] or items, label)


def read(name: str) -> dict:
    """What a setting is set to. Opens its page to look and goes back to where Steam was."""
    if not steamdom.available():
        return {"ok": False, "outcome": "unavailable", "reason": "Steam's interface isn't reachable"}
    found = [(s, e) for s, e in lookup(name, 10) if e["kind"] not in ("tab", "submenu", "button")]
    if len(found) > 1 and found[0][0] >= 0.9 and found[0][0] - found[1][0] >= 0.3:
        found = found[:1]  # asked for by its name
    hits = [e for _s, e in found]
    if not hits:
        return {"ok": False, "reason": f"Steam has no setting called {name}"}
    entry = hits[0] if len(hits) == 1 else _picked(_choose(WHICH, name, hits, {}), hits)
    if entry is None:
        return {"ok": False, "reason": f"Steam has no setting called {name}"}
    before = steamui.current_route()
    ok, message = open_page(entry["tab"], entry["nested"])
    if not ok:
        return {"ok": False, "reason": message}
    try:
        if entry["kind"] == "choice":
            on = next((i for i in steamdom.snapshot().get("items") or [] if i.get("role") == "radio" and i.get("on")
                       and i.get("label") in entry["options"]), None)
            value = on["label"] if on else ""
        else:
            item = _find(entry)
            if item is None:
                entry, item = _moved(entry, name) or (entry, None)
            value = _state(item) if item else ""
    finally:
        if before and before != steamui.current_route():
            steamui.navigate(before)
    if value in ("", None):
        return {"ok": False, "reason": f"I couldn't read {entry['name']} on the {entry['tab']} page"}
    return {"ok": True, "setting": entry["name"], "where": where(entry), "value": value,
            "message": f"{entry['name']} is {'' if value in ('on', 'off') else 'set to '}{value}."}


_NEGATED = re.compile(r"\b(stop|don'?t|do not|no more|disable|off|without|never|get rid of)\b", re.I)
_OPENS = re.compile(r"\W*(?:(?:please|can you|could you|just|uh+m?)\W+)*(?:open|show|go (?:back )?to|take me to|bring up|pull up)\b", re.I)


def _each(goal: str) -> list[str]:
    """"Pick the Hades startup movie and use it as the wake movie": one goal per setting, if every piece names its own."""
    pieces = [p for p in re.split(r"\s*,?\s+and\s+(?:then\s+)?|\s*,\s+then\s+", goal) if p.strip()]
    best = [next((e for s, e in lookup(p, 1) if s >= 0.75 and e["kind"] not in ("tab", "submenu")), None) for p in pieces]
    if len(pieces) < 2 or None in best or len({(e["tab"], e["nested"], e["name"]) for e in best}) < len(pieces):
        return [goal]
    return pieces


def change(goal: str) -> tuple[bool, str]:
    done = [_change(g) for g in _each(goal)]
    return all(ok for ok, _m in done), " ".join(m if m.endswith((".", "!", "?")) or len(done) == 1 else f"{m}." for _ok, m in done)


def _change(goal: str) -> tuple[bool, str]:
    token = current_token()
    progress = current_progress()
    if not steamdom.available():
        return False, "Steam's interface isn't reachable. Is Steam open in Big Picture or Game Mode?"
    if not steamdom.load_catalog().get("tabs"):
        if progress is not None:
            progress.stage("thinking", "Learning Steam's settings (one time)…")
        steamdom.crawl_settings()

    def show(i: int, text: str) -> None:
        if progress is not None:
            progress.stage("acting", text)
            progress.step(i, 4, text)

    best = lookup(goal, 1)
    entry = best[0][1] if best and best[0][1]["kind"] == "submenu" and best[0][0] >= 0.9 else None
    inside = [e for s, e in lookup(goal, 6) if entry and s >= 0.9 and e["kind"] == "toggle" and e["nested"] == entry["name"]]
    if inside and not _OPENS.match(goal):
        entry = None  # "enable the HTTP proxy": the switch on that page, not only the page
    if entry is None and _OPENS.match(goal) and not any(
            s >= 0.75 and e["kind"] not in ("tab", "submenu") for s, e in lookup(goal, 4)):
        entry = page_named(goal)
    if entry is not None:  # a page of settings was named, not one of them: open it and change nothing
        ok, message = open_page(entry["tab"], entry["nested"] or (entry["name"] if entry["kind"] == "submenu" else ""))
        return ok, f"{entry['name']} is open." if ok else message
    show(1, "Finding the setting…")
    found = [(1.0, inside[0])] if len(inside) == 1 and not _OPENS.match(goal) else \
        [(s, e) for s, e in lookup(goal, 14) if e["kind"] not in ("tab", "submenu")]
    if len(found) > 1 and found[0][0] >= 0.9 and (found[0][0] - found[1][0] >= 0.3 or found[0][0] >= 0.995 > found[1][0]):
        found = found[:1]  # said by its name: nothing else to choose from
    if found and found[0][0] >= 0.8:  # what shares one word with a name said nearly in full only distracts
        found = [(s, e) for s, e in found if s >= found[0][0] - 0.3]
    hits = [e for _s, e in found]
    extra = {"change": {"type": "string", "enum": CHANGES}, "value": {"type": "string"}}
    data = _choose(PICK, goal, hits, extra) if hits else {}
    entry = _picked(data, hits)
    token.check()
    if entry is None:  # said in words that no setting uses: let the model find the tab first
        tab = _pick_tab(goal)
        hits = [e for e in entries() if e["tab"] == tab and e["kind"] not in ("tab", "submenu")]
        data = _choose(PICK, goal, hits, extra) if hits else {}
        entry = _picked(data, hits)
        token.check()
    if entry is None:
        return False, "I couldn't find that in Steam's settings."
    how, value = str(data.get("change") or ""), str(data.get("value") or "").strip()
    offers = [e for e in hits if value and value.lower() in {str(o).lower() for o in e.get("options") or []}]
    if len(offers) == 1 and offers[0] is not entry and entry["kind"] != "choice":  # "Frog Deck" for a switch: the list that has it is meant
        entry, how = offers[0], "set"
    if entry["kind"] == "toggle" and how == "on" and _NEGATED.search(goal) and not _NEGATED.search(entry["name"]):
        how = "off"  # "stop limiting my downloads", "don't include the Steam UI"
    log.info("steam setting: %r -> %s change=%s value=%r", goal, where(entry), how, value)
    show(2, f"Opening {entry['tab']}")
    ok, message = open_page(entry["tab"], entry["nested"])
    if not ok:
        return False, message
    show(3, f"Changing {entry['name'][:40]}")
    for again in (False, True):
        if again:
            open_page(entry["tab"], entry["nested"])
        if entry["kind"] == "choice":
            ok, message = _apply_choice(steamdom.snapshot(), entry["section"], how, value, goal, entry["tab"], entry["nested"],
                                        entry["options"])
        else:
            item = _find(entry)
            if item is None:
                if again:
                    moved = _moved(entry, goal)
                    if moved is not None:
                        entry, item = moved
            if item is None:
                ok, message = False, f"I couldn't find {entry['name']} on the {entry['tab']} page."
                continue
            ok, message = _apply_item(item, entry["kind"], how, value, goal, entry["name"])
        if ok:
            break
    return ok, message


def _moved(entry: dict, goal: str) -> tuple[dict, dict] | None:
    """Steam changed since Rory looked at it: scan this page again, then the others until the setting turns up.
    Returns the setting and its control on the page that is open now."""
    log.info("steam setting: %s is not where it was, scanning Steam's settings again", where(entry))
    tabs = [t["label"] for t in steamdom.load_catalog().get("tabs") or []]
    for tab in [entry["tab"], *[t for t in tabs if t != entry["tab"]]]:
        current_token().check()
        if not steamdom.open_settings_tab(tab):
            continue
        steamdom.refresh_tab(tab)
        here = [e for e in entries() if e["tab"] == tab and not e["nested"] and e["kind"] == entry["kind"]]
        same = next((e for e in here if e["name"] == entry["name"]), None)
        if same is None and tab == entry["tab"]:  # renamed, still on its page: what on this page is meant now?
            same = _picked(_choose(WHICH, f"{goal} (it used to be called {entry['name']})", here, {}), here) if here else None
        item = _find(same) if same is not None else None
        if item is not None:
            return same, item
    return None


def _pick_tab(goal: str) -> str:
    names = [t["label"] for t in steamdom.load_catalog().get("tabs") or []]
    if not names:
        return ""
    data = llm.json_call([
        {"role": "system", "content":
         "Pick the Steam settings tab where the user's request is done. Each line is "
         "'Tab: sections | controls'. Think about meaning, not exact words. JSON only."},
        {"role": "user", "content": f"Request: {goal}\n\nTabs:\n{steamdom.catalog_summary()}"},
    ], {"type": "object", "properties": {"tab": {"type": "string", "enum": names}}, "required": ["tab"]}, timeout=40, num_predict=30, role="quick")
    return str(data.get("tab") or "")


def _apply_item(item: dict, kind: str, how: str, value: str, goal: str, name: str = "") -> tuple[bool, str]:
    label = name or item.get("label") or ""
    if kind == "button" and (_FORBIDDEN.search(label) or _FORBIDDEN.search(item.get("label") or "")):
        return False, f"I won't press “{label}” by voice; please do that one yourself."
    if kind == "toggle":
        if how == "set" and value.strip().lower() in ("on", "off", "yes", "no", "true", "false", "enabled", "disabled"):
            how = "on" if value.strip().lower() in ("on", "yes", "true", "enabled") else "off"  # not a flip: it may be on already
        want = {"on": True, "off": False}.get(how, not item.get("on"))
        if bool(item.get("on")) == want:
            return True, f"{label} is already {'on' if want else 'off'}."
        steamdom.act(item["id"])
        time.sleep(0.4)
        snap = steamdom.snapshot()
        after = next((i for i in snap["items"] if i.get("label") == item["label"]), {})
        if not after:
            steamdom.dismiss_dialog()
            snap = steamdom.snapshot()
            after = next((i for i in snap["items"] if i.get("label") == item["label"]), {})
        ok = bool(after.get("on")) == want
        if not ok:
            live = next((i for i in snap["items"] if i.get("label") == item["label"]), None)
            if live is not None:
                steamdom.act(live["id"])
                time.sleep(0.4)
                after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == item["label"]), {})
                ok = bool(after.get("on")) == want
        return ok, (f"{label}: {'on' if want else 'off'}." if ok else f"Steam didn't change {label}.")
    if kind == "dropdown":
        return _apply_dropdown(item, how, value, goal)
    if kind == "slider":
        return _apply_slider(item, value or ("max" if how == "on" else ""), label)
    if kind == "text":
        steamdom.act(item["id"], "set", value)
        time.sleep(0.3)
        after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == item["label"]), {})
        return (after.get("value") or "") == value, f"{label}: {value}."
    steamdom.act(item["id"])
    time.sleep(0.45)
    return True, f"Pressed {label}."
