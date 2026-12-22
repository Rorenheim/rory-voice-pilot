"""The one record of which services are down: connected MCP servers, the cloud model.

A service that fails is marked down and left alone for a while, longer after each failure in a row. Until then
its tools are left out and nothing waits for it. The first success clears it. Each outage is one line in the log,
plus one when it is over.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

log = logging.getLogger("voicepilot")
WAITS_S = (2, 10, 60, 300, 900, 3600)
SIGN_IN = "needs sign-in"


@dataclass
class Down:
    why: str
    failures: int
    since: float
    until: float
    sign_in: bool = False     # only the user can fix it


_down: dict[str, Down] = {}
_lock = threading.Lock()


def failed(name: str, why: str, sign_in: bool = False) -> float:
    """Mark a service down. Returns the seconds until it is worth another try."""
    why = " ".join(str(why).split())[:200]
    now = time.monotonic()
    with _lock:
        old = _down.get(name)
        count = old.failures + 1 if old else 1
        wait = WAITS_S[-1] if sign_in else WAITS_S[min(count, len(WAITS_S)) - 1]
        _down[name] = Down(why, count, old.since if old else now, now + wait, sign_in)
    if old is None or old.why != why:
        log.warning("%s is down: %s. Trying again in %d s, then less and less often", name, why, wait)
    else:
        log.debug("%s is still down (%d tries)", name, count)
    return wait


def worked(name: str) -> None:
    with _lock:
        old = _down.pop(name, None)
    if old is not None:
        log.info("%s is back after %d s", name, time.monotonic() - old.since)


def clear(name: str) -> None:
    """Something changed (settings, a sign-in): the next try may come at once."""
    with _lock:
        _down.pop(name, None)


def reset() -> None:
    with _lock:
        _down.clear()


def usable(name: str) -> bool:
    """Up, or down long enough to be tried again."""
    with _lock:
        down = _down.get(name)
        return down is None or time.monotonic() >= down.until


def why(name: str) -> str:
    with _lock:
        return _down[name].why if name in _down else ""


def report() -> list[dict]:
    now = time.monotonic()
    with _lock:
        return [{"name": n, "why": d.why, "failures": d.failures, "sign_in": d.sign_in,
                 "down_for_s": round(now - d.since), "next_try_s": max(0, round(d.until - now))}
                for n, d in sorted(_down.items())]
