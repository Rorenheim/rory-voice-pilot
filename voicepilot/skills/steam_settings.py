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
    return difflib.SequenceMatcher(None, a, b).ratio()


def _best(items: list[dict], label: str) -> dict | None:
    scored = sorted(((_similar(i.get("label") or i.get("value") or "", label), i) for i in items),
                    key=lambda p: p[0], reverse=True)
    return scored[0][1] if scored and scored[0][0] >= 0.6 else None


def _state(item: dict) -> str:
    if "on" in item:
        return "on" if item["on"] else "off"
    return item.get("value") or ""


def _apply_choice(snap: dict, section: str, change: str, value: str) -> tuple[bool, str]:
    radios = [i for i in snap["items"] if i["role"] == "radio"]
    current = next((i for i in radios if i.get("on")), None)
    if change == "different":
        same = [i for i in radios if not i.get("on") and i.get("section") == (current or {}).get("section")]
        target = (same or [i for i in radios if not i.get("on")] or [None])[0]
    else:
        target = _best(radios, value)
    if target is None:
        return False, f"I couldn't find “{value}” there."
    steamdom.act(target["id"])
    time.sleep(0.5)
    now = next((i for i in steamdom.snapshot()["items"] if i["role"] == "radio" and i.get("on")), None)
    if now and now.get("label") == target.get("label"):
        before = f"{current['label']} → " if current else ""
        note = " (it will download first)" if (target.get("section") or "").lower().startswith("not downloaded") else ""
        return True, f"{section or 'Choice'}: {before}{target['label']}{note}."
    return False, f"Steam didn't accept “{target['label']}”."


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


def change(goal: str, use_gpu: bool) -> tuple[bool, str]:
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
    tab = _pick_tab(goal, use_gpu)
    token.check()
    line, how, value = _pick_control(goal, tab, use_gpu)
    token.check()
    log.info("steam setting: %r -> tab=%s line=%r change=%s value=%r", goal, tab, line, how, value)
    if not tab:
        return False, "I couldn't tell which Steam setting that is."
    show(2, f"Opening {tab}")
    if not steamdom.open_settings_tab(tab):
        return False, f"Couldn't open the {tab} settings."
    if not line or how == "open":
        return True, f"Opened {tab} settings."
    _tab, section, what = line.split(" | ", 2)
    section = "" if section == "-" else section
    snap = steamdom.snapshot()
    show(3, f"Changing {what.split(' ', 1)[-1][:40]}")
    if what.startswith("choice of:"):
        return _apply_choice(snap, section, how, value)
    kind, label = what.split(" ", 1)
    item = _best([i for i in snap["items"] if (i.get("section") or "") == section] or snap["items"], label)
    if item is None:
        return False, f"I couldn't find “{label}” on the {tab} page."
    if _FORBIDDEN.search(label):
        return False, f"I won't press “{label}” by voice; please do that one yourself."
    if kind == "toggle":
        want = {"on": True, "off": False}.get(how, not item.get("on"))
        if bool(item.get("on")) == want:
            return True, f"{label} is already {'on' if want else 'off'}."
        steamdom.act(item["id"])
        time.sleep(0.4)
        after = next((i for i in steamdom.snapshot()["items"] if i.get("label") == item["label"]), {})
        ok = bool(after.get("on")) == want
        return ok, (f"{label}: {'on' if want else 'off'}." if ok else f"Steam didn't change {label}.")
    if kind == "dropdown":
        return _apply_dropdown(item, how, value, goal, use_gpu)
    if kind == "slider":
        return _apply_slider(item, value)
    steamdom.act(item["id"])
    return True, f"Pressed {label}."
