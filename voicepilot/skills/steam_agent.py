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
import re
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
        "action": {"type": "string", "enum": ["page", "tab", "click", "choose", "slider", "type", "back", "done", "fail"]},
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
- type: id = a search or text field, value = the words to type.
- back: go back one page.
- done: the whole goal is complete. say = one short sentence of what changed.
- fail: impossible here. say = why, briefly.
Rules: finish the WHOLE goal, not just the first part; opening a page is never the end if the goal
asks to change something. Check the current state first: if a toggle is already as wanted, it is
done. "Something different" means pick a different option than the one that is ON.
Stay on the settings tab or nested page the goal needs. If a click leaves that page, go back to it
and use the same control again. If a choice is not selected after a click, click that same choice
again; do not open the Downloads tab unless the goal asks for downloads.
If the named page or target is already open, reply done. Do not click another sidebar item.
Never repeat the same click, and never toggle between two controls such as MENU and Friends.
Never touch Power, Sign Out, Delete, Uninstall, Remove, Reset or Factory options.
Unused fields: "". say: at most 12 words."""

_FORBIDDEN = ("power", "sign out", "log out", "delete", "uninstall", "remove", "reset", "factory", "format",
              "shut down", "restart", "reboot", "forget")


def _forbidden(label: str) -> bool:
    low = (label or "").lower()
    return any(word in low for word in _FORBIDDEN)


def _context(goal: str) -> tuple[str, str, bool]:
    from voicepilot.skills import steam_settings, steamui

    matched = steam_settings.match_request(goal)
    tab = (matched or {}).get("tab") or ""
    nested = (matched or {}).get("nested") or ""
    if not tab:
        key = steamui.settings_tab(goal) or ""
        tab = (steamui.TABS.get(key) or {}).get("label") or ""
    settings_goal = bool(tab or steam_settings.looks_like_setting(goal)
                         or re.search(r"\bsettings?\b", goal, re.I))
    return tab, nested, settings_goal


def run(goal: str, use_gpu: bool, steps_hint: str = "") -> tuple[bool, str]:
    token = current_token()
    progress = current_progress()
    if not steamdom.available():
        return False, "Steam's interface isn't reachable. Is Steam open in Big Picture or Game Mode?"
    from voicepilot.skills import steam_settings

    matched = steam_settings.match_request(goal)
    if matched and matched.get("kind") not in ("", "open"):
        return steam_settings.change(goal, use_gpu, matched=matched)
    settings_map = steamdom.catalog_summary()
    if not settings_map:
        if progress is not None:
            progress.stage("thinking", "Learning Steam's settings (one time)…")
        steamdom.crawl_settings()
        settings_map = steamdom.catalog_summary()
    from voicepilot.skills.agent import action_token, goal_reached, repeated_or_oscillating

    tab, nested, settings_goal = _context(goal)
    wants_downloads = bool(re.search(r"\bdownloads?\b", goal, re.I))
    model = llm.action_model()
    history: list[str] = []
    same = 0
    last_listing = ""
    recovered = False
    last_choice = ""
    recent_tokens: list[str] = []
    last_label = ""
    no_progress = 0
    refused = 0
    ignore_stall = False
    for step_no in range(1, MAX_STEPS + 1):
        token.check()
        if settings_goal and tab and not steamdom.on_settings_tab(tab):
            steamdom.restore_settings(tab, nested)
            history.append(f"returned to {tab} settings")
        snap = steamdom.snapshot()
        listing = steamdom.listing(snap)
        stalled = bool(last_listing) and listing == last_listing
        if stalled and not ignore_stall:
            same += 1
            no_progress += 1
        elif not stalled:
            same = 0
            no_progress = 0
        ignore_stall = False
        last_listing = listing
        if goal_reached(goal, page=snap.get("route") or "", listing=listing):
            return True, "Done."
        if same >= 3:
            if settings_goal and tab and not recovered:
                steamdom.restore_settings(tab, nested)
                if last_choice:
                    live = next((i for i in steamdom.snapshot().get("items") or []
                                 if (i.get("label") or "") == last_choice), None)
                    if live is not None:
                        steamdom.act(live["id"])
                        history.append(f'retried "{last_choice}" on {tab}')
                recovered = True
                same = 0
                last_listing = ""
                continue
            return False, "Steam's page stopped changing."
        user = (f"Goal: {goal}\n"
                + (f"Plan: {steps_hint}\n" if steps_hint else "")
                + "Done so far:\n" + ("\n".join(history[-8:]) or "(nothing yet)") + "\n"
                + ("(the page did not change after the last action)\n" if same else "")
                + ("The last actions failed or repeated. Choose a different control.\n" if no_progress >= 2 else "")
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

        def show(text: str) -> None:
            if progress is not None:
                progress.step(step_no, MAX_STEPS, text)

        if action == "done":
            log.info("steam agent %d: done (%s)", step_no, say)
            return True, say or "Done."
        if action == "fail":
            log.info("steam agent %d: fail (%s)", step_no, say)
            return False, say or "I couldn't do that in Steam."
        if action in ("page", "tab"):
            value = value or item_id  # the model sometimes puts the name in "id"
        pending = ""
        if action in ("page", "tab"):
            pending = action_token(action, value)
        elif action == "back":
            pending = "back:"
        elif action in ("click", "choose", "slider", "type") and item is not None:
            pending = action_token("click", item.get("label") or item.get("value") or item_id)
        if pending and repeated_or_oscillating(recent_tokens, pending):
            log.info("steam agent %d: refused %s", step_no, pending)
            history.append(f"{pending} -> already tried; pick a different control")
            no_progress += 1
            refused += 1
            ignore_stall = True
            if refused >= 3:
                return False, "I kept repeating the same action."
            continue
        log.info("steam agent %d: %s %s %r (%s)", step_no, action, item_id, value, item.get("label") if item else "-")
        if action == "page":
            if settings_goal and not wants_downloads and value.strip().lower() in ("downloads", "download"):
                history.append("page downloads -> stay in settings; click the same control again")
                if tab:
                    steamdom.restore_settings(tab, nested)
                continue
            show(f"Opening {value}")
            ok = steamdom.go(value)
            history.append(f"page {value}" + ("" if ok else " -> unknown page"))
            recent_tokens.append(action_token("page", value))
            last_label = value
        elif action == "tab":
            if settings_goal and tab and not wants_downloads and value.strip().lower() in ("downloads", "download"):
                history.append("tab Downloads -> stay on the current settings tab")
                steamdom.restore_settings(tab, nested)
                continue
            show(f"Opening {value}")
            ok = steamdom.open_settings_tab(value)
            history.append(f"tab {value}" + ("" if ok else " -> no such tab; use a name from the settings map"))
            recent_tokens.append(action_token("tab", value))
            last_label = value
        elif action == "back":
            show("Going back")
            steamdom.back()
            history.append("back")
            recent_tokens.append("back:")
        elif action in ("click", "choose", "slider", "type"):
            if item is None:
                history.append(f"{action} {item_id} -> no such id on this page")
                continue
            label = item.get("label") or item.get("value") or item_id
            if _forbidden(label):
                history.append(f'{action} "{label}" -> BLOCKED, not allowed')
                continue
            show(f"{'Typing' if action == 'type' else 'Setting' if action == 'slider' else 'Selecting'} “{label}”")
            result = steamdom.act(item_id, action if action in ("slider", "type") else "click", value)
            before = ""
            if "on" in item:
                before = f" (was {'ON' if item['on'] else 'off'})"
            history.append(f'{action} {item["role"]} "{label}"{before}' + (f" to {value}" if value else "")
                           + ("" if result.startswith("ok") else f" -> {result}"))
            recent_tokens.append(action_token("click", label))
            last_label = label
            if goal_reached(goal, page=snap.get("route") or "", listing=listing, last_label=last_label):
                return True, f"Opened {label}."
            if item.get("role") == "radio":
                last_choice = label
                time.sleep(0.45)
                after = steamdom.snapshot()
                chosen = next((i for i in after.get("items") or []
                               if i.get("role") == "radio" and (i.get("label") or "") == label), None)
                if chosen is not None and not chosen.get("on"):
                    steamdom.act(chosen["id"])
                    history.append(f'clicked "{label}" again because it was not selected yet')
            if settings_goal and tab and not steamdom.on_settings_tab(tab):
                steamdom.restore_settings(tab, nested)
                history.append(f"click left the page; returned to {tab}")
        else:
            history.append("no valid action; use one of the listed actions")
            continue
        token.sleep(0.45)
    return False, "That took too many steps in Steam; stopped."
