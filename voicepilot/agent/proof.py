"""What shows that a finished step did something, decided from its result and never by asking a model.

  changed   the state differs from before, or was read back
  already   it was like that before, so nothing changed
  shown     a page, app or menu is open: enough for a wish to see it, not for a wish to change something
  answered  a look-up returned something: enough for a question
  told      the tool did it and there is nothing to read back (a key press, sleep): its word counts
  unseen    the tool could have checked and could not: this proves nothing

The idea that every part of a request needs its own proof before it is called done comes from NVIDIA's NOCA (Apache-2.0).
"""

from __future__ import annotations

import re

CHANGED, ALREADY, SHOWN, ANSWERED, TOLD, UNSEEN = "changed", "already", "shown", "answered", "told", "unseen"


def of(o: dict, reads: bool = False, opens: bool = False, silent: bool = False) -> str:
    """The proof of one finished step; "" when it did not work.
    silent: the tool says it can't check because nothing reports the effect, and that is normal for it."""
    result = o["result"] if isinstance(o["result"], dict) else {}
    if not o["ok"]:
        return ""
    if reads:
        return ANSWERED
    before, after = result.get("before"), result.get("after")
    if result.get("already") or before is not None and before == after:
        return ALREADY
    if opens:
        return SHOWN
    if result.get("verified") is True or result.get("changed") or before is not None and after is not None:
        return CHANGED
    return UNSEEN if "verified" in result and not silent and not result.get("message") else TOLD


def named(o: dict, words: str) -> bool:
    """The user said the very value it already has ("volume to 50"), so there is nothing else to look for."""
    said = set(re.findall(r"\w+", words.lower()))
    values = [str(v).lower() for v in o["args"].values() if not isinstance(v, bool) and v not in (None, "")]
    switches = [v for v in o["args"].values() if isinstance(v, bool)]
    return any(set(re.findall(r"\w+", v)) & said for v in values if re.search(r"\d", v) or v in ("on", "off")) \
        or bool(switches and said & {"on", "off", "mute", "unmute", "muted", "unmuted"})


def was_already(text: str) -> str:
    """"The volume is at 50%." -> "The volume was already at 50%.\""""
    out, n = re.subn(r"\b(is|are)(?: now)?\b", lambda m: {"is": "was", "are": "were"}[m.group(1)] + " already", text, count=1)
    return out if n else text.rstrip(".") + ", as it was before."


def open_parts(parts: list[str], outcomes: list[dict], proofs: list[str]) -> list[str]:
    """The parts of a request of several whose finished steps only looked something up or opened something."""
    out = []
    for n, words in enumerate(parts, 1):
        mine = [p for o, p in zip(outcomes, proofs) if (o.get("part") or (0, 0))[1] == n and p]
        if mine and all(p in (SHOWN, ANSWERED) for p in mine):
            out.append(words)
    return out
