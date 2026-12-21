"""Look at the screen and judge whether a visible request was really carried out.

on_screen(request) -> {"achieved": True | False | None, "why": str}
None means it could not look (no screenshot, model error): callers treat that as unverified, never as done.
The question is built by the model from the request, so nothing here knows particular screens.
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger("voicepilot")

# Requests whose outcome is something you can see: these are checked on screen.
VISIBLE = re.compile(r"\b(close|dismiss|get rid of|hide|remove|accept|reject|decline|click|press|tap|select|"
                     r"choose|open|show|go to|switch to|navigate|type|enter|fill|scroll|expand|collapse|"
                     r"turn (on|off)|enable|disable|set|change|mute|unmute|pause|resume)\b", re.I)

JUDGE = """You check a PC assistant's work by looking at a screenshot of the screen right now.
The user asked for something; decide only from what is visible whether it is done NOW.
- Something the user wanted gone (a popup, banner, dialog, window) must not be visible anywhere.
- Something the user wanted open or shown must be what is in front of them (focused, not behind another window).
- Text the user wanted typed must be visible in the right place.
- If the screenshot cannot show it either way (a sound setting, a background change), answer visible=false.
Answer achieved=true only if the screenshot clearly shows the request is satisfied."""

_SCHEMA = {"type": "object", "properties": {
    "visible": {"type": "boolean"}, "achieved": {"type": "boolean"}, "why": {"type": "string"}},
    "required": ["visible", "achieved", "why"]}


def checkable(request: str) -> bool:
    return bool(VISIBLE.search(request or ""))


def _shot() -> tuple[str, str]:
    """(png base64 of the screen, OCR text of the focused window)."""
    from voicepilot.skills.agent import Observation

    obs = Observation()
    text = " ".join(w.text for w in obs.words)[:1500] if obs.words else ""
    return obs.png_b64(), text


def on_screen(request: str) -> dict:
    if not checkable(request):
        return {"achieved": None, "why": "not something the screen shows"}
    try:
        image, text = _shot()
    except Exception as error:  # noqa: BLE001
        log.warning("verify: no screenshot: %s", error)
        return {"achieved": None, "why": "could not take a screenshot"}
    from voicepilot.agent import model

    try:
        data = model.json_call([
            {"role": "system", "content": JUDGE},
            {"role": "user", "content": f"Request: {request}\nText read on screen: {text or '(none)'}",
             "images": [image]}], _SCHEMA, 120)
    except Exception as error:  # noqa: BLE001 - cancellation propagates from the model call itself
        if type(error).__name__ == "Cancelled":
            raise
        log.warning("verify: judge failed: %s", error)
        return {"achieved": None, "why": "could not judge the screen"}
    if not data or not data.get("visible"):
        return {"achieved": None, "why": str((data or {}).get("why") or "the screen doesn't show it")[:160]}
    out = {"achieved": bool(data.get("achieved")), "why": str(data.get("why") or "")[:160]}
    log.info("verify: %r -> %s (%s)", request, out["achieved"], out["why"])
    return out
