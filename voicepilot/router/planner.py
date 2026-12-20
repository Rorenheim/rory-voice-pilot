"""Multi-step requests: "open the browser and open LinkedIn", "open Cuphead, then set volume to 40".

The request is split into steps by its own words, with no model guessing:
  strong separators always split: "then", "and then", "after that", "afterwards", "next", "->", ";"
  weak separators (",", "and") split only when the next part starts with a command verb,
    so "Hellblade and Senua" or "type salt and pepper" stay whole.
  Text after type/write/say/message only splits on a strong separator.
  Settings clauses that belong together ("go to Settings, open Customization and change the boot
    screen") are joined into one step, because the settings skill finds the tab itself.

Each step is then routed exactly like a command said on its own (rules, macros, the intent
model), when its turn comes, so it sees the state the earlier steps left behind. Progress shows
"2/3", every step and its result goes into the request thread (trace["plan"]), and a failed step
stops the rest, since later steps usually depend on it.
"""

from __future__ import annotations

import logging
import re
import time

from voicepilot.router.registry import Context, skill

log = logging.getLogger("voicepilot")

MAX_STEPS = 8

VERBS = (r"open|close|quit|exit|launch|start|run|play|stop|pause|resume|go|navigate|switch|change|set|turn|"
         r"enable|disable|toggle|make|pick|choose|select|type|write|send|message|text|join|leave|call|take|"
         r"press|hit|increase|decrease|raise|lower|mute|unmute|deafen|minimi[sz]e|maximi[sz]e|restore|focus|show|"
         r"find|search|look|install|uninstall|update|download|restart|apply|put|move|scroll|click|tell|read|"
         r"visit|load|bring|navigate|check|add|remove|create|record|save|lock|unlock|log|sign|watch|listen|skip|"
         r"next|previous|bind|map|rebind|enter|exit|hide|reload|refresh|connect|disconnect|google|ask|translate|"
         r"buy|order|equip|use|accept|decline|invite|answer|reply|hang")
_LEADING = re.compile(rf"^(?:please\s+|also\s+|now\s+|and\s+|can you\s+|could you\s+)*(?:{VERBS})\b", re.I)
_TYPING = re.compile(r"^(?:please\s+)?(?:type|write|say|message|text|send)\b", re.I)
_STRONG = r"->|→|;|\band\s+then\b|,?\s*\bthen\b|\bafter\s+that\b|\bafterwards\b|\bafter\s+which\b|\band\s+next\b"
_WEAK = r",|\band\b|\bplus\b"
_SEPARATOR = re.compile(rf"\s*({_STRONG}|{_WEAK})\s*", re.I)
_SETTINGS = re.compile(r"\bsettings?\b", re.I)
_CHANGE = re.compile(r"^(?:please\s+|and\s+)?(?:change|set|turn|enable|disable|switch|pick|choose|toggle|make|"
                     r"select|use|put|increase|decrease|raise|lower)\b", re.I)


def _strong(separator: str) -> bool:
    return bool(re.fullmatch(_STRONG, separator.strip(), re.I))


def _clean(part: str) -> str:
    return re.sub(r"^(?:and|also|then|now|please)\s+", "", part.strip(" ,.!?"), flags=re.I).strip(" ,.!?")


_TAB_NAMES = ("system", "internet", "storage", "display", "audio", "controller", "keyboard", "customization",
              "accessibility", "notifications", "friends & chat", "friends and chat", "downloads", "cloud",
              "in game", "compatibility", "family", "remote play", "in-game voice", "game recording", "home",
              "library", "store", "interface", "account", "security", "power")


def _tab_names() -> list[str]:
    from voicepilot.skills import steamdom

    names = [str(t.get("label") or "").lower() for t in steamdom.load_catalog().get("tabs") or []]
    return [n for n in names if n] or list(_TAB_NAMES)


def tab_named(part: str) -> bool:
    """Names a Steam settings tab: "Customization", "open the Audio tab"."""
    low = re.sub(r"^(?:open|go to|select|switch to|pick|choose)\s+(?:the\s+)?", "", part.lower().strip(" ,.!?"))
    low = re.sub(r"\s+(tab|page|section|settings?)$", "", low)
    return low in _tab_names()


def _settingsy(part: str) -> bool:
    return bool(_SETTINGS.search(part) or (tab_named(part) and re.search(r"\b(tab|page|section)\b", part, re.I)))


def split(text: str) -> list[str]:
    """The request's steps, in order. One element when it is a single command."""
    pieces = _SEPARATOR.split((text or "").strip())
    parts: list[str] = [pieces[0]]
    strong = False  # separators with nothing between them ("and, after that") count as one
    weak = ""
    for i in range(1, len(pieces) - 1, 2):
        separator, piece = pieces[i], pieces[i + 1]
        strong = strong or _strong(separator)
        weak = weak or separator
        if not piece.strip(" ,.!?"):
            continue
        current = parts[-1]
        starts = bool(_LEADING.match(piece.strip()))
        if strong or (starts and not _TYPING.match(_clean(current))) or not current.strip(" ,.!?"):
            parts.append(piece)
        else:
            glue = "," if weak.strip() == "," else f" {weak.strip()}"
            parts[-1] = f"{current.rstrip()}{glue} {piece.lstrip()}"
        strong, weak = False, ""
    steps = [_clean(p) for p in parts]
    steps = [s for s in steps if s]
    return _join_settings(steps)[:MAX_STEPS]


def _join_settings(steps: list[str]) -> list[str]:
    """Settings navigation followed by the tab and the change it leads to is one step."""
    out: list[str] = []
    for step in steps:
        bare_tab = tab_named(step)
        if out and _settingsy(out[-1]) and (_settingsy(step) or _CHANGE.match(step) or bare_tab) \
                and not re.search(r"\b(game|in[- ]game)\b", step, re.I):
            out[-1] = f"{out[-1]}, {step}"
        else:
            out.append(step)
    return out


def is_compound(text: str) -> bool:
    return len(split(text)) >= 2


_SETTLE = {"open_app": 1.5, "open_game": 2.0, "open_website": 1.0, "open_steam": 0.8, "steam_page": 0.8,
           "steam_settings": 0.8, "discord_join": 1.0}


@skill("plan", "several actions in one request, run in order", in_prompt=False)
def run_plan(ctx: Context):
    from voicepilot.router import registry, router
    from voicepilot.skills import games
    from voicepilot.skills.common import use_gpu

    steps = ctx.intent.get("steps") or split(ctx.text)
    record = [{"step": i + 1, "text": text, "status": "pending"} for i, text in enumerate(steps)]
    ctx.trace["plan"] = record
    log.info("plan: %s", steps)
    said: list[str] = []
    finished: list[str] = []
    for i, text in enumerate(steps):
        ctx.token.check()
        entry = record[i]
        ctx.progress.step(i + 1, len(steps), text)
        started = time.monotonic()
        entry["status"] = "running"
        running = ", ".join(g["name"] for g in games.running())
        found = router.route(text, running, use_gpu(), allow_plan=False)
        entry.update(route=found.kind, skill=found.skill,
                     fields={k: v for k, v in found.intent.items() if v and k != "action"})
        if found.kind == "blocked":
            entry.update(status="failed", result=found.message)
            return False, _summary(i, steps, found.message)
        target = registry.get(found.skill)
        ok, message = False, f'no skill for "{text}"'
        if target is not None and found.skill not in ("research", "screen_task"):
            ctx.token.check()
            try:
                ok, message = target.run(Context(text, found.intent, ctx.token, ctx.progress, ctx.trace))
            except Exception as error:  # Cancelled is a BaseException, so a cancel still passes through
                log.exception("plan step %d failed", i + 1)
                ok, message = False, f"{type(error).__name__}: {error}"
        if not ok and found.kind != "plan" and target is not None:
            from voicepilot.router import repair

            fixed = repair.fix(text, use_gpu()) if repair.DEAD_END.search(message or "") else None
            again = router.route(fixed, running, use_gpu(), allow_plan=False, allow_repair=False) if fixed else None
            again_skill = registry.get(again.skill) if again else None
            if again_skill is not None and again.skill not in ("research", "screen_task") and again.kind != "blocked":
                entry["repaired"] = {"from": text, "to": fixed}
                text = fixed
                ok, message = again_skill.run(Context(text, again.intent, ctx.token, ctx.progress, ctx.trace))
        if not ok:
            # No ready-made skill, or it didn't work: work this step out on the screen.
            entry["fallback"] = {"skill": found.skill, "result": message}
            entry["skill"] = "explore"
            ctx.progress.step(i + 1, len(steps), f"Working out: {text}")
            ok, message = explore(text, ctx.text, finished)
        entry.update(status="done" if ok else "failed", result=message, seconds=round(time.monotonic() - started, 2))
        if not ok:
            return False, _summary(i, steps, message)
        finished.append(f"{text} -> {message}")
        if message:
            said.append(message)
        if i + 1 < len(steps) and ctx.token.wait(_SETTLE.get(found.skill, 0.35)):
            ctx.token.check()
    return True, " ".join(said) or f"Done, {len(steps)} steps."


def explore(goal: str, request: str, finished: list[str]) -> tuple[bool, str]:
    """Hand one step to the screen explorer, with the whole request and what is already done."""
    from voicepilot.skills import agent, games
    from voicepilot.skills.common import use_gpu

    running = games.running()
    return agent.run(goal, running[0] if running else None, use_gpu(), request=request, done=finished)


def _summary(i: int, steps: list[str], message: str) -> str:
    done = f"Did {i} of {len(steps)} steps. " if i else ""
    return f"{done}Step {i + 1} (\"{steps[i]}\") failed: {message}"
