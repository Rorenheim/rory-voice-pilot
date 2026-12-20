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


def run(text: str, ctx) -> tuple[bool, str]:
    progress = current_progress()
    where = _where(ctx)
    if progress is not None:
        progress.stage("thinking", "Looking up how to do that…")
    hits = websearch.search(f"how to {text} in {where}", limit=5)
    page_text = websearch.fetch_context(hits, pages=3)
    if not page_text:
        return False, f'I don\'t know how to do "{text}" yet, and the web search found nothing.'
    gpu = use_gpu()
    data = llm.chat(llm.action_model(), [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": f"Request: {text}\nWhere: {where}\n\nWeb pages:\n{page_text[:3500]}"},
    ], SCHEMA, gpu, timeout=60, num_predict=300)
    steps = [str(s).strip() for s in data.get("steps") or [] if str(s).strip()][:6]
    summary = str(data.get("summary") or "").strip()
    log.info("research: %r -> on_screen=%s steps=%s", text, data.get("doable_on_screen"), steps)
    ctx.trace["research"] = {"steps": steps, "summary": summary, "sources": [h.get("url") for h in hits[:3]]}
    if not steps:
        return False, summary or "I couldn't find how to do that."
    if not data.get("doable_on_screen"):
        ctx.trace["speak"] = True
        return True, summary or "; ".join(steps)
    from voicepilot.skills import agent

    running = games.running()
    hints = "Steps found on the web (menus may differ):\n" + "\n".join(f"- {s}" for s in steps)
    return agent.run(text, running[0] if running else None, gpu, hints=hints)
