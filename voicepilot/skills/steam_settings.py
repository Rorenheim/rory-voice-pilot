"""Change any Steam setting from a plain request, deterministically.

1. The model picks the settings tab from the catalog summary (23 short lines).
2. The model picks the control from that tab's lines and what to do with it:
   on / off / flip a toggle, set a dropdown / choice / slider to a value, pick something
   "different", or press a button.
3. Rory opens the tab, finds the control by its label, applies the change, reads the state back
   and reports "Startup Movie: Special Delivery -> Startup".
Only step 1-2 use the model; everything that touches Steam is exact.
"""

from __future__ import annotations

import difflib
import logging
import re
import time

from voicepilot.core import llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token
from voicepilot.skills import steamdom

log = logging.getLogger("voicepilot")

CHANGES = ["on", "off", "flip", "set", "different", "press", "open"]
_FORBIDDEN = re.compile(r"\b(delete|remove|reset|factory|format|sign out|log out|uninstall|forget|power)\b", re.I)
_ALIASES = {
    "boot screen": "startup movie",
    "splash screen": "startup movie",
    "boot movie": "startup movie",
    "boot video": "startup movie",
    "startup screen": "startup movie",
    "start up screen": "startup movie",
    "start up movie": "startup movie",
    "wake up movie": "wake movie",
    "wakeup movie": "wake movie",
    "screen saver": "screensaver",
}
_GENERIC = {"open", "edit", "manage", "preview", "details", "configure", "always", "never",
            "default", "small", "large", "items", "delete", "start", "home", "library", "store"}


def _norm(text: str) -> str:
    low = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    for src, dst in _ALIASES.items():
        low = low.replace(src, dst)
    return low


_PAGE_NAV = re.compile(
    r"\b(open|show|go to)\b.+\b(home|library|store|downloads|friends)\b|"
    r"\b(home|library|store|downloads|friends)\s+tab\b",
    re.I,
)
_PAGE_TAB_NAMES = {"home", "library", "store", "downloads", "friends", "friends chat", "friends & chat"}


def _page_navigation(blob: str) -> bool:
    return "setting" not in blob and bool(_PAGE_NAV.search(blob or ""))


def looks_like_setting(goal: str) -> bool:
    """True when the request names a catalog tab, control, or known Steam setting."""
    blob = _norm(goal)
    if not blob:
        return False
    if _page_navigation(blob):
        return False
    matched = match_request(goal)
    if matched:
        tab = (matched.get("tab") or "").lower()
        page_tab = tab in ("home", "library", "store", "downloads", "friends", "friends & chat")
        if not (matched.get("kind") == "open" and page_tab and "setting" not in blob):
            return True
    if re.search(r"\b(customization|startup movie|wake movie|screensaver|bluetooth|steam cloud|"
                 r"game recording|remote play|notification)\b", blob):
        return True
    catalog = steamdom.load_catalog().get("tabs") or []
    for tab in catalog:
        label = _norm(tab.get("label") or "")
        if label and len(label) >= 4 and re.search(rf"\b{re.escape(label)}\b", blob):
            if label in ("home", "library", "store", "downloads", "friends") and "setting" not in blob:
                continue
            return True
        for control in tab.get("controls") or []:
            name = _norm(control.get("label") or "")
            if not name or name in _GENERIC:
                continue
            if name in _PAGE_TAB_NAMES and "setting" not in blob:
                continue
            if control.get("role") != "radio" and len(name) < 8:
                continue
            if len(name) < 4:
                continue
            if re.search(rf"\b{re.escape(name)}\b", blob):
                return True
    return False


def match_request(goal: str) -> dict | None:
    """Pick tab/control/value from catalog labels. None if the match is not unique."""
    blob = _norm(goal)
    catalog = steamdom.load_catalog().get("tabs") or []
    if not catalog or not blob:
        return None
    if _page_navigation(blob):
        return None
    tab_hits = []
    for tab in catalog:
        label = _norm(tab.get("label") or "")
        if label and re.search(rf"\b{re.escape(label)}\b", blob):
            if label in _PAGE_TAB_NAMES and "setting" not in blob:
                continue
            tab_hits.append(tab["label"])
    control_hits: list[tuple[str, dict]] = []
    choice_hits: list[tuple[str, dict]] = []
    for tab in catalog:
        for control in tab.get("controls") or []:
            name = _norm(control.get("label") or "")
            if not name or name in _GENERIC:
                continue
            if name in _PAGE_TAB_NAMES and "setting" not in blob:
                continue
            if len(name) < 5 and control.get("role") != "radio":
                continue
            if re.search(rf"\b{re.escape(name)}\b", blob):
                if name == "startup" and "startup movie" in blob and not re.search(r"\bstartup\b(?! movie)", blob):
                    continue
                tab_name = _norm(tab.get("label") or "")
                if name in (tab_name, f"{tab_name} settings", "settings") or name.endswith(" settings"):
                    continue
                if control.get("role") == "radio":
                    choice_hits.append((tab["label"], control))
                else:
                    control_hits.append((tab["label"], control))
    if not choice_hits:
        dest = _destination(blob)
        tab_guess = ""
        if len(tab_hits) == 1:
            tab_guess = tab_hits[0]
        elif "startup movie" in blob or "wake movie" in blob or "screensaver" in blob:
            tab_guess = "Customization"
        fuzzy = _fuzzy_choice(dest, tab_guess) if dest else None
        if fuzzy:
            choice_hits.append(fuzzy)
    tabs = list(dict.fromkeys(tab_hits + [t for t, _ in control_hits] + [t for t, _ in choice_hits]))
    if len(tabs) > 1:
        # Prefer a tab the user named, otherwise the tab that owns the named control.
        named = [t for t in tab_hits if t in tabs]
        tabs = named or list(dict.fromkeys(t for t, _ in control_hits + choice_hits))
    if len(tabs) != 1:
        if "startup movie" in blob or "wake movie" in blob or "screensaver" in blob:
            tabs = ["Customization"]
        elif "bluetooth" in blob:
            tabs = ["Internet"]
        else:
            return None
    tab = tabs[0]
    change, value = _wanted(goal)
    control_hits = [(t, c) for t, c in control_hits if t == tab]
    choice_hits = [(t, c) for t, c in choice_hits if t == tab]
    if (change == "open" or not _CHANGE_VERB.search(goal)) and not choice_hits and not control_hits:
        return {"tab": tab, "kind": "open", "label": "", "section": "", "change": "open", "value": "",
                "wake": False}
    if choice_hits:
        owned = [c for t, c in choice_hits if t == tab] or [c for _, c in choice_hits]
        labels = list(dict.fromkeys(c["label"] for c in owned))
        if len(labels) > 1:
            dests = list(re.finditer(r"\b(?:to|as)\s+", blob))
            tail = blob[dests[-1].end():] if dests else blob
            picked = [lab for lab in labels if re.search(rf"\b{re.escape(_norm(lab))}\b", tail)]
            if len(picked) == 1:
                labels = picked
                owned = [c for c in owned if c["label"] == labels[0]]
        if change == "different":
            return {"tab": tab, "kind": "choice", "label": labels[0] if labels else "",
                    "section": (owned[0].get("section") if owned else "") or "",
                    "change": "different", "value": "", "wake": "wake movie" in blob}
        if len(labels) == 1:
            return {"tab": tab, "kind": "choice", "label": labels[0], "section": owned[0].get("section") or "",
                    "change": "set", "value": labels[0], "nested": owned[0].get("nested") or "",
                    "wake": "wake movie" in blob}
        dest = _destination(blob)
        fuzzy = _fuzzy_choice(dest, tab) if dest else None
        if fuzzy:
            control = fuzzy[1]
            return {"tab": tab, "kind": "choice", "label": control["label"], "section": control.get("section") or "",
                    "change": "set", "value": control["label"], "nested": control.get("nested") or "",
                    "wake": "wake movie" in blob}
    if control_hits:
        owned = [c for t, c in control_hits if t == tab] or [c for _, c in control_hits]
        labels = list(dict.fromkeys(c["label"] for c in owned))
        if len(labels) == 1:
            control = owned[0]
            role = control.get("role") or ""
            kind = {"checkbox": "toggle", "switch": "toggle", "combobox": "dropdown",
                    "slider": "slider"}.get(role, "button")
            return {"tab": tab, "kind": kind, "label": control["label"], "section": control.get("section") or "",
                    "change": change, "value": value, "nested": control.get("nested") or "",
                    "wake": False}
    if change == "different" and ("startup movie" in blob or "screensaver" in blob or tab == "Customization"):
        return {"tab": tab, "kind": "choice", "label": "", "section": "Startup Movie",
                "change": "different", "value": "", "wake": False}
    dest = _destination(blob)
    dest_is_tab = dest in {_norm(t.get("label") or "") for t in catalog} or dest.endswith(" menu") \
        or dest.endswith(" settings") or dest.endswith(" tab")
    if dest and not dest_is_tab and (_CHANGE_VERB.search(goal) or re.search(r"\b(to|as)\b", blob)):
        fuzzy = _fuzzy_choice(dest, tab)
        if fuzzy:
            control = fuzzy[1]
            return {"tab": tab, "kind": "choice", "label": control["label"], "section": control.get("section") or "",
                    "change": "set", "value": control["label"], "nested": control.get("nested") or "",
                    "wake": "wake movie" in blob}
        if _CHANGE_VERB.search(goal):
            return {"tab": tab, "kind": "choice", "label": "", "section": "",
                    "change": "set", "value": dest, "wake": "wake movie" in blob}
    if change == "open" or not _CHANGE_VERB.search(goal):
        return {"tab": tab, "kind": "open", "label": "", "section": "", "change": "open", "value": "",
                "wake": False}
    return None


def _destination(blob: str) -> str:
    dests = list(re.finditer(r"\b(?:to|as)\s+", blob))
    tail = blob[dests[-1].end():] if dests else ""
    tail = re.sub(r"\b(not to|instead of|rather than)\b.*$", "", tail).strip()
    tail = re.sub(r"\b(please|now|instead)\b", " ", tail)
    return re.sub(r"\s+", " ", tail).strip()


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


def _fuzzy_choice(dest: str, tab: str) -> tuple[str, dict] | None:
    """Match a spoken or misheard choice name to one catalog radio."""
    want = _norm(dest)
    if not want or len(want) < 3:
        return None
    catalog = steamdom.load_catalog().get("tabs") or []
    scored: list[tuple[float, str, dict]] = []
    for entry in catalog:
        if tab and entry.get("label") != tab:
            continue
        for control in entry.get("controls") or []:
            if control.get("role") != "radio":
                continue
            name = _norm(control.get("label") or "")
            if not name or name in _GENERIC:
                continue
            score = _similar(want, name)
            if _soundex(want) and _soundex(want) == _soundex(name) and want[:1] == name[:1]:
                score = max(score, 0.86)
            if score >= 0.72:
                scored.append((score, entry["label"], control))
    if not scored:
        return None
    scored.sort(key=lambda row: row[0], reverse=True)
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.06 and scored[0][2]["label"] != scored[1][2]["label"]:
        return None
    return scored[0][1], scored[0][2]


_CHANGE_VERB = re.compile(r"\b(change|set|turn|enable|disable|switch|pick|choose|toggle|make|select|use|"
                          r"increase|decrease|raise|lower|different|another)\b", re.I)


def _wanted(goal: str) -> tuple[str, str]:
    low = goal.lower()
    if re.search(r"\b(different|another|something else)\b", low):
        return "different", ""
    if re.search(r"\b(turn off|disable|switch off)\b", low) or re.search(r"\boff\b", low):
        return "off", ""
    if re.search(r"\b(turn on|enable|switch on)\b", low) or re.search(r"\bon\b", low):
        return "on", ""
    if re.search(r"\b(open|show|go to)\b", low) and not _CHANGE_VERB.search(goal):
        return "open", ""
    quoted = re.search(r"\b(?:to|as)\s+(.+)$", goal, re.I)
    value = quoted.group(1).strip(" .!?") if quoted else ""
    value = re.sub(r"\b(my|the|a|an)\b", " ", value, flags=re.I)
    value = re.sub(r"\s+", " ", value).strip()
    return ("set" if value else "flip"), value


def _pick_tab(goal: str, use_gpu: bool) -> str:
    catalog = steamdom.load_catalog().get("tabs") or []
    names = [t["label"] for t in catalog]
    data = llm.chat(llm.action_model(), [
        {"role": "system", "content":
         "Pick the Steam settings tab where the user's request is done. Each line is "
         "'Tab: sections | controls'. Think about meaning, not exact words (e.g. boot screen = startup "
         "movie, screen saver, sleep). JSON only."},
        {"role": "user", "content": f"Request: {goal}\n\nTabs:\n{steamdom.catalog_summary()}"},
    ], {"type": "object", "properties": {"tab": {"type": "string", "enum": names}}, "required": ["tab"]},
        use_gpu, timeout=40, num_predict=30)
    return str(data.get("tab") or "")


def _pick_control(goal: str, tab: str, use_gpu: bool) -> tuple[str, str, str]:
    lines = [line for line in steamdom.catalog_lines() if line.split(" | ", 1)[0] == tab]
    numbered = "\n".join(f"{i}: {line.split(' | ', 1)[1]}" for i, line in enumerate(lines))
    data = llm.chat(llm.action_model(), [
        {"role": "system", "content":
         "Pick the control for the user's request on this Steam settings tab and how to change it. "
         "Lines are 'section | kind label' or 'section | choice of: options'. "
         "change: on/off/flip for toggles; set (value = the option, number or text wanted) for choices, "
         "dropdowns and sliders; different = any option other than the current one; press for buttons; "
         "open = only show the page. JSON only."},
        {"role": "user", "content": f"Request: {goal}\nTab: {tab}\n{numbered}"},
    ], {"type": "object", "properties": {
        "line": {"type": "integer"}, "change": {"type": "string", "enum": CHANGES}, "value": {"type": "string"}},
        "required": ["line", "change", "value"]}, use_gpu, timeout=40, num_predict=60)
    try:
        index = int(data.get("line", -1))
    except (TypeError, ValueError):
        index = -1
    line = lines[index] if 0 <= index < len(lines) else ""
    return line, str(data.get("change") or ""), str(data.get("value") or "").strip()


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


def _pick_radio(goal: str, radios: list[dict], value: str, use_gpu: bool) -> dict | None:
    target = _best(radios, value)
    if target is not None:
        return target
    names = [r.get("label") or "" for r in radios if r.get("label")]
    if not names or not value:
        return None
    try:
        data = llm.chat(llm.action_model(), [
            {"role": "system", "content":
             "Pick the Steam settings choice the user meant. Speech recognition may have misheard the name. "
             "JSON only."},
            {"role": "user", "content": f"Request: {goal}\nWanted: {value}\nOptions: {names}"},
        ], {"type": "object", "properties": {"option": {"type": "string", "enum": names}}, "required": ["option"]},
            use_gpu, timeout=30, num_predict=30)
    except Exception:  # noqa: BLE001
        log.exception("steam setting: choice pick failed")
        return None
    return next((r for r in radios if r.get("label") == data.get("option")), None)


def _state(item: dict) -> str:
    if "on" in item:
        return "on" if item["on"] else "off"
    return item.get("value") or ""


def _apply_choice(snap: dict, section: str, change: str, value: str, goal: str = "",
                  tab: str = "", nested: str = "", use_gpu: bool = False) -> tuple[bool, str]:
    token = current_token()
    radios = [i for i in snap["items"] if i["role"] == "radio"]
    current = next((i for i in radios if i.get("on")), None)
    if change == "different":
        same = [i for i in radios if not i.get("on") and i.get("section") == (current or {}).get("section")]
        target = (same or [i for i in radios if not i.get("on")] or [None])[0]
    else:
        target = _pick_radio(goal or value, radios, value, use_gpu)
    if target is None:
        return False, f"I couldn't find “{value}” there."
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
        radios = [i for i in snap.get("items") or [] if i.get("role") == "radio"]
        target = _best(radios, label)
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


def _apply_dropdown(item: dict, change: str, value: str, goal: str, use_gpu: bool) -> tuple[bool, str]:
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
            data = llm.chat(llm.action_model(), [
                {"role": "system", "content": "Pick the option that matches the request. JSON only."},
                {"role": "user", "content": f"Request: {goal}\nOptions: {names}"},
            ], {"type": "object", "properties": {"option": {"type": "string", "enum": names}}, "required": ["option"]},
                use_gpu, timeout=30, num_predict=30)
            target = next((o for o in options if o["label"] == data.get("option")), None)
    if target is None:
        steamdom.choose("Cancel")
        return False, f"“{value}” isn't an option for {item['label']}."
    steamdom.act(target["id"])
    time.sleep(0.4)
    return True, f"{item['label']}: {before} → {target['label']}."


def _apply_slider(item: dict, value: str) -> tuple[bool, str]:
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
        return False, f"What value should {item['label']} be?"
    target = max(low, min(high, target))
    steamdom.act(item["id"], "slider", str(target))
    time.sleep(0.4)
    after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == item["label"]), item)
    return True, f"{item['label']}: {item.get('value')} → {after.get('value') or target:g}." if isinstance(target, float) else "Done."


def apply_resolved(goal: str, matched: dict, use_gpu: bool) -> tuple[bool, str]:
    """Apply a catalog match that was already resolved (cache replay or string match)."""
    return change(goal, use_gpu, matched=matched)


def change(goal: str, use_gpu: bool, matched: dict | None = None) -> tuple[bool, str]:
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

    show(1, "Finding the setting…")
    matched = matched or match_request(goal)
    if matched:
        tab, how, value = matched["tab"], matched["change"], matched["value"]
        line = ""
        log.info("steam setting match: %r -> %s", goal, matched)
    else:
        tab = _pick_tab(goal, use_gpu)
        token.check()
        line, how, value = _pick_control(goal, tab, use_gpu)
        matched = None
        log.info("steam setting: %r -> tab=%s line=%r change=%s value=%r", goal, tab, line, how, value)
    token.check()
    if not tab:
        return False, "I couldn't tell which Steam setting that is."
    show(2, f"Opening {tab}")
    nested = (matched or {}).get("nested") or ""
    if not steamdom.restore_settings(tab, nested):
        return False, f"Couldn't open the {tab} settings."
    if (matched and matched["kind"] == "open") or (not matched and (not line or how == "open")):
        return True, f"Opened {tab} settings."
    snap = steamdom.snapshot()
    if matched:
        show(3, f"Changing {(matched.get('label') or matched.get('value') or tab)[:40]}")
        ok, message = _apply_matched(snap, matched, goal, use_gpu)
        if not ok:
            steamdom.restore_settings(tab, nested)
            snap = steamdom.snapshot()
            ok, message = _apply_matched(snap, matched, goal, use_gpu)
        if ok and matched.get("wake"):
            wake = _ensure_wake_movie()
            if wake:
                message = f"{message.rstrip('.')} and {wake}."
        return ok, message
    _tab, section, what = line.split(" | ", 2)
    section = "" if section == "-" else section
    nest = ""
    if " / " in section:
        nest, section = section.split(" / ", 1)
        steamdom.open_nested(nest)
        snap = steamdom.snapshot()
    show(3, f"Changing {what.split(' ', 1)[-1][:40]}")
    if what.startswith("choice of:"):
        return _apply_choice(snap, section, how, value, goal, tab, nest, use_gpu)
    kind, label = what.split(" ", 1)
    item = _best([i for i in snap["items"] if (i.get("section") or "") == section] or snap["items"], label)
    if item is None:
        steamdom.restore_settings(tab, nest)
        snap = steamdom.snapshot()
        item = _best([i for i in snap["items"] if (i.get("section") or "") == section] or snap["items"], label)
    if item is None:
        return False, f"I couldn't find “{label}” on the {tab} page."
    ok, message = _apply_item(item, kind, how, value, goal, use_gpu)
    if not ok:
        steamdom.restore_settings(tab, nest)
        snap = steamdom.snapshot()
        item = _best(snap["items"], label)
        if item is not None:
            ok, message = _apply_item(item, kind, how, value, goal, use_gpu)
    return ok, message


def _apply_matched(snap: dict, matched: dict, goal: str, use_gpu: bool) -> tuple[bool, str]:
    kind, label, how, value = matched["kind"], matched["label"], matched["change"], matched["value"]
    section = matched.get("section") or ""
    tab, nested = matched.get("tab") or "", matched.get("nested") or ""
    if kind == "choice":
        return _apply_choice(snap, section, how, value or label, goal, tab, nested, use_gpu)
    item = _best([i for i in snap["items"] if (i.get("section") or "") == section] or snap["items"], label)
    if item is None:
        item = _best(snap["items"], label)
    if item is None:
        if tab:
            steamdom.restore_settings(tab, nested)
            snap = steamdom.snapshot()
            item = _best(snap["items"], label)
    if item is None:
        return False, f"I couldn't find “{label}” on the {matched['tab']} page."
    ok, message = _apply_item(item, kind, how, value, goal, use_gpu)
    if ok:
        return ok, message
    if tab:
        steamdom.restore_settings(tab, nested)
        snap = steamdom.snapshot()
        item = _best(snap["items"], label)
        if item is not None:
            return _apply_item(item, kind, how, value, goal, use_gpu)
    return ok, message


def _apply_item(item: dict, kind: str, how: str, value: str, goal: str, use_gpu: bool) -> tuple[bool, str]:
    label = item.get("label") or ""
    if _FORBIDDEN.search(label):
        return False, f"I won't press “{label}” by voice; please do that one yourself."
    if kind == "toggle":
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
        return _apply_dropdown(item, how, value, goal, use_gpu)
    if kind == "slider":
        return _apply_slider(item, value)
    steamdom.act(item["id"])
    time.sleep(0.45)
    return True, f"Pressed {label}."


def _ensure_wake_movie() -> str:
    snap = steamdom.snapshot()
    item = next((i for i in snap.get("items") or [] if (i.get("label") or "") == "Use as Wake Movie"), None)
    if item is None:
        return ""
    if item.get("on"):
        return "Use as Wake Movie is on"
    steamdom.act(item["id"])
    time.sleep(0.4)
    after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == "Use as Wake Movie"), {})
    return "Use as Wake Movie is on" if after.get("on") else ""
