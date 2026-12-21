"""KDE desktop: which windows are open and which one has focus (read-only for the MVP)."""

from __future__ import annotations

from voicepilot.agent.tools import tool


@tool("desktop_windows", "desktop", "Open windows on the KDE desktop and which one is focused.")
def windows() -> dict:
    from voicepilot.control import session
    from voicepilot.skills import desktop

    if session.session() == "gamescope":
        return {"ok": False, "error": "Game Mode has no desktop windows"}
    rows = [{"title": w.get("caption"), "app": w.get("cls"), "focused": bool(w.get("active")),
             "minimized": bool(w.get("minimized"))} for w in desktop.list_windows()]
    return {"ok": True, "windows": rows[:20]}
