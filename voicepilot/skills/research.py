"""Unknown request: search the web for how to do it, then let the screen agent follow the path.

Only requests that can be done in the UI on screen are acted on; anything else (terminal
commands, buying, account changes) is read back to the user as steps instead.
"""

from __future__ import annotations

import logging

from voicepilot.core import llm
from voicepilot.core.progress import current as current_progress
from voicepilot.skills import games, websearch
from voicepilot.skills.common import use_gpu

log = logging.getLogger("voicepilot")

SCHEMA = {
    "type": "object",
    "properties": {
        "doable_on_screen": {"type": "boolean"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["doable_on_screen", "steps", "summary"],
}

SYSTEM = """From the web pages, extract how to do the user's request on their PC.
Return JSON: steps = the menu path as short UI steps (e.g. "Open Settings", "Select Controller",
"Turn on Steam Input"), at most 6. doable_on_screen = true only if it is done by clicking through
menus in Steam, a game, or a desktop app (false for terminal commands, purchases, account or
password changes, deleting things). summary = one short spoken sentence of how to do it.
If the pages do not say, steps = [] and summary = "I couldn't find how to do that." """


def _where(ctx) -> str:
    running = games.running()
    if running:
        return running[0].get("name") or "the game"
    return "Steam on Linux"


def how_to(text: str, where: str = "") -> dict:
    """Web how-to for a request: {"steps": [...], "summary": str, "doable": bool, "sources": [...]}."""
    where = where or _where(None)
    hits = websearch.search(f"how to {text} in {where}", limit=5)
    page_text = websearch.fetch_context(hits, pages=3)
    if not page_text:
        return {"steps": [], "summary": "", "doable": True, "sources": []}
    data = llm.chat(llm.action_model(), [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Request: {text}\nWhere: {where}\n\nWeb pages:\n{page_text[:3500]}"},
    ], SCHEMA, use_gpu(), timeout=60, num_predict=300)
    from voicepilot.skills.agent import useful_steps

    steps = useful_steps([str(s).strip() for s in data.get("steps") or [] if str(s).strip()][:6])
    found = {"steps": steps, "summary": str(data.get("summary") or "").strip(),
             "doable": bool(data.get("doable_on_screen", True)), "sources": [h.get("url") for h in hits[:3]]}
    log.info("research: %r -> %s", text, found)
    return found


def run(text: str, ctx) -> tuple[bool, str]:
    """Unknown request: look up how (if the web knows), then work it out on screen either way."""
    from voicepilot.skills import agent

    progress = current_progress()
    if progress is not None:
        progress.stage("thinking", "Looking up how to do that…")
    found = how_to(text, _where(ctx))
    ctx.trace["research"] = found
    if found["steps"] and not found["doable"]:
        ctx.trace["speak"] = True  # terminal commands, purchases, accounts: tell, don't click
        return True, found["summary"] or "; ".join(found["steps"])
    hints = ""
    if found["steps"]:
        hints = "Steps found on the web (menus may differ):\n" + "\n".join(f"- {s}" for s in found["steps"])
    running = games.running()
    return agent.run(text, running[0] if running else None, use_gpu(), hints=hints, researched=True)
