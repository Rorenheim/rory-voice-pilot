"""What a planned step still needs from the user: the which, where, when or what they left open.

A small model fills every gap with a guess and is sure of it, so it isn't asked how sure it is. Code compares the
planned values with the user's words and with what this PC really has: two friends, games or headphones that fit, a
device nobody mentioned, a message without words. Each capability says what must be known (capabilities/needs.py).
Where words can describe a thing without naming it ("the telly"), the model gets one narrow yes/no: is it said?

A Gap becomes one short question. The answer goes straight into the step it was asked for; nothing is planned again,
unless the answer doesn't fit it.
"""

from __future__ import annotations

import dataclasses
import logging
import re

from voicepilot.agent import priority
from voicepilot.agent import tools as registry
from voicepilot.core import llm
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")
MAX_NAMED = 4  # more choices than this are not read out


@dataclasses.dataclass
class Gap:
    question: str
    arg: str = ""                                    # the argument the answer fills
    choices: dict = dataclasses.field(default_factory=dict)  # what can be meant: {name: value for arg, or a whole step}
    unless: str = ""                                 # "The user ...": when that is true after all, nothing is open
    how: str = "as said"                             # the answer without choices: "as said", "added" to the words, "written" by the
                                                     # model for this argument, or "planned" (anything may follow from it)
    loose: bool = False                              # the tool understands descriptions ("the speakers") better than a list of names does


_NUMBERS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "ii": "2", "iii": "3", "iv": "4"}
_EMPTY = {"the", "of", "a", "an", "and", "my", "to", "in", "on", "it", "is", "for", "hdmi", "displayport", "game", "edition"}


def tokens(text) -> set[str]:
    plain = re.sub(r"['’]\w+", "", str(text or "").lower())  # "I'm", "Inside's"
    return {_NUMBERS.get(w, w) for w in re.findall(r"\w+", plain)} - _EMPTY


def named(names, words: str, kinds=frozenset()) -> list[str]:
    """The names the words fit best: one when it is clear, several when it could be any of them, [] when none is said."""
    said = tokens(words) - kinds  # kinds: words like "controller" that name a sort of thing, not one of them
    score = {n: len(tokens(n) & said) for n in names}
    top = max(score.values(), default=0)
    best = [n for n in names if score[n] == top] if top else []
    whole = [n for n in best if tokens(n) <= said]  # "Kim" is Kim, not Kim Possible
    return whole if len(whole) == 1 else best


def which(start: str, names) -> str:
    """"Which game: A, B or C?" """
    names = [re.sub(r"\s*\([^)]*\)", "", str(n)) for n in names]
    if len(names) > MAX_NAMED or len(names) < 2:
        return f"{start}?"
    return f"{start}: {', '.join(names[:-1])} or {names[-1]}?"


def find(steps: list, words: list[str]) -> list:
    """For each step: itself, another step that fits better, or a Gap."""
    out, doubts = [], []
    for step, said in zip(steps, words):
        t = registry.get(step[0])
        found = None
        if t is not None and t.open is not None and said:
            try:
                found = t.open(step[1], said)
            except Cancelled:
                raise
            except Exception:  # noqa: BLE001 - a list that can't be read asks nothing
                log.exception("gaps: could not check %s", step[0])
        out.append(found or step)
        if isinstance(found, Gap) and found.unless:
            doubts.append(len(out) - 1)
    for i, said in zip(doubts, _said([(words[i], out[i].unless) for i in doubts])):
        if said:
            out[i] = steps[i]
    return out


SAID = """A user talks to a voice assistant for a gaming PC, in any language. For each numbered statement, decide whether it is true
of the user's words alone: true or false. Slang, hints and descriptions count as saying it. Words that leave it open ("change it",
"another one", "somewhere else", "a limit") do not."""


def _said(pairs: list) -> list[bool]:
    if not pairs:
        return []
    lines = "\n".join(f'{i}. "{words}" - the user {what}.' for i, (words, what) in enumerate(pairs, 1))
    n = len(pairs)
    try:
        data = llm.json_call([{"role": "system", "content": SAID}, {"role": "user", "content": lines}],
                             {"type": "object", "properties": {"said": {"type": "array", "items": {"type": "boolean"}, "minItems": n, "maxItems": n}},
                              "required": ["said"], "additionalProperties": False}, num_predict=20 + 8 * n, role="small")
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - without an opinion the plan stands
        log.exception("gaps: could not check what was said")
        data = {}
    said = data.get("said") if isinstance(data.get("said"), list) else []
    log.info("gaps: %s", ", ".join(f"{what[:60]}: {s}" for (_w, what), s in zip(pairs, said)))
    return [said[i] is not False if i < len(said) else True for i in range(n)]


def asking(step: tuple, gap: Gap) -> tuple:
    """The ask_user step for a gap; it carries the step that waits for the answer."""
    return ("ask_user", {"question": gap.question, "then": {"tool": step[0], "args": step[1], "arg": gap.arg, "choices": gap.choices, "how": gap.how, "loose": gap.loose}})


WHICH = "The assistant asked the user a question. Which option does the answer mean? Reply with its letter only."


def chosen(question: str, answer: str, names: list[str]) -> str:
    """The choice an answer means: named, or described ("the second one", "the big telly"). "" when it is none of them."""
    hits = named(names, answer)
    if len(hits) == 1:
        return hits[0]
    rows = [*names, "none of these, or the user no longer wants it"]
    chances = llm.pick(WHICH, f"Question: {question}\nAnswer: {answer}\n" + "\n".join(f"{llm.LETTERS[i]}. {n}" for i, n in enumerate(rows)), len(rows)) \
        if len(rows) <= len(llm.LETTERS) else []
    best = max(range(len(chances)), key=chances.__getitem__, default=len(names))
    return names[best] if best < len(names) and chances[best] else ""


WANT = "What does the user want from the PC?"
WANTS = ("Something changed, fixed, started or stopped", "Only to be told something", "Only to see or open a page, menu or list")


def wants_change(words: str) -> bool:
    """Whether looking something up or opening a page may have been too little. Often wrong, so it only decides about
    one more try and about telling the user that nothing was changed."""
    try:
        return llm.decide(f'The user said to a voice assistant on their gaming PC: "{words}"', WANT, list(WANTS))[0] >= 0.4
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - without an opinion the result stands
        log.exception("gaps: could not tell what is wanted")
        return False


def offer(tool: str, result: dict) -> tuple | None:
    """A look-up found what is wrong, and one step would fix it: (question, step)."""
    if tool != "audio_state":
        return None
    now = next((s for s in (result.get("devices") or {}).get("sinks") or [] if s.get("default")), None)
    if now is None:
        return None
    if now.get("muted"):
        return "The sound is muted. Turn it back on?", ("audio_mute", {"mute": False})
    if isinstance(now.get("volume"), (int, float)) and now["volume"] <= 5:
        return f"The volume is at {int(now['volume'])}%. Turn it up to 30?", ("audio_volume", {"percent": 30})
    return None


WHERE = """An app is on the screen of a gaming PC and the user of a voice assistant says something. Decide where it has to be done.
Words about a look, a theme, a sound, a button, a page, a list or a setting usually mean the app that is on the screen; volume of the PC,
other apps, games, Steam and the TV are outside it. Answer with the letter only."""


def in_app(step: tuple, words: str, seen: dict) -> tuple:
    """With an app in front that no tool knows: "make this dark" is about the app, not the PC's night mode."""
    from voicepilot.agent import engine as E

    t = registry.get(step[0])
    if t is None or step[0] in ("screen_task", "type_text", "press_keys") or not words:
        return step
    if step[0] == "ui_click":  # a button nobody named is only the way there: the screen agent goes all of it
        named_it = tokens(step[1].get("target")) & tokens(words)
        only_it = len(tokens(words) - tokens(step[1].get("target"))) <= 1      # "press Back", not "back to the main menu"
        return step if named_it and only_it else ("screen_task", {"goal": words})
    if step[0] == "screenshot" or t.domain in ("assistant", "notes", "mail", "system") or t.domain == "apps" and tokens(step[1].get("name")) & tokens(words):  # "minimize Cursor"
        return step
    if t.domain == "steam" and ("steam" in tokens(words) or "opens" in t.traits):  # Steam's own pages are never inside another app
        return step
    app = seen["app"]
    rows = [(f"Outside the app: {E._doing(t, step[1])}", step), (f"Do or change it inside the app {app}", ("screen_task", {"goal": words})),
            (f"Only read something from the app {app}", ("ui_look", {"question": words}))]
    text = f'The app {app} shows: {" | ".join(map(str, seen["elements"][:40]))}\nThe user says: "{words}"\n' + \
        "\n".join(f"{llm.LETTERS[i]}. {label}" for i, (label, _s) in enumerate(rows))
    try:
        chances = llm.pick(WHERE, text, len(rows))
    except Cancelled:
        raise
    except Exception:  # noqa: BLE001 - without an opinion the plan stands
        log.exception("gaps: could not tell where to do it")
        return step
    best = max(range(len(rows)), key=chances.__getitem__)
    log.info("in front is %s: %s -> %s", app, step[0], rows[best][0])
    return rows[best][1] if chances[best] else step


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
        log.exception("gaps: could not look at the screen")
        return {}
    return {"app": app, "elements": list(found.get("elements") or [])} if isinstance(found, dict) and found.get("elements") else {}
