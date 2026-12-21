"""Context Manager: what each model call gets, and nothing more.

  environment()  session, active game, focused window, audio summary (cheap, structured)
  domains()      which tool domains a request needs; decided before any tool is offered, so a
                 Steam-settings request never sees game-config tools and the reverse
"""

from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("voicepilot")

_KEYWORDS = {
    "audio": r"\b(sound|audio|volume|mute[ds]?|unmute|hear|silent|quiet|loud|speakers?|headsets?|headphones?|"
             r"output device|pipewire|crackl\w*)\b",
    "steam": r"\b(steam|library|downloads?|launch options?|proton|compatibility|big picture|store|friends?|"
             r"achievements?|screenshots?|steam input|controller (layout|config\w*)|cloud|startup movie|boot "
             r"(screen|video|movie)|go (offline|online)|music|song|track|install|uninstall|update steam|"
             r"quick access|notifications?|reduce motion|screensaver)\b",
    "gamescope": r"\b(fps (limit|cap)|frame ?(limit|cap|rate limit)|fsr|nis|scaling|upscal\w*|hdr|vrr|"
                 r"tearing|sharpness|night mode|game mode display|refresh rate|integer scaling|composit\w*)\b",
    "desktop": r"\b(windows?|minimi[sz]e|maximi[sz]e|desktop|kde|focus)\b",
    "system": r"\b(crash\w*|logs?|process\w*|cpu|gpu|driver|kernel|error|why|broken|not working|doesn'?t work|"
              r"fix|diagnos\w*|investigate|find out|troubleshoot\w*)\b",
    "memory": r"\b(remember|from now on|always|never|don'?t|do not|prefer|forget|instead)\b",
}


def environment() -> dict:
    from voicepilot.control import session
    from voicepilot.skills import games

    env = {"session": session.session()}
    try:
        running = games.running()
        env["running_games"] = [g["name"] for g in running]
    except Exception:  # noqa: BLE001
        env["running_games"] = []
    try:
        from voicepilot.integrations import audio

        snap = audio.snapshot()
        default = next((s for s in snap["sinks"] if s["default"]), {})
        env["audio"] = {"default_output": default.get("description"), "default_muted": default.get("muted"),
                        "default_volume": default.get("volume"),
                        "apps_playing": sorted({s["app"] for s in snap["streams"] if s.get("app")})}
    except Exception:  # noqa: BLE001
        env["audio"] = {"error": "audio server not answering"}
    if env["session"] != "gamescope":
        try:
            from voicepilot.skills import desktop

            focused = next((w for w in desktop.list_windows() if w.get("active")), None)
            env["focused_window"] = focused.get("caption") if focused else None
        except Exception:  # noqa: BLE001
            pass
    return env


def named_games(text: str) -> list[dict]:
    """Installed games the request names (whole words; short names need an exact word)."""
    from voicepilot.integrations import steam

    low = f" {re.sub(r'[^a-z0-9]+', ' ', text.lower())} "
    found = []
    for game in steam.installed():
        name = re.sub(r"[^a-z0-9]+", " ", game["name"].lower()).strip()
        if name and f" {name} " in low:
            found.append(game)
    return found


def domains(text: str, env: dict) -> list[str]:
    """Tool domains for this request. Deterministic first; the model only breaks a tie."""
    picked = [d for d, pattern in _KEYWORDS.items() if re.search(pattern, text, re.I)]
    games = named_games(text)
    if games:
        picked.append("game")
    if re.search(r"\b(in[- ]game|game'?s? (settings|options|config)|graphics)\b", text, re.I):
        picked.append("game")
    # "settings" alone: Steam's unless a game is named or it says in-game
    if re.search(r"\bsettings?\b", text, re.I) and "game" not in picked and "gamescope" not in picked:
        picked.append("steam")
    if "game" in picked or games:
        picked.append("game")              # game_status is how anything learns a game is running
    if "audio" in picked and (games or "system" in picked):
        picked += ["system", "game"]
    if not picked:
        picked = _model_domains(text, env)
    picked.append("memory")
    return list(dict.fromkeys(picked))


def _model_domains(text: str, env: dict) -> list[str]:
    from voicepilot.agent import model
    from voicepilot.agent.tools import DOMAINS

    schema = {"type": "object", "properties": {"domains": {"type": "array", "items": {
        "type": "string", "enum": [d for d in DOMAINS if d != "memory"]}}}, "required": ["domains"]}
    listing = "\n".join(f"- {d}: {why}" for d, why in DOMAINS.items() if d != "memory")
    try:
        data = model.json_call([
            {"role": "system", "content": "Pick the areas a gaming-PC assistant needs for this request. "
                                          "JSON only.\n" + listing},
            {"role": "user", "content": f"Environment: {json.dumps(env)}\nRequest: {text}"}], schema, 120)
    except Exception:  # noqa: BLE001
        log.exception("domain pick failed")
        data = {}
    return [d for d in data.get("domains") or [] if d in DOMAINS] or ["system", "steam"]
