"""The model picks which capability groups a request needs, and writes a checklist for chained requests."""

from __future__ import annotations

import json
import logging

from voicepilot.agent import model
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")

PROMPT = """You route requests for Rory, a voice assistant on a Linux gaming PC (Steam, games, KDE desktop or
Game Mode, web browser). Pick the 1-3 tool groups needed to do the request, from this list:
{groups}

Also write a checklist ONLY when the request asks for several things one after another (for example
"do A and then B"): one short item per thing, in order, in the user's words. For a single thing, the
checklist is empty. Never add things the user did not ask for. If a game is running and the user does not
name Steam, menus, settings, controls and chat mean the game's own."""


def pick(request: str, snap: dict, env_line: str = "", conversation: str = "") -> tuple[list[str], list[str]]:
    from voicepilot.capabilities import GROUPS

    names = list(GROUPS)
    schema = {"type": "object", "properties": {
        "groups": {"type": "array", "items": {"type": "string", "enum": names}, "minItems": 1, "maxItems": 3},
        "checklist": {"type": "array", "items": {"type": "string"}, "maxItems": 6}},
        "required": ["groups", "checklist"]}
    groups_text = "\n".join(f"- {k}: {v}" for k, v in GROUPS.items())
    user = (f"{conversation}Now: {json.dumps(snap, default=str)}\n{env_line}\nRequest: {request}")
    try:
        data = model.json_call([{"role": "system", "content": PROMPT.format(groups=groups_text)},
                                {"role": "user", "content": user}], schema, num_predict=160)
    except Cancelled:
        raise
    except Exception as exc:  # noqa: BLE001 - no pick: offer every group rather than none
        log.warning("group pick failed: %s", exc)
        data = {}
    groups = [g for g in data.get("groups") or [] if g in GROUPS][:3] or names
    checklist = [str(s).strip() for s in data.get("checklist") or [] if str(s).strip()][:6]
    if len(checklist) == 1:
        checklist = []
    return groups, checklist
