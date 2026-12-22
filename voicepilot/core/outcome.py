"""How a tool call ended. Every result that leaves a tool carries exactly one of these under "outcome", and the
planner acts on it alone, never on the wording:

  done         it happened, or the answer was found
  unverified   it ran, but reading the state back does not show it   -> another way may be tried
  unavailable  the tool, or the service or session it needs, isn't there -> left out of the next plan, others go on
  declined     a no: the user refused, a rule forbids it, or what they named doesn't exist -> nothing works around it
  failed       it went wrong; retry=True marks a hiccup worth one more try as it is, otherwise another way

"ok" is true for done only. "reason" says why, as a clause for the user. Everything else in a result is the
tool's own data (before/after, message, ...).
"""

from __future__ import annotations

import concurrent.futures
import re
import subprocess
import urllib.error

DONE, UNVERIFIED, UNAVAILABLE, DECLINED, FAILED = "done", "unverified", "unavailable", "declined", "failed"
ALL = (DONE, UNVERIFIED, UNAVAILABLE, DECLINED, FAILED)
BRIEF = (TimeoutError, ConnectionError, subprocess.TimeoutExpired, concurrent.futures.TimeoutError, urllib.error.URLError)


def done(**data) -> dict:
    return {"ok": True, "outcome": DONE, **data}


def _not_done(kind: str, reason: str, data: dict) -> dict:
    return {"ok": False, "outcome": kind, "reason": reason, **data}


def unverified(reason: str, **data) -> dict:
    return _not_done(UNVERIFIED, reason, data)


def unavailable(reason: str, **data) -> dict:
    return _not_done(UNAVAILABLE, reason, data)


def declined(reason: str, **data) -> dict:
    return _not_done(DECLINED, reason, data)


def failed(reason: str, retry: bool = False, **data) -> dict:
    return _not_done(FAILED, reason, {**({"retry": True} if retry else {}), **data})


def from_error(error: BaseException) -> dict:
    """A tool raised. An error type can say more: retry = True, or outcome = "unavailable"."""
    text = " ".join(str(error).split()) or type(error).__name__
    kind = getattr(error, "outcome", FAILED)
    if kind != FAILED:
        return _not_done(kind, text, {})
    return failed(text, retry=bool(getattr(error, "retry", isinstance(error, BRIEF))))


def settle(result) -> dict:
    """Any tool's answer as a result with one outcome. Tools that only report ok / error / verified (plugins,
    services) get theirs from those fields."""
    if not isinstance(result, dict):
        result = {"ok": result is not False, "result": result}
    kind = result.get("outcome")
    if kind not in ALL:
        kind = UNVERIFIED if result.get("verified") is False else DONE if result.get("ok", True) else FAILED
        result["outcome"] = kind
    result["ok"] = kind == DONE
    if kind != DONE and not result.get("reason"):
        result["reason"] = reason(result)
    return result


def of(result: dict) -> str:
    """The outcome, also for results stored before outcomes existed."""
    return settle(dict(result)).get("outcome")


_NOISE = re.compile(r"^(RuntimeError|ValueError|TimeoutError|Exception|TypeError|KeyError|OSError): ")


def reason(result: dict) -> str:
    """Why, as a clause without its final full stop."""
    for key in ("reason", "error", "why", "message", "check"):
        text = result.get(key)
        if isinstance(text, str) and text.strip() and "Traceback" not in text:
            return _NOISE.sub("", " ".join(text.split())).rstrip(".")[:200]
    return ""
