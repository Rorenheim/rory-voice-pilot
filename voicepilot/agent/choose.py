"""Before a planned step runs: is it really what the user means?

A small model writes a plan from eighty tools at once and is then sure of itself, right or wrong. It is much better at
choosing between a few concrete things. So each step that changes something is put next to what else the words could
mean on this PC, right now: the same thing inside the app or game in front, tools that fit nearly as well, settings of
Steam with such a name, nothing at all, or "that can't be known without asking". The model picks a letter. The
probabilities of the letters say how sure it is, at no extra cost:

  clearly the plan        it runs
  clearly something else  that is done instead (or planned again with only that tool)
  two are close, or it
  can't be known          one short question to the user

Nothing here looks for words of one language or names anything of one PC.
"""

from __future__ import annotations

import dataclasses
import logging

from voicepilot.agent import priority
from voicepilot.agent import tools as registry
from voicepilot.core import llm
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")

SURE = 0.6              # an option this likely is taken
CLOSE = 0.3             # a second one this likely is worth a question
MAX_OPTIONS = 9

SYSTEM = """You check what the user of a voice assistant for a gaming PC means. You get what is on the screen, what was said
before, the user's words (from a speech recognizer) and lettered options. Answer with the letter of the option that does what
the user wants, and nothing else.
- An app or a game is in front: words about a look, a sound, a button, a page or a setting usually mean that app or game.
- A complaint or a hint ("I can't hear anything") asks for the fix.
- Choose "ask" when a sensible person in the same room could not know which thing, which one, where to, what value or when is
  meant. Don't choose it when the screen or what was said before settles it, or when one reading is far more natural."""


@dataclasses.dataclass
class Option:
    label: str
    step: tuple | None = None      # what to run
    tool: str = ""                 # or: plan again with this tool
    kind: str = "do"               # do, ask, nothing


@dataclasses.dataclass
class Verdict:
    kind: str                      # go, instead, replan, ask, nothing
    step: tuple | None = None
    tool: str = ""
    options: tuple = ()            # what the question is about
    chances: tuple = ()


def _about(t) -> str:
    return (t.description or "").split(". ")[0].split(" (")[0].strip().rstrip(".")[:90]


def options(words: str, step: tuple, tools: list, snap: dict, seen: dict, outcomes: list = ()) -> list[Option]:
    from voicepilot.agent import engine as E

    name, args = step
    by_name = {t.name: t for t in tools}
    t = registry.get(name)
    given = ", ".join(f"{k} = {v}" for k, v in args.items() if v not in (None, ""))
    out = [Option(f"{E._doing(t, args)} [{_about(t)}{': ' + given[:120] if given else ''}]", step)]
    app = str(seen.get("app") or "")
    if app and name not in ("screen_task", "ui_click", "ui_type") and "screen_task" in by_name:
        out.append(Option(f'Do it inside the app {app} that is on the screen', ("screen_task", {"goal": words})))
    if app and name != "ui_look" and "ui_look" in by_name:
        out.append(Option(f"Read the answer from the app {app} on the screen", ("ui_look", {"question": words})))
    game = str(snap.get("running_game") or "")
    if game and priority.front(snap) == "game" and name not in ("game_setting", "game_menu", "game_rebind") and "game_setting" in by_name:
        out.append(Option(f"Change it in the own settings of the game {game}", ("game_setting", {"setting": words})))
    found = priority.scores(words, tools, snap, outcomes)
    for other, score in priority.best(found, 8):
        if len(out) >= MAX_OPTIONS - 2 or score < 2:
            break
        if other != name and other not in {o.step[0] for o in out if o.step} and other in by_name and not other.startswith("assistant_"):
            out.append(Option(f"Something else: {_about(by_name[other])}", tool=other))
    out.append(Option("ask: it can't be known what or which one is meant, the user has to say more", kind="ask"))
    out.append(Option("nothing: this is not meant for the assistant, or not something to do", kind="nothing"))
    return out


def _question_text(words: str, before: str, snap: dict, seen: dict, rows: list[Option]) -> str:
    lines = [before.strip(), f"State: {_short(snap)}"]
    if seen.get("elements"):
        lines.append(f"On the screen, the app {seen.get('app')} shows: {' | '.join(map(str, seen['elements'][:40]))}")
    lines.append(f'The user says: "{words}"')
    lines += [f"{llm.LETTERS[i]}. {o.label}" for i, o in enumerate(rows)]
    return "\n".join(x for x in lines if x)


def _short(snap: dict) -> str:
    keep = {k: snap.get(k) for k in ("focused", "steam_page", "running_game", "audio") if snap.get(k)}
    return ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in keep.items())


def check(words: str, step: tuple, tools: list, snap: dict, seen: dict, before: str = "", outcomes: list = ()) -> Verdict:
    """What to do with one planned step."""
    rows = options(words, step, tools, snap, seen, outcomes)
    try:
        chances = llm.pick(SYSTEM, _question_text(words, before, snap, seen, rows), len(rows))
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - without a second opinion the plan stands
        log.exception("choose: no opinion")
        return Verdict("go", step)
    order = sorted(range(len(rows)), key=lambda i: -chances[i])
    first, second = rows[order[0]], rows[order[1]]
    log.info("choose: %r -> %s", words, ", ".join(f"{rows[i].label[:46]} {chances[i]:.2f}" for i in order[:3]))
    verdict = Verdict("go", step, options=(first, second), chances=tuple(chances))
    if not chances[order[0]]:
        return verdict
    if first.kind == "ask" or chances[order[0]] < SURE and chances[order[1]] >= CLOSE and second.kind != "nothing":
        verdict.kind = "ask"
    elif first.kind == "nothing":
        verdict.kind = "nothing"
    elif first.step is not None and first.step != step:
        verdict.kind, verdict.step = "instead", first.step
    elif first.tool:
        verdict.kind, verdict.tool = "replan", first.tool
    return verdict


ASK = """You are Rory, a voice assistant on a gaming PC. The user's words leave something open. Write the one short question that
settles it, at most 14 words, in plain spoken language. Name the likely choices when there are only two or three ("The game's
settings, or Steam's?"); otherwise ask for what is missing ("Which language?"). No tool names."""


def question(words: str, verdict: Verdict, snap: dict, seen: dict, before: str = "") -> str:
    likely = [o.label for o in verdict.options if o.kind == "do"]
    try:
        data = llm.json_call([{"role": "system", "content": ASK}, {"role": "user", "content":
                              f'{before.strip()}\nState: {_short(snap)}\nThe user said: "{words}"\nWhat it could be: {"; ".join(likely)}'.strip()}],
                             {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"],
                              "additionalProperties": False}, num_predict=60)
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001
        log.exception("choose: no wording for the question")
        data = {}
    return str(data.get("question") or "").strip() or "What exactly do you mean?"


def look(snap: dict) -> dict:
    """What an app in front shows, when it is one Rory has no tools for: {"app", "elements"}. {} otherwise."""
    if priority.front(snap) != "app":
        return {}
    focused = snap.get("focused") or {}
    app = str(focused.get("title") or focused.get("app") or focused.get("name") or "") if isinstance(focused, dict) else str(focused)
    t = registry.get("ui_look")
    if t is None or not app:
        return {}
    try:
        found = t.run()
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - it plans without the picture
        log.exception("choose: could not look at the screen")
        return {}
    return {"app": app, "elements": list(found.get("elements") or [])} if isinstance(found, dict) and found.get("elements") else {}
