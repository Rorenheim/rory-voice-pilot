"""Is the desktop's accessibility bus really there?

The library behind it (libatspi) doesn't return an error when it can't reach the bus: it aborts the whole process, and
the desktop then reports a crashed Python. So every use of the bus asks here first, and does without it when it is gone.
"""

from __future__ import annotations

import logging
import os
import re
import socket
import subprocess

log = logging.getLogger("voice-pilot")
GONE = "the desktop's accessibility service can't be reached. Logging out and in brings it back"
_said = False


def _address() -> str:
    """Where the bus should be, asked the way the library asks."""
    if os.environ.get("AT_SPI_BUS_ADDRESS"):
        return os.environ["AT_SPI_BUS_ADDRESS"]
    try:
        out = subprocess.run(["busctl", "--user", "call", "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress"],
                             capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    found = re.search(r'"(.*)"', out.stdout)
    return found.group(1) if found else ""


def _answers(address: str) -> bool:
    """Does anything accept a connection there? A socket file alone proves nothing."""
    for one in address.split(";"):
        found = re.match(r"unix:(?:.*,)?(path|abstract)=([^,]+)", one)
        if not found:
            continue
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            try:
                s.connect(("\0" if found.group(1) == "abstract" else "") + found.group(2))
                return True
            except OSError:
                continue
    return False


def alive() -> bool:
    global _said
    there = _answers(_address())
    if not there and not _said:
        log.warning("accessibility: %s", GONE)
    _said = not there
    return there
