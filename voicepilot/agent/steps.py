"""Plan once, then let code do the work: the v7 task runner.

  1. plan     one constrained model call turns the request into typed steps [{tool, args}, ...]. The JSON
              schema lists every tool with its own arguments, so a call can't be malformed or invented.
  2. run      code runs the steps in order. It resolves game names, asks before sensitive actions, retries
              a brief failure once, and reads the result. No model call happens between steps.
  3. replan   the model is asked again only when it has to be: it planned to look something up first
              (decide_next), a step failed, or the screen shows the request isn't done.
  4. reply    sentences come from the steps' own results (say.py). The model words only answers to questions.

A small model is good at step 1 and poor at steering a long loop, so this keeps it to step 1. Steps are
rows in the task store, so an approval or a restart continues where it stopped.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import re
import time

from voicepilot import memory
from voicepilot.agent import context, model, say, scenes, schemas, state, store
from voicepilot.agent import engine as E
from voicepilot.agent import tools as registry
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")

MAX_ROUNDS = 5       # model planning calls per task
MAX_REPAIRS = 2      # of those, how many may follow a failure
MAX_STEPS = 8        # steps per plan
MAX_ACTIONS = 20
RETRY_WAIT_S = 1.0

# Tools that act on what is on screen: the next step depends on them, and "done" is checked on screen.
SCREEN = {"ui_click", "ui_type", "ui_key", "ui_scroll", "web_click", "web_type", "screen_task", "game_menu"}
# "read" tools that still do what was asked when it was "open ...": they are the action, not a look-up.
OPENS = SCREEN | {"steam_page", "steam_store", "mail_open", "calendar_open"}
SHOWS = {"mail_open", "calendar_open", "steam_store"}  # opening these also returns what they show
LONG_TEXT = {"text", "body", "details", "message"}  # arguments that may hold more than a line
# A short value: no braces or quotes, so a small model can't run the JSON around it into it ("}}]}").
SHORT_TEXT = r'^[^{}\]"\\\x00-\x1F][^{}"\\\x00-\x1F]{0,159}$'
LOOKS = {"ui_look", "web_look", "web_read"}

PROMPT = """You are the planner of Rory, a voice assistant that operates a Linux gaming PC (Steam, games, the KDE
desktop or Game Mode, a browser). Turn the user's request into the steps that do it. Reply with JSON:
"parts" = the separate things the user asked for, in their words; "steps" = tool calls in the right order.

Tools:
{tools}
- decide_next(then): stop here and plan again once the results above are known. Use it right after a look-up
  whose result you need ("find out which game X plays and start it").
- answer(text): reply without any tool: small talk, or when no tool can do it (say so plainly).
- ask_user(question): only when a detail you cannot do without is missing.

Rules:
- One step for each thing asked, in the order said. Every part needs a step. Add nothing that was not asked for.
- Use names, numbers and words exactly as the user said them, even if they look misspelled: the tools match them.
  Never replace a game, person or app with another one, even when it isn't in the list of installed games.
- Pick the tool that does it directly. When none does, use screen_task: it looks at the screen and works it out with mouse and
  keyboard. Never answer that something can't be done on this PC without having tried that.
- What is on the screen, what it says or shows: ui_look with the question.
- "it", "that game" and similar mean what the state below shows (the running game, the open page).
- A game is running and the user does not say Steam: "settings", "menu" and "controls" mean that game's own.
- With a web page open, "go to Sport" means the link Sport on that page (a click), unless it names a website.
- A question needs the tool that reads the answer, never one that changes something.
- Leave out optional arguments the user did not give.

Examples:
"lower the volume a little and open Firefox" ->
{{"parts":["lower the volume a little","open Firefox"],"steps":[{{"tool":"audio_volume","args":{{"change":"down"}}}},{{"tool":"app_open","args":{{"name":"Firefox"}}}}]}}
"1440p and 120 hertz please" ->
{{"parts":["1440p and 120 hertz"],"steps":[{{"tool":"display_set","args":{{"resolution":"1440p","refresh":120}}}}]}}
"see what Robin is playing and tell them it looks fun" ->
{{"parts":["see what Robin is playing","tell them it looks fun"],"steps":[{{"tool":"steam_friends","args":{{}}}},{{"tool":"decide_next","args":{{"then":"message Robin about the game"}}}}]}}
"click on Skip and then Continue" ->
{{"parts":["click Skip","click Continue"],"steps":[{{"tool":"ui_click","args":{{"target":"Skip"}}}},{{"tool":"ui_click","args":{{"target":"Continue"}}}}]}}
"is HDR on" ->
{{"parts":["is HDR on"],"steps":[{{"tool":"display_state","args":{{}}}}]}}"""

ANSWER = """You are Rory, a voice assistant on a gaming PC. Answer the user's question from the results below, in one or two
short spoken sentences. Use only facts from the results. If they don't contain the answer, say you couldn't find it.
Write numbers as digits (50%, 120 Hz), not as words. No lists, no tool names, no JSON inside the reply."""

CONTROL = {
    "decide_next": ({"then": {"type": "string"}}, ["then"]),
    "answer": ({"text": {"type": "string"}}, ["text"]),
    "ask_user": ({"question": {"type": "string"}}, ["question"]),
}


# ---- what the model is shown --------------------------------------------------------------

def signature(t) -> str:
    """One compact line per tool: name(arg, optional?: a|b) - what it does."""
    args = []
    for name, spec in (t.params or {}).items():
        text = name + ("" if name in (t.required or []) else "?")
        if spec.get("enum"):
            text += ": " + "|".join(str(v) for v in spec["enum"] if v != "")
        elif spec.get("type") in ("integer", "number", "boolean"):
            text += ": " + {"integer": "number", "boolean": "true|false"}.get(spec["type"], spec["type"])
        args.append(text)
    first = re.split(r"(?<!e\.g)(?<!i\.e)\.\s", re.sub(r"\s+", " ", t.description or "").strip(), maxsplit=2)
    return f"- {t.name}({', '.join(args)}): {'. '.join(first[:2])[:230].rstrip('.')}"


def _step_schema(name: str, params: dict, required: list) -> dict:
    props = {}
    for key, spec in (params or {}).items():
        spec = schemas.argument(spec)
        if isinstance(spec.get("enum"), list):
            spec["enum"] = [v for v in spec["enum"] if v != ""] or spec["enum"]
        spec = spec or {"type": "string"}
        if spec.get("type") == "string" and "enum" not in spec and key not in LONG_TEXT:
            spec["pattern"] = SHORT_TEXT
        props[key] = spec
    return {"type": "object", "properties": {
        "tool": {"type": "string", "enum": [name]},
        "args": {"type": "object", "properties": props, "required": list(required or []),
                 "additionalProperties": False}},
        "required": ["tool", "args"], "additionalProperties": False}


def schema(tools: list, controls=tuple(CONTROL)) -> dict:
    variants = []
    for t in tools:
        try:
            variants.append(_step_schema(t.name, t.params, t.required))
        except Exception:  # noqa: BLE001 - one malformed tool is left out; the others still plan
            log.exception("planner: %s left out, its arguments can't be described", t.name)
    variants += [_step_schema(n, *CONTROL[n]) for n in controls]
    return {"type": "object", "properties": {
        "parts": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_STEPS},
        "steps": {"type": "array", "items": {"anyOf": variants}, "minItems": 1, "maxItems": MAX_STEPS}},
        "required": ["parts", "steps"], "additionalProperties": False}


def allowed_tools(request: str, found: dict, task_id: int) -> list:
    """Every capability this request may use. What it may not use is left out of the schema, not just the prompt.

    Words can't tell which tool fits ("ditch Cuphead" closes it), so only tools that must be asked for outright
    are held back by wording. Which game is meant is checked on the planned step instead (_unasked_game)."""
    from voicepilot import capabilities
    from voicepilot.agent import conversation

    tools = capabilities.for_groups(list(capabilities.GROUPS))
    if conversation.about_rory(request):
        return [t for t in tools if t.permission == "read" and t.domain == "assistant"]
    if context.is_teaching(request):
        return [t for t in tools if t.name.startswith("memory_") or t.permission == "read" and t.name not in OPENS]
    off = {t.name for t in tools if t.name.startswith("memory_save")}
    off |= {n for n, asked in _ONLY_IF_ASKED.items() if not asked.search(request)}
    off |= set(E.forbidden_by_memory(found, tools))
    tools = _only_asked_choices(request, [t for t in tools if t.name not in off])
    if E._only_inspects(request, tools):
        tools = [r for r in (t.read_only() for t in tools) if r is not None]
    return _narrow_services(request, tools)


def _only_asked_choices(request: str, tools: list) -> list:
    """steam_client next to "open the Steam library" draws a small model to the wrong tool, round after round.
    Its actions that the request doesn't ask for are not offered; with none left, neither is the tool."""
    out = []
    for t in tools:
        if t.name == "steam_client":
            for action in t.params["action"]["enum"]:
                if _unasked_choice(t.name, {"action": action}, request):
                    t = _without_action(t, action)
            if not t.params["action"]["enum"]:
                continue
        out.append(t)
    return out


MAX_SERVICE_TOOLS = 8


def _narrow_services(request: str, tools: list) -> list:
    """A connected service can bring dozens of tools: offer only the few that fit the request."""
    for domain in ("services", "plugins"):
        svc = [t for t in tools if t.domain == domain]
        if len(svc) <= MAX_SERVICE_TOOLS:
            continue
        keep = {id(t) for t in context.best_match(request, svc, MAX_SERVICE_TOOLS)}
        reads = [t for t in svc if t.permission == "read" and id(t) not in keep]
        keep |= {id(t) for t in reads[:max(0, MAX_SERVICE_TOOLS - len(keep))]}  # fill up with look-ups, never with changes
        tools = [t for t in tools if t.domain != domain or id(t) in keep]
    return tools


_ONLY_IF_ASKED = {
    "power": re.compile(r"\b(restart|reboot|shut|shut ?down|power|turn (it |everything |the (pc|computer|machine) )?off|sleep|suspend|"
                        r"good ?night|switch off)\b", re.I),
    "steam_install": re.compile(r"\b(install|download|reinstall|get)\b", re.I),
    "steam_launch_options": re.compile(r"\b(options?|arguments?|args|parameters?|flags?|command)\b|(^|\s)-\w|%command%", re.I),
    "steam_proton": re.compile(r"\b(proton|compat\w*|wine|ge|version|native|linux)\b", re.I),
    "session_mode": re.compile(r"\b(mode|desktop|session|big picture)\b", re.I),
    "steam_uninstall": re.compile(r"\b(uninstall|remove|delete|get rid|free up)\b", re.I),
    "undo": re.compile(r"\b(undo|un-do|revert|reverse|restore|put (it|that|them|everything|things) back|(change|turn|switch|set|take) "
                       r"(it|that|them) back|go back|back to (how|what|the way)|as it was|like before)\b", re.I),
    "mail_send": re.compile(r"\b(send|sent|shoot|fire off|reply|respond)\b", re.I),  # "write an email" is a draft
}
# Tools that act on the game they name.
ON_GAME = {"game_launch", "game_close", "steam_uninstall", "steam_install", "steam_proton", "steam_launch_options",
           "game_library"}
# Tools that take the wish in words: with a single step, the user's own words lose nothing.
IN_WORDS = {"steam_setting": "change", "game_rebind": "goal", "screen_task": "goal"}


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2 and w not in ("the", "and", "game")}


# Choices with side effects that a planner must not slip in for something else.
_CHOICE_ASKED = {
    ("steam_client", "go_offline"): re.compile(r"\boff ?line\b", re.I),
    ("steam_client", "go_online"): re.compile(r"\b(on ?line|offline mode|reconnect)\b", re.I),
    ("steam_client", "check_updates"): re.compile(r"\b(updat\w*|upgrad\w*|up to date|version|latest|newest)\b", re.I),
    ("steam_client", "restart_steam"): re.compile(r"\b(re-?start|re-?open|re-?launch|reboot)\b", re.I),
    ("steam_client", "open_big_picture"): re.compile(r"\b(big ?picture|controller mode|tv mode|full ?screen)\b", re.I),
    ("steam_client", "exit_big_picture"): re.compile(r"\b(big ?picture|controller mode|tv mode|full ?screen)\b", re.I),
    ("steam_client", "quick_access_menu"): re.compile(r"\b(menu|quick ?access|qam)\b", re.I),
    ("steam_client", "steam_menu"): re.compile(r"\b(menu|steam button)\b", re.I),
    ("steam_download", "remove"): re.compile(r"\b(remove|cancel|delete|clear|drop|stop)\b", re.I),
    ("scene", "save"): re.compile(r"\b(save|store|make|create|new|add|set ?up|remember|keep|call|name)\b", re.I),
    ("scene", "delete"): re.compile(r"\b(delete|remove|forget|get rid|erase|drop)\b", re.I),
    ("bluetooth", "pair"): re.compile(r"\b(pair|add|set ?up|new)\b", re.I),
    ("note", "delete"): re.compile(r"\b(delete|remove|trash|throw|get rid|erase|clear)\b", re.I),
    # "add milk to my shopping note" is not a new note
    ("note", "create"): re.compile(r"^(?!.*\b(add|append|put|jot|write)\b.+\b(to|in|into|on|onto)\b(?!.*\bnew\b).+\b(note|list)\b)",
                                   re.I | re.S),
    ("game_menu", "open"): re.compile(r"\b(menu|pause|settings?|options?|controls?|bindings?|inventory|map|quit|exit|leave|"
                                      r"save|load|graphics|sound|audio|resume|continue|screen)\b", re.I),
}
# Where another action of the same tool is the right one; otherwise the whole tool is left out of the next plan.
_OTHER_ACTION = {"note"}


_STEAM_PAGE = re.compile(r"\b(library|store|downloads?|friends?|news|achievements|wishlist|workshop|community|market|"
                         r"profile|screenshots|settings|page)\b", re.I)


_JUST_OPEN = re.compile(r"^\W*(please |can you |could you )*(open|show|go to|bring up)\b[\w' ]*\bsettings( page)?( (of|in) steam)?"
                        r"( please| for me)?\W*$", re.I)
_ONLINE = re.compile(r"\b(online|on the (web|internet)|google)\b", re.I)
_AT_CURSOR = re.compile(r"\bcursor\b", re.I)


def _unasked_choice(name: str, args: dict, request: str) -> bool:
    if name in ("window_focus", "app_open") and str(args.get("name") or "").strip().lower() == "steam":
        return bool(_STEAM_PAGE.search(request))  # a page was asked for, not just the window
    if name == "steam_setting":  # "open steam settings" is a page
        return bool(_JUST_OPEN.search(request))
    if name == "steam_store":
        return bool(_ONLINE.search(request)) and not re.search(r"\b(store|price|cost|steam|buy)\b", request, re.I)
    if name == "note" and args.get("action") == "create" and _AT_CURSOR.search(request):
        return True
    asked = _CHOICE_ASKED.get((name, str(args.get("action") or "")))
    return asked is not None and not asked.search(request)


_OPEN = re.compile(r"\b(open|start|launch|run|bring up|fire up)\b", re.I)


def _opened_for_sound(steps: list, request: str) -> list:
    """"Play Discord on my headset" moves its sound; opening Discord as well was not asked for."""
    if _OPEN.search(request):
        return []
    routed = {str(a.get("app") or "").strip().lower() for n, a in steps if n == "audio_output"} - {""}
    return [s for s in steps if s[0] == "app_open" and str(s[1].get("name") or "").strip().lower() in routed]


def _without_action(t, action: str):
    """The same tool, minus one action."""
    spec = t.params["action"]
    return dataclasses.replace(t, params={**t.params, "action": {**spec, "enum": [a for a in spec["enum"] if a != action]}})


# The verbs a new part of a request starts with. Only used to notice that a plan may have skipped one.
_PART = re.compile(r"(?:\s*(?:,|;|\band\b|\bthen\b|\bafter that\b))+\s*(?=(?:also |please )*(?:open|close|quit|exit|start|launch|"
                   r"play|pause|resume|stop|set|turn|mute|unmute|lower|raise|connect|disconnect|switch|show|hide|send|message|"
                   r"tell|text|remind|save|add|delete|remove|download|install|uninstall|update|check|find|look|go|click|type|"
                   r"press|take|make|put|use|wake|give|bring|pin|let|move|change|enable|disable|restart|search|read|write|create|minimi[sz]e|focus)\b)", re.I)


def _parts_of(request: str) -> list[str]:
    said, *message = re.split(r"\b(?:saying|that says?|which says)\b", request, maxsplit=1, flags=re.I)
    parts = [p.strip(" ,.;") for p in _PART.split(said) if p.strip(" ,.;")]
    after = _AFTER_TEXT.search(message[0]) if message else None  # "... saying bring potions and show it on screen"
    return parts + ([after.group(1).strip(" ,.;")] if after else [])


_AFTER_TEXT = re.compile(r"\b(?:and|then)(?: then)? ((?:show|put|send|open|close|pin|read|delete) (?:it|them|this|that)\b.*)$", re.I | re.S)


def _unasked_game(name: str, args: dict, said: str) -> bool:
    """The planner named a game that neither the user, the results nor the state mentions."""
    game = str(args.get("game") or "")
    if name not in ON_GAME or not _words(game):
        return False
    return not (_words(game) & _words(said) or re.sub(r"\W", "", game).lower() in re.sub(r"\W", "", said).lower())


# An argument the planner could not know yet ("[from the email]"), and JSON that ran into a value.
_BLANK = re.compile(r"^\s*[\[<{(].*[\])}>]\s*$|[\[<{][^\])}>]*\b(from|date|time|name|title|insert|tbd|here)\b[^\])}>]*[\])}>]|\b(to be (filled|determined|added)|placeholder|based on (the )?(email|result|look)|"
                    r"(result|output|content) (of|from) (the )?(step|previous|above|email))\b", re.I | re.S)
_SPILL = re.compile(r"[\"'}\]]*\}\s*\]|\*\*Note\*\*|\"(tool|args|steps)\"\s*:")


def _unknown_yet(args: dict) -> bool:
    return any(isinstance(v, str) and _BLANK.search(v) for v in args.values())


_SAID = re.compile(r"\b(saying|says?|that i'?m|that i am|telling)\b", re.I)


def _written_too_early(step: tuple, before: list, request: str) -> bool:
    """A note or message planned together with the look-up it is about: its text can only be a guess."""
    if _SAID.search(request) or not any(step[1].get(k) for k in (*LONG_TEXT, "title")):
        return False
    t = registry.get(before[-1][0])
    return bool(t) and before[-1][0] not in CONTROL and (t.only_reads(before[-1][1]) and before[-1][0] != "steam_page")


def _spilled(args: dict) -> bool:
    return any(isinstance(v, str) and _SPILL.search(v) for v in args.values())


_LEVEL = re.compile(r"\b(?:up|down|volume|sound|louder|quieter|lower|raise)\b[^,;.]{0,25}?\bto (\d{1,3})\b(?! *(?:hz|hertz|fps))", re.I)


def _prompt(tools: list) -> str:
    return PROMPT.format(tools="\n".join(signature(t) for t in tools))


def _clean(args) -> dict:
    return {k: v for k, v in (args or {}).items() if v is not None} if isinstance(args, dict) else {}


def _as_said(name: str, args: dict, request: str) -> dict:
    """What the user said wins over what a small model made of it: "40 frames per second" must not become a limit
    of 1, and "the browser" is whichever one is installed, not Firefox."""
    if name == "display_tune" and args.get("setting") != "hdr":
        said, planned = re.findall(r"\d+", request), re.findall(r"\d+", str(args.get("value") or ""))
        if len(said) == 1 and planned and planned != said:
            return {**args, "value": said[0]}
    if name == "power" and args.get("action") in ("sleep", "restart", "shutdown") and not args.get("when"):
        from voicepilot.core import watchers

        later = watchers.said_when(request)
        return {**args, "when": later} if later else args
    if name == "bluetooth" and args.get("action") == "pair" and not args.get("device"):
        return {**args, "action": "scan"}  # nothing to ask a yes for yet
    if name == "app_open" and re.search(r"\b(the|my|a) (web )?browser\b", request, re.I) \
            and str(args.get("name") or "").lower() not in request.lower():
        return {**args, "name": "browser"}
    return args


def plan(request: str, tools: list, background: str, results: list[str], problem: str = "",
         controls=tuple(CONTROL)) -> dict:
    """One planning call. Returns {"parts": [...], "steps": [(tool, args), ...]}."""
    user = background
    if results:
        user += "Done so far:\n" + "\n".join(results[-8:]) + "\n"
    if problem:
        user += problem + "\n"
    user += f"Request: {request}"
    names = {t.name for t in tools} | set(controls)
    unknown: list[str] = []
    data = _plan_in_cloud(tools, controls, user)
    if data is None:  # the schema that holds every tool is for local models only
        data = model.json_call([{"role": "system", "content": _prompt(tools)}, {"role": "user", "content": user}],
                               schema(tools, controls), num_predict=600, local=True)
    steps = []
    for item in data.get("steps") or []:
        if not isinstance(item, dict) or item.get("tool") not in names:
            unknown.append(str(item.get("tool") if isinstance(item, dict) else item)[:40])
            continue
        step = (item["tool"], _clean(item.get("args")))
        if _spilled(step[1]):
            log.info("planner: dropped a garbled step %s", E._compact(item, 200))
            return {"parts": [], "steps": steps, "garbled": item["tool"]}
        if steps and step[0] not in CONTROL and (_unknown_yet(step[1]) or _written_too_early(step, steps, request)):
            steps.append(("decide_next", {"then": request}))  # it needs an earlier step's result first
            break
        if step[0] == "audio_volume" and step[1].get("change") and step[1].get("percent") is None:
            level = _LEVEL.search(request)  # "turn it down to 30" is a level, not a nudge
            if level:
                step = (step[0], {**{k: v for k, v in step[1].items() if k != "change"}, "percent": int(level.group(1))})
        step = (step[0], _as_said(*step, request))
        if not steps or steps[-1] != step:  # the same step twice in a row is a stutter
            steps.append(step)
    return {"parts": [str(p).strip() for p in data.get("parts") or [] if str(p).strip()], "steps": steps[:MAX_STEPS],
            "unknown": unknown}


def _plan_in_cloud(tools: list, controls: tuple, user: str) -> dict | None:
    """Cloud models plan with their own tool calls: several calls in one turn are the steps, in order. One schema
    holding every tool, which keeps a small local model on the rails, is more than their APIs accept.
    None = no cloud model is in use (or it failed and the local one may take over)."""
    from voicepilot import cloud

    if not cloud.active():
        return None
    specs = [{"name": t.name, "description": t.description, "parameters": {
        "type": "object", "properties": t.params or {}, "required": t.required or []}} for t in tools]
    what = {"decide_next": "Stop here and plan again once the results of the calls before this one are known.",
            "answer": "Reply without doing anything.", "ask_user": "Ask for a detail you cannot do without."}
    specs += [{"name": n, "description": what[n], "parameters": {
        "type": "object", "properties": CONTROL[n][0], "required": CONTROL[n][1]}} for n in controls]
    rules = PROMPT[PROMPT.index("Rules:"):PROMPT.index("Examples:")]
    system = ("You are the planner of Rory, a voice assistant that operates a Linux gaming PC (Steam, games, the KDE desktop "
              "or Game Mode, a browser). Turn the user's request into tool calls. Make all the calls it needs in one turn, "
              "in the right order; they run one after the other. When a later call needs what an earlier one finds, end "
              "with decide_next. Don't write any text.\n" + rules)
    try:
        out = cloud.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], specs, num_predict=1500)
    except cloud.CloudError as error:
        if not cloud.fallback_local():
            raise
        log.warning("cloud planner failed, using the local model: %s", error)
        return None
    steps = [{"tool": c["name"], "args": c["arguments"]} for c in out["tool_calls"]]
    if not steps and out["content"] and "answer" in controls:
        steps = [{"tool": "answer", "args": {"text": out["content"]}}]
    return {"parts": [], "steps": steps}


# ---- running ------------------------------------------------------------------------------

_BRIEF = re.compile(r"\b(tim(ed|e) ?out|did not (respond|answer)|didn'?t (respond|answer)|not (available|ready|reachable) "
                    r"(right now|yet)|try again|busy|temporar|connection|not connected|isn'?t there yet|in time)\b", re.I)


def brief(result: dict) -> bool:
    """A failure worth one more try as it is: a hiccup, not a "no"."""
    if result.get("unsupported") or result.get("status") == "unsupported" and not result.get("retryable"):
        return False
    if "retryable" in result:
        return bool(result["retryable"])
    return bool(_BRIEF.search(say.why(result)))


def final(result: dict) -> bool:
    """A failure no other tool should try to get around: the user said no, or the thing doesn't exist."""
    text = json.dumps(result, default=str)
    return bool(re.search(r"the user declined|in your library|no game chosen|you said it wasn|not allowed", text))


def _ok(result: dict, t) -> bool:
    if not result.get("ok") or result.get("verified") is False:
        return False
    return not (t.name in SCREEN and result.get("changed") is False)


class Run:
    """One task being carried out."""

    def __init__(self, request: str, task_id: int, token, progress):
        self.request, self.id, self.token, self.progress = request, task_id, token, progress
        self.results: list[str] = []            # one line per finished step, for the planner and the answer
        self.outcomes: list[dict] = []          # {"tool", "args", "result", "ok"} in order
        self.actions = 0
        self.rounds = 0
        self.repairs = 0
        self.tried: dict[str, str] = {}
        self.reply = ""
        self.parts: list[str] = []
        self.counted = False                    # the parts of the request were compared with what was done
        self.dropped = False                    # a planned step was turned down and nothing took its place
        self.lost = False                       # the planner named tools that don't exist and planned nothing else
        self.on_screen = False                  # what no tool could do was handed to the screen agent

    # ---- steps as rows
    def add(self, steps: list) -> None:
        store.execute("DELETE FROM steps WHERE task_id=? AND status='pending'", self.id)
        last = store.row("SELECT MAX(idx) AS i FROM steps WHERE task_id=?", self.id)
        idx = -1 if not last or last["i"] is None else last["i"]
        for name, args in steps:
            idx += 1
            t = registry.get(name)
            store.execute("INSERT INTO steps (task_id, idx, goal, status, tool, args) VALUES (?,?,?,?,?,?)", self.id,
                          idx, E._doing(t, args) if t else str(next(iter(args.values()), name)), "pending", name,
                          store.dumps(args))
        E._set_task(self.id, plan=[s["goal"] for s in E._steps(self.id)])

    def pending(self) -> dict | None:
        return next((s for s in E._steps(self.id) if s["status"] in ("pending", "running", "waiting_user")), None)

    def drop_pending(self) -> None:
        store.execute("UPDATE steps SET status='skipped' WHERE task_id=? AND status='pending'", self.id)

    def close(self, step: dict, ok: bool, note: str, result=None) -> None:
        E._set_step(step["id"], status="done" if ok else "failed", note=note[:300], ended=store.now(),
                    result=result if result is not None else None,
                    verified=None if not isinstance(result, dict) or result.get("verified") is None
                    else int(bool(result["verified"])))

    def restore(self) -> None:
        """After an approval or a restart: what the finished steps found."""
        for s in E._steps(self.id):
            if s["status"] in ("done", "failed") and s.get("tool") and s["tool"] not in CONTROL:
                result, args = store.loads(s["result"], None), store.loads(s["args"], {})
                if isinstance(result, dict):
                    self.record(s["tool"], args, result, s["status"] == "done")

    def record(self, name: str, args: dict, result: dict, ok: bool) -> None:
        self.outcomes.append({"tool": name, "args": args, "result": result, "ok": ok})
        size = 1500 if registry.get(name) and registry.get(name).only_reads(args) else 300
        self.results.append(f"{'ok' if ok else 'FAILED'}: {name}({E._compact(args, 160)}) -> {E._compact(result, size)}")

    # ---- one tool step
    def tool(self, step: dict, t, args: dict) -> dict:
        self.actions += 1
        result = E._run_tool(self.id, step, t, args, self.token, self.progress, self.tried)
        ok = _ok(result, t)
        if not ok and not t.needs_approval(args) and brief(result):
            log.info("task %d: %s had a brief failure (%s): once more", self.id, t.name, say.why(result))
            self.token.check()
            time.sleep(RETRY_WAIT_S)
            self.tried.clear()
            result = E._run_tool(self.id, step, t, args, self.token, self.progress, self.tried)
            ok = _ok(result, t)
        state.forget()
        game = self.resolved_game(step["idx"], t.name)
        if game:
            args = dict(args, game=game)  # the reply names the game that was really used
        self.close(step, ok, f"{t.name}({E._compact(args, 120)}) -> {E._compact(result, 160)}", result)
        self.record(t.name, args, result, ok)
        return result

    def resolved_game(self, idx: int, name: str) -> str:
        row = store.row("SELECT data FROM events WHERE task_id=? AND kind='tool' ORDER BY id DESC LIMIT 1", self.id)
        data = store.loads(row["data"], {}) if row else {}
        return str((data.get("args") or {}).get("game") or "") if data.get("step") == idx and data.get("tool") == name else ""


_START = re.compile(r"\b(?:open|launch|start|play|run|fire up|boot(?: up)?|load(?: up)?)\s+(?:up\s+)?(.{3,40}?)"
                    r"(?=$|[.,!?]|\s+(?:and|then|for me|please)\b)", re.I)


def _sounds_like(request: str) -> str:
    """Speech recognition writes game names as ordinary words ("that lock"). Matching sounds is code's job."""
    from voicepilot.skills import games

    notes = []
    for said in _START.findall(request):
        try:
            found = games.resolve(said)
        except Exception:  # noqa: BLE001 - only a hint
            continue
        if found["status"] == "likely":
            notes.append(f'"{said}" sounds like the installed game {found["game"]["name"]}.')
    return (" ".join(notes) + " If that is what was meant, use game_launch with the words the user said.\n") if notes else ""


def _environment(request: str) -> tuple[dict, dict, str]:
    env = context.environment()
    snap = state.snapshot()
    facts = E._compact({k: env.get(k) for k in ("active_game", "games", "apps") if env.get(k)}, 1500)
    text = f"{E._conversation()}State: {json.dumps(snap, default=str)}\nFacts (installed games and more): {facts}\n{_sounds_like(request)}"
    return env, snap, text



def run(request: str, source: str, token, progress=None, task_id: int | None = None) -> tuple[bool, str]:
    resumed = task_id is not None
    task_id = task_id or E.create(request, source)
    if not resumed and E.asks_to_spend(request):
        reply = "I don't buy things or spend money for you. I can open the store page so you can buy it yourself."
        E._set_task(task_id, status="failed", result=reply, finished=store.now())
        return False, reply
    if progress is not None:
        progress.stage("thinking", "Working it out")
    registry.load()
    env, snap, background = _environment(request)
    model.choose(snap)
    found = memory.retrieve(request, E._scopes(request, env, []))
    remembered = E._memory_text(found)
    if remembered != "(nothing relevant)":
        background += f"What the user told Rory before:\n{remembered}\n"
    saved = [s["name"] for s in scenes.every()]
    if saved:
        background += f"Saved scenes: {', '.join(saved[:20])}\n"
    tools = allowed_tools(request, found, task_id)
    by_name = {t.name: t for t in tools}
    E._set_task(task_id, status="running", environment=env, memories=found, pid=os.getpid())
    job = Run(request, task_id, token, progress)
    if resumed:
        job.restore()
    try:
        ok, reply = _carry_out(job, tools, by_name, background)
    except E.NeedsUser as asked:
        return True, asked.question
    except Cancelled:
        E._set_task(task_id, status="cancelled", finished=store.now())
        raise
    if any(o["result"].get("secret") for o in job.outcomes):
        E.forget_words(task_id)
        E._set_task(task_id, status="failed", result=reply, finished=store.now())
        return False, reply
    groups = list(dict.fromkeys(by_name[o["tool"]].domain for o in job.outcomes if o["tool"] in by_name))
    E._set_task(task_id, status="done" if ok else "failed", result=reply, finished=store.now(),
                domain=",".join(groups))
    try:
        E._learn(task_id, request, env, groups or [""], E._steps(task_id), job.results, ok)
    except Exception:  # noqa: BLE001 - learning never breaks a reply
        log.exception("learn failed")
    return ok, reply


def _carry_out(job: Run, tools: list, by_name: dict, background: str) -> tuple[bool, str]:
    problem = ""
    parts: list[str] = []
    checked = False
    controls = tuple(CONTROL)
    # what may name a game besides the request: a misheard name, the running game, earlier turns
    spoken = background.split("Facts (installed games and more):")[0] + " " + _sounds_like(job.request)
    garbled = 0
    refused: set[str] = set()
    no_new_note = False
    unsure: list[str] = []
    single = False
    rest = ""  # the parts of the request that still have to be planned, in the user's words
    while True:
        job.token.check()
        step = job.pending()
        if step is None:
            if job.rounds >= MAX_ROUNDS or job.actions >= MAX_ACTIONS:
                if _try_on_screen(job, by_name):
                    continue
                break
            if job.rounds or job.outcomes:
                if not problem and not rest:
                    problem = _still_open(job, parts)
                if not problem and not rest:
                    unsure += _uncounted(job)
                    if unsure:
                        rest, single = unsure.pop(0), True
                if not problem and not rest and not checked and any(o["tool"] in SCREEN and o["ok"] for o in job.outcomes):
                    checked = True
                    problem = _screen_says(job)
                if not problem and not rest:
                    if _try_on_screen(job, by_name):
                        continue
                    break
            if job.progress is not None:
                job.progress.stage("thinking", "Planning" if not job.rounds else "Planning the next step")
            job.rounds += 1
            # A small model repeats its plan when it is only told not to, so what must not come again is left
            # out of the schema: look-ups that are done, and a tool that was just turned down.
            known = {o["tool"] for o in job.outcomes if o["ok"] and _is_read(o)} - LOOKS - {t.name for t in tools if t.reads}
            # A tool that turned out not to be there (service signed out, app gone) makes room for the others.
            gone = {o["tool"] for o in job.outcomes if not o["ok"] and _GONE.search(say.why(o["result"]) or "")}
            offered = [t for t in tools if t.name not in known | refused | gone]
            offered = [_without_action(t, "create") if t.name == "note" and no_new_note else t for t in offered]
            made = plan(rest or job.request, offered, background, job.results, problem, controls)
            problem = rest = ""
            if single:  # a part that may have been skipped: a tool that already ran has covered it
                single = False
                ran = {(o["tool"], o["args"].get("action")) for o in job.outcomes}
                made["steps"] = [s for s in made["steps"] if s[0] not in CONTROL and (s[0], s[1].get("action")) not in ran]
                if not made["steps"] or made.get("garbled"):
                    continue
                unsure = []
            if made.get("garbled") and not made["steps"] and garbled < 2:
                garbled += 1
                problem = f"Your last plan had a broken value for {made['garbled']}. Give each argument a short, plain value."
                continue
            job.lost = bool(made.get("unknown") or job.lost) and not made["steps"]  # no clicking around on such a plan
            if made.get("unknown") and not made["steps"]:
                if garbled < 2:
                    garbled += 1
                    problem = f"There is no tool called {made['unknown'][0]}. Use only the tools listed."
                    continue
            parts = parts or made["parts"]
            asked = _parts_of(job.request)  # the model's own list counts only when there clearly are several
            job.parts = max(parts, asked, key=len) if len(asked) > 1 else asked
            steps = _without_repeats(job, made["steps"])
            said = " ".join([job.request, *job.results, spoken])
            wrong = [s for s in steps if _unasked_game(*s, said)] + _opened_for_sound(steps, job.request)
            odd = [s for s in steps if _unasked_choice(*s, job.request)]
            if wrong or odd:
                log.info("task %d: dropped steps nobody asked for: %s", job.id, wrong + odd)
                steps = [s for s in steps if s not in wrong + odd]
            job.dropped = bool(odd) or job.dropped and all(n in CONTROL for n, _a in steps)
            if odd and garbled < 2:  # the part it was meant for is still open: plan again, without running half
                garbled += 1
                refused |= {odd[0][0]} - _OTHER_ACTION  # for the whole task, or two wrong tools take turns
                split = _before_and_after(made, odd[0])
                if split:  # do what comes before it, then plan the rest by itself: a smaller question
                    steps, rest = split
                    job.dropped = False
                    job.add(_without_repeats(job, steps))
                    continue
                no_new_note = no_new_note or odd[0][0] == "note" and odd[0][1].get("action") == "create"
                problem = (f"Your last plan used {odd[0][0]}({E._compact(odd[0][1], 80)}), which is not what the user "
                           "asked for. Use the tool made for each part.")
                continue
            if len(steps) == 1 and steps[0][0] in IN_WORDS and job.rounds == 1:
                steps = [(steps[0][0], {**steps[0][1], IN_WORDS[steps[0][0]]: job.request})]
            E._event(job.id, "plan", {"round": job.rounds, "parts": made["parts"], "steps": steps})
            log.info("task %d plan %d: %s", job.id, job.rounds, E._compact(steps, 400))
            if not steps:
                if _try_on_screen(job, by_name):
                    continue
                break
            steps, own = scenes.expand(steps)
            if own:  # a scene brings its own tools; noted with the task, so a yes given later still finds them
                E._event(job.id, "scene", {"tools": own})
            job.add(steps)
            continue
        name, args = step["tool"], store.loads(step["args"], {}) or {}
        E._set_step(step["id"], status="running", started=store.now())
        if name == "answer" and _gave_up_early(job, by_name) and "answer" in controls:
            job.close(step, False, "nothing was done yet")
            job.drop_pending()
            controls = ("ask_user",)  # the next plan has to act
            problem = "The look-ups are done and their results are above. Plan the step that does what was asked."
            continue
        if name == "answer":
            job.close(step, True, str(args.get("text") or ""))
            job.reply = str(args.get("text") or "").strip()
            continue
        if name == "decide_next":
            job.close(step, True, "looked first")
            job.drop_pending()
            controls = ("ask_user",) if _gave_up_early(job, by_name) else ("answer", "ask_user")
            problem = f"The look-up is done. Now plan what is left: {args.get('then') or job.request}. Use the results above."
            background_state = state.snapshot()
            background = re.sub(r"State: .*\n", lambda _m: f"State: {json.dumps(background_state, default=str)}\n",
                                background, count=1)
            continue
        if name == "ask_user":
            said = E._wait_for_user(job.id, step["id"], "question", str(args.get("question") or ""), job.token,
                                    job.progress, key=f"ask:{step['idx']}")
            job.close(step, True, "answered")
            job.results.append(f"You asked: {args.get('question')} The user answered: "
                               f"{said.get('text') or ('yes' if said.get('yes') else 'no')}")
            job.drop_pending()
            problem = "The user answered your question. Plan the steps that are left; don't ask it again."
            continue
        t = by_name.get(name) or _from_scene(job.id, name)
        if t is None:
            job.close(step, False, "not available for this request")
            continue
        if job.progress is not None:
            job.progress.step(step["idx"] + 1, len(E._steps(job.id)), step["goal"])
        result = job.tool(step, t, args)
        if job.outcomes[-1]["ok"] or job.actions >= MAX_ACTIONS:
            continue
        if final(result):
            continue  # said no, or doesn't exist: the other parts still get done, nothing works around it
        if job.repairs >= MAX_REPAIRS:
            continue
        waiting = [s for s in E._steps(job.id) if s["status"] == "pending"]
        if name not in SCREEN and waiting:
            continue  # independent parts go on; the failure is looked at once, at the end
        job.repairs += 1
        job.drop_pending()
        problem = _repair(job)
    return _finish(job)


# Where a failed tool leaves something a person would now do by hand on the screen.
_BY_HAND = {"apps", "games", "steam", "screen", "web"}
_GONE = re.compile(r"\bnot available\b.{0,20}\b(on this pc|right now)\b|\bneeds sign-?in\b|\bnot connected\b", re.I)
_IN_A_MENU = re.compile(r"\b(menus?|settings?|options?|controls?|bindings?|graphics|resolution|quality|v-?sync|subtitles?|"
                        r"language|brightness|sensitivity|click|button|screen)\b", re.I)


def _try_on_screen(job: Run, by_name: dict) -> bool:
    """Before giving up: hand what is still open to the screen agent, which takes screenshots and uses mouse and keyboard.
    Once per task, and never around a no, an approval, or while a game is being played."""
    if job.on_screen or job.lost or "screen_task" not in by_name or job.dropped or job.actions >= MAX_ACTIONS \
            or not E._asks_for_change(job.request) or E._QUESTION.match(job.request):
        return False
    if any(final(o["result"]) for o in job.outcomes) or any(o["tool"] == "screen_task" for o in job.outcomes):
        return False
    if any(asked.search(job.request) for name, asked in _ONLY_IF_ASKED.items()
           if by_name.get(name) and by_name[name].permission == "sensitive"):
        return False
    failed = [o for o in job.outcomes if not o["ok"] and not _covered(job, o)]
    good = [o for o in job.outcomes if o["ok"] and not _is_read(o)]
    failed = [o for o in failed if not any(g["tool"] == o["tool"] for g in good)]
    for o in failed:
        t = by_name.get(o["tool"])
        if t is None or t.needs_approval(o["args"]):
            return False
        missing = o["result"].get("unsupported") or _GONE.search(say.why(o["result"]) or "")
        if t.domain not in _BY_HAND | ({"audio", "display", "system"} if missing else set()):
            return False
    if not failed and (good or job.reply and not _CANNOT.match(job.reply)):
        return False
    if state.snapshot().get("running_game") and not _IN_A_MENU.search(job.request):
        return False  # clicking around in a running game would be playing it
    goal = job.request
    if good:
        goal += " (already done, leave it: " + "; ".join(say.done(o["tool"], o["args"], o["result"]) for o in good)[:300] + ")"
    log.info("task %d: no tool did it, trying it on the screen: %s", job.id, goal[:200])
    job.on_screen, job.reply = True, ""
    job.add([("screen_task", {"goal": goal})])
    return True


def _from_scene(task_id: int, name: str):
    """The tool, when a scene that runs in this task uses it."""
    from voicepilot import capabilities

    used = store.rows("SELECT data FROM events WHERE task_id=? AND kind='scene'", task_id)
    return capabilities.CAPS.get(name) if any(name in store.loads(r["data"], {}).get("tools", []) for r in used) else None


def _before_and_after(made: dict, odd: tuple) -> tuple[list, str] | None:
    """The steps before a refused one, and the words of the parts from there on. Only if parts and steps line up."""
    parts, steps = made["parts"], made["steps"]
    at = steps.index(odd) if odd in steps else 0
    if at == 0 or len(parts) != len(steps) or any(n in CONTROL for n, _a in steps[:at]):
        return None
    return steps[:at], " and then ".join(parts[at:])


def _repair(job: Run) -> str:
    bad = [o for o in job.outcomes if not o["ok"] and not final(o["result"])]
    if not bad:
        return ""
    last = bad[-1]
    return (f"{last['tool']}({E._compact(last['args'], 120)}) failed: {say.why(last['result']) or 'nothing changed'}. "
            "Plan only what is still missing. Do it another way if a tool really offers one, with other arguments or "
            "another tool, or screen_task to do it on the screen; otherwise use answer to say in a few words that it didn't "
            "work and why. "
            "Never repeat what is done, and never do something the user did not ask for instead.")


def _still_open(job: Run, parts: list[str]) -> str:
    """Planned steps ran, but something was only looked up, or a failure was not looked at yet."""
    if job.reply:
        return ""
    failed = [o for o in job.outcomes if not o["ok"] and not final(o["result"])]
    fixed = {o["tool"] for o in job.outcomes if o["ok"]}
    if failed and failed[-1]["tool"] not in fixed and job.repairs < MAX_REPAIRS and failed[-1] is job.outcomes[-1]:
        job.repairs += 1
        return _repair(job)
    did = [o for o in job.outcomes if o["ok"]]
    if did and all(_is_read(o) for o in did) and not failed and E._asks_for_change(job.request) \
            and not re.match(E._QUESTION, job.request) and job.rounds < 3 and not _asks_to_tell(job.request):
        return ("Only look-ups were done so far. If the request asks to do something, plan the step that does it, using "
                "the results. If looking was all that was asked, use answer with what was found.")
    if did and not failed and job.rounds < 3 and re.match(E._QUESTION, job.request) and not E._asks_for_change(job.request) \
            and all(o["tool"] in OPENS - SCREEN - SHOWS for o in did):
        return ("The page is open now, but the user asked a question and nothing was read yet. Plan the tool that reads "
                "what is open.")
    return ""


def _uncounted(job: Run) -> list[str]:
    """Fewer steps than parts: one tool may have covered two parts, or the plan skipped one. Asked "is all of this
    done?", a small model says yes. So code asks about single parts instead, the last ones first, as they get lost most."""
    if job.counted or job.reply:
        return []
    job.counted = True
    asked = job.parts
    missing = len(asked) - len(job.outcomes)
    return asked[::-1][:missing + 1] if missing > 0 else []


def _compound(request: str) -> bool:
    return bool(re.search(r"\b(and|then)\b", request, re.I))


def _gave_up_early(job: Run, by_name: dict) -> bool:
    """It looked something up, the request also asks to do something, and nothing was tried."""
    return bool(job.outcomes) and all(o["ok"] and _is_read(o) for o in job.outcomes) \
        and _compound(job.request) and E._asks_for_change(job.request)


def _asks_to_tell(request: str) -> bool:
    if _compound(request) and E._asks_for_change(request):
        return False  # "find out ... and start it"
    return bool(re.match(r"^\W*(please )?(tell me|show me|read|check|find out|look up|list)\b", request, re.I))


def _is_read(o: dict) -> bool:
    """A finished step that only looked something up."""
    t = registry.get(o["tool"])
    return bool(t) and t.only_reads(o["args"]) and o["tool"] not in OPENS and o["args"].get("action") != "show"


def _without_repeats(job: Run, steps: list) -> list:
    """Drop steps that already succeeded in this task; look-ups on screen may be repeated."""
    seen = {f"{o['tool']}:{json.dumps(o['args'], sort_keys=True, default=str).lower()}" for o in job.outcomes if o["ok"]}
    failed = {f"{o['tool']}:{json.dumps(o['args'], sort_keys=True, default=str).lower()}" for o in job.outcomes
              if not o["ok"]}
    out = []
    for name, args in steps:
        key = f"{name}:{json.dumps(args, sort_keys=True, default=str).lower()}"
        if name in LOOKS or name in CONTROL or key not in seen | failed:
            out.append((name, args))
    return out


def _screen_says(job: Run) -> str:
    """After clicks and typing: is it really done? Costs one model call, so only for work on the screen."""
    if job.progress is not None:
        job.progress.stage("thinking", "Checking it's done")
    goal = E._goal_check(job.id, job.request, job.results)
    if goal.get("achieved") or goal.get("unverified") or not goal.get("missing"):
        return ""
    return f"Not done yet: {goal['missing']}. Plan only the steps that are missing."


# ---- the reply ----------------------------------------------------------------------------

_CANNOT = re.compile(r"\W*(?:(?:i'?m )?sorry\W+(?:but )?)?i(?: can'?t| cannot| can not| couldn'?t| could not|"
                     r"'?m (?:not able|unable)| am (?:not able|unable))\b", re.I)


# "set the volume to 40 and tell me which output is in use": a question after an action still wants its answer
_ALSO_TELL = re.compile(r"\b(?:and|then|,)\s+(?:(?:also|then|please)\s+)*(?:tell me|let me know|say|check|look up|read|see|what|which|who|how (?:many|much|long|"
                        r"big|full)|when|where|is|are|do i|does)\b", re.I)


def _finish(job: Run) -> tuple[bool, str]:
    good, bad = [], []
    for o in job.outcomes:
        (good if o["ok"] else bad).append(o)
    # a failure that a later step of the same kind made good is not worth mentioning
    open_bad = [o for o in bad if not any(g["tool"] == o["tool"] and job.outcomes.index(g) > job.outcomes.index(o)
                                          for g in good) and not _covered(job, o)]
    question = bool(E._QUESTION.match(job.request)) or _asks_to_tell(job.request) or not E._asks_for_change(job.request)
    asks = question and not re.match(r"^\W*(please )?(open|show|go to|bring up|pull up)\b", job.request, re.I)
    acted = [o for o in good if not (_is_read(o) or asks and o["tool"] in SHOWS)]
    reads = [o for o in good if o not in acted]
    sentences = []
    for o in acted:
        text = say.done(o["tool"], o["args"], o["result"])
        if text == "Done." and len(acted) > 1:
            continue
        if text and text not in sentences:
            sentences.append(text)
    sentences += [s for s in dict.fromkeys(say.failed(o["tool"], o["args"], o["result"]) for o in open_bad[-3:])]
    if reads and (question or not acted or _ALSO_TELL.search(job.request)) and not open_bad:
        sentences.append(_answer(job, reads if acted else None))
    if not sentences:
        reply = job.reply or "I couldn't work out how to do that."
        if _CANNOT.match(reply):
            return False, reply
        ok = bool(job.reply) and not job.outcomes and not (E._asks_for_change(job.request) and not question)
        return ok, reply
    if job.reply and open_bad and not acted:
        sentences = [job.reply] if len(job.reply) < 240 and not E._CLAIMS.search(job.reply) else sentences
    if job.dropped:
        sentences.append("I couldn't work out the rest of it.")
    ok = bool(good) and not open_bad and not job.dropped and not (reads and not acted and not question)
    if not acted and _CANNOT.match(sentences[0]):
        ok = False
    return ok, " ".join(sentences)


def _covered(job: Run, failed: dict) -> bool:
    """A step that failed on the way to one that worked."""
    after = job.outcomes[job.outcomes.index(failed) + 1:]
    if job.on_screen and any(o["ok"] and o["tool"] == "screen_task" for o in after):
        return True
    return failed["tool"] in SCREEN | LOOKS and any(o["ok"] and o["tool"] in SCREEN | {"game_setting"} for o in after)


def _answer(job: Run, only: list | None = None) -> str:
    """The one reply the model words: what a look-up found. Schema-bound, so no thinking out loud."""
    direct = job.outcomes[-1]["result"].get("message")
    if len(job.outcomes) == 1 and isinstance(direct, str) and 3 < len(direct) < 400:
        return direct
    if job.progress is not None:
        job.progress.stage("thinking", "Putting the answer together")
    told = "\nThe user was already told what was done. Answer only the question part." if only else ""
    try:
        data = model.json_call([
            {"role": "system", "content": ANSWER},
            {"role": "user", "content": "Results:\n" + "\n".join(job.results[-5:]) + f"\nQuestion: {job.request}" + told}],
            {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"],
             "additionalProperties": False}, num_predict=220)
        text = str(data.get("reply") or "").strip()
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - the look-up worked; only its wording failed
        log.exception("wording the answer failed")
        text = ""
    return text or "I looked it up, but couldn't put the answer into words."
