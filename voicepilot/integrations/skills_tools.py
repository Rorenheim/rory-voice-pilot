"""The v2 skills (open apps and websites, type, windows, Discord, messengers, in-game settings by
screen, Steam pages by screen, ...) as agent tools, so the engine keeps everything the old router
could do. Each skill keeps its own behaviour; the tool only gives it typed fields and a domain.

Skills now covered natively elsewhere (Steam client, Steam settings, Gamescope, game status) are
left out, so the model doesn't see two tools for one job.
"""

from __future__ import annotations

import re

from voicepilot.agent.tools import Tool, add

# skill -> (domain, permission)
EXPOSED = {
    "open_app": ("desktop", "reversible"),
    "open_website": ("desktop", "reversible"),
    "window": ("desktop", "reversible"),
    "type_text": ("desktop", "reversible"),
    "mouse": ("desktop", "reversible"),
    "gamepad": ("desktop", "reversible"),
    "screen_task": ("desktop", "reversible"),
    "screenshot": ("desktop", "read"),
    "hdr": ("desktop", "reversible"),
    "discord_join": ("desktop", "reversible"),
    "discord_leave": ("desktop", "reversible"),
    "discord_mute": ("desktop", "reversible"),
    "discord_deafen": ("desktop", "reversible"),
    "send_message": ("desktop", "reversible"),     # drafts only; nothing is sent
    "confirm_send": ("desktop", "sensitive"),      # actually sends the drafted message
    "answer_me": ("desktop", "read"),
    "open_game": ("game", "reversible"),
    "close_game": ("game", "reversible"),
    "pause_game": ("game", "reversible"),
    "resume_game": ("game", "reversible"),
    "game_info": ("game", "read"),
    "change_setting": ("game", "reversible"),      # in-game settings, by looking at the game
    "change_controls": ("game", "reversible"),
    "plugin_status": ("game", "read"),
    "set_volume": ("audio", "reversible"),
    "power_limit": ("system", "sensitive"),
    "steam_search": ("steam", "read"),
    "steam_ui": ("steam", "reversible"),           # a Steam page by screen, when no Steam tool fits
}
_FIELD = re.compile(r'"(game|goal|text|target|app|contact)"\s*=')


def _params(help_text: str) -> tuple[dict, list]:
    fields = list(dict.fromkeys(_FIELD.findall(help_text)))
    return {f: {"type": "string"} for f in fields}, fields[:1]


def register_all() -> None:
    from voicepilot.core.progress import current as current_progress
    from voicepilot.core.tasks import current_token
    from voicepilot.router import registry

    registry._load()
    for name, (domain, permission) in EXPOSED.items():
        skill = registry.SKILLS.get(name)
        if skill is None:
            continue
        params, required = _params(skill.help)

        def run(_skill=skill, **args):
            words = " ".join(str(args.get(k) or "") for k in ("goal", "app", "game", "target", "contact", "text")).strip()
            ctx = registry.Context(words or _skill.name.replace("_", " "), {k: v for k, v in args.items() if v},
                                   current_token(), current_progress(), {})
            ok, message = _skill.run(ctx)
            return {"ok": bool(ok), "message": message}

        add(Tool(name=f"do_{name}", domain=domain, description=skill.help, run=run, params=params,
                 required=required, permission=permission))


register_all()
