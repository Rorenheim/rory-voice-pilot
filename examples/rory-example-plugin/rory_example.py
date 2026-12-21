"""Two small tools. Install with `pip install -e .`, or copy this file to ~/.config/voice-pilot/tools/."""

import random

from voicepilot.sdk import tool

_lamp = {"on": False}


@tool("roll_dice", "Roll dice and say what came up.", {"sides": int}, optional=("sides",), permission="read")
def roll_dice(sides=6):
    return {"ok": True, "message": f"It's a {random.randint(1, max(2, int(sides)))}."}


@tool("desk_lamp", "Turn the desk lamp on or off.", {"state": ["on", "off"]}, done="The lamp is {state}.",
      failed="switch the lamp")
def desk_lamp(state):
    _lamp["on"] = state == "on"   # a real tool would talk to the lamp here, then read its state back
    return {"ok": True, "verified": _lamp["on"] == (state == "on")}
