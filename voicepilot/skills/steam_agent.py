"""Do anything inside Steam's own interface (Big Picture / Game Mode) from a plain goal.

Each step reads the visible page as numbered controls (steamdom.snapshot: role, label, state,
section) and lets the warm 4B model pick one action: open a main page or settings tab, click,
toggle, choose a dropdown option, set a slider, go back, or finish. The whole goal and every
step so far go into each prompt, so multi-part requests ("Settings -> Customization -> change
the startup movie") are carried through to the end instead of stopping after the first page.
The settings catalog (all tabs and their controls) tells the model where things live.
"""

from __future__ import annotations

import logging
import time

from voicepilot.core import llm
from voicepilot.core.progress import current as current_progress
from voicepilot.core.tasks import current_token
from voicepilot.skills import steamdom

log = logging.getLogger("voicepilot")

MAX_STEPS = 12

SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["page", "tab", "click", "choose", "slider", "back", "done", "fail"]},
        "id": {"type": "string"},
        "value": {"type": "string"},
        "say": {"type": "string"},
    },
    "required": ["action", "id", "value", "say"],
}

SYSTEM = """You operate Steam's Big Picture interface for the user. One action per reply, JSON only.
You see the whole goal, the actions done so far, and the controls on the page now:
"c3: checkbox "Label" (ON|off) — description", "c7: combobox "Label" = current value",
"c9: radio "Name" (ON)" (the selected choice), "slider ... = value [min..max]", buttons.
Actions:
- page: open a main page; value = home, library, store, friends, media, downloads or settings.
- tab: open a settings tab; value = the tab name exactly as listed in the settings map.
- click: press control id (buttons, checkboxes to flip them, radio choices, combobox to open it).
- choose: a dropdown list is open; id = the option id to pick.
- slider: id = the slider, value = the number to set.
- back: go back one page.
- done: the whole goal is complete. say = one short sentence of what changed.
- fail: impossible here. say = why, briefly.
Rules: finish the WHOLE goal, not just the first part; opening a page is never the end if the goal
asks to change something. Check the current state first: if a toggle is already as wanted, it is
done. "Something different" means pick a different option than the one that is ON.
Never touch Power, Sign Out, Delete, Uninstall, Remove, Reset or Factory options.
Unused fields: "". say: at most 12 words."""

_FORBIDDEN = ("power", "sign out", "log out", "delete", "uninstall", "remove", "reset", "factory", "format",
              "shut down", "restart", "reboot", "forget")


def _forbidden(label: str) -> bool:
    low = (label or "").lower()
    return any(word in low for word in _FORBIDDEN)


def run(goal: str, use_gpu: bool, steps_hint: str = "") -> tuple[bool, str]:
    token = current_token()
    progress = current_progress()
    if not steamdom.available():
        return False, "Steam's interface isn't reachable. Is Steam open in Big Picture or Game Mode?"
    settings_map = steamdom.catalog_summary()
    if not settings_map:
        if progress is not None:
            progress.stage("thinking", "Learning Steam's settings (one time)…")
        steamdom.crawl_settings()
        settings_map = steamdom.catalog_summary()
    model = llm.action_model()
    history: list[str] = []
    same = 0
    last_listing = ""
    for step_no in range(1, MAX_STEPS + 1):
        token.check()
        snap = steamdom.snapshot()
        listing = steamdom.listing(snap)
        same = same + 1 if listing == last_listing else 0
        last_listing = listing
        if same >= 3:
            return False, "Steam's page stopped changing."
        user = (f"Goal: {goal}\n"
                + (f"Plan: {steps_hint}\n" if steps_hint else "")
                + "Done so far:\n" + ("\n".join(history[-8:]) or "(nothing yet)") + "\n"
                + ("(the page did not change after the last action)\n" if same else "")
                + f"Settings map (tab: sections | controls):\n{settings_map}\n\n"
                + f"Page now:\n{listing[:3500]}\n\nNext action as JSON.")
        try:
            step = llm.chat(model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                            SCHEMA, use_gpu, timeout=60, num_predict=90)
        except Exception:  # noqa: BLE001
            log.exception("steam agent: model call failed")
            step = {}
        token.check()
        action = str(step.get("action") or "")
        item_id = str(step.get("id") or "").strip()
        value = str(step.get("value") or "").strip()
        say = str(step.get("say") or "").strip()
        items = {item["id"]: item for item in snap.get("items") or []}
        item = items.get(item_id)
        log.info("steam agent %d: %s %s %r (%s)", step_no, action, item_id, value, item.get("label") if item else "-")

        def show(text: str) -> None:
            if progress is not None:
                progress.step(step_no, MAX_STEPS, text)

        if action == "done":
            return True, say or "Done."
        if action == "fail":
            return False, say or "I couldn't do that in Steam."
        if action in ("page", "tab"):
            value = value or item_id  # the model sometimes puts the name in "id"
        if action == "page":
            show(f"Opening {value}")
            ok = steamdom.go(value)
            history.append(f"page {value}" + ("" if ok else " -> unknown page"))
        elif action == "tab":
            show(f"Opening {value}")
            ok = steamdom.open_settings_tab(value)
            history.append(f"tab {value}" + ("" if ok else " -> no such tab; use a name from the settings map"))
        elif action == "back":
            show("Going back")
            steamdom.back()
            history.append("back")
        elif action in ("click", "choose", "slider"):
            if item is None:
                history.append(f"{action} {item_id} -> no such id on this page")
                continue
            label = item.get("label") or item.get("value") or item_id
            if _forbidden(label):
                history.append(f'{action} "{label}" -> BLOCKED, not allowed')
                continue
            show(f"{'Setting' if action == 'slider' else 'Selecting'} “{label}”")
            result = steamdom.act(item_id, "slider" if action == "slider" else "click", value)
            before = ""
            if "on" in item:
                before = f" (was {'ON' if item['on'] else 'off'})"
            history.append(f'{action} {item["role"]} "{label}"{before}' + (f" to {value}" if value else "")
                           + ("" if result.startswith("ok") else f" -> {result}"))
        else:
            history.append("no valid action; use one of the listed actions")
            continue
        token.sleep(0.45)
    return False, "That took too many steps in Steam; stopped."
