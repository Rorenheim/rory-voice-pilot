"""The public way to add tools to Rory. Everything else in the package may change between versions.

    from voicepilot.sdk import tool

    @tool("lamp", "Turn the desk lamp on or off.", {"on": bool}, done="The lamp is {on}.", failed="switch the lamp")
    def lamp(on):
        ...
        return {"ok": True, "verified": True}

A tool returns a dict: ok (did it work), verified (True = read back, None = accepted but nothing reports it), and on
failure "error" in words a person can hear. The planner reads the first two sentences of the description; the reply to
the user is built from `done` or `failed` and the result, never by the model.

How Rory finds tools: a Python package with an entry point in the group "rory.tools", or a file in
~/.config/voice-pilot/tools/. `rory doctor` lists what was loaded.
"""

from __future__ import annotations

import logging
import os
from importlib import metadata, util

from voicepilot.agent import tools as registry

log = logging.getLogger("voicepilot")

API_VERSION = 1
GROUP = "rory.tools"
FOLDER = os.path.expanduser("~/.config/voice-pilot/tools")
PERMISSIONS = ("read", "reversible", "sensitive")
_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}
loaded: dict[str, str] = {}   # where from -> "ok" or the error
owners: dict[str, str] = {}   # tool name -> where from
_loading = "this program"


def _param(spec) -> dict:
    """str / int / float / bool, a list or tuple of choices, or a JSON-schema dict."""
    if isinstance(spec, type) and spec in _TYPES:
        return {"type": _TYPES[spec]}
    if isinstance(spec, (list, tuple)):
        return {"type": "string", "enum": [str(v) for v in spec]}
    if isinstance(spec, dict):
        return dict(spec)
    raise TypeError(f"a parameter is str, int, float, bool, a list of choices or a JSON schema, not {spec!r}")


def tool(name: str, description: str, params: dict | None = None, *, optional: tuple = (), permission: str = "reversible",
         done: str = "", failed: str = "", reads: tuple = (), asks: tuple = (), available=None):
    """Offer a function to the planner.

    permission  "read" only looks, "reversible" runs straight away, "sensitive" asks the user every time
    reads/asks  for a tool with an "action" argument: the actions that only look, or that must be approved
    done        what Rory says afterwards; {argument} is filled in
    failed      completes "I couldn't ..."
    available   () -> bool, asked before the tool is offered"""
    if permission not in PERMISSIONS:
        raise ValueError(f"permission is one of {', '.join(PERMISSIONS)}")
    if not name.replace("_", "").isalnum() or name != name.lower():
        raise ValueError(f"tool names are lower_case_words: {name!r}")

    def register(fn):
        from voicepilot import capabilities
        from voicepilot.agent import say

        if name in capabilities.CAPS and owners.get(name) != _loading:
            raise ValueError(f"there is already a tool called {name}")
        schema = {k: _param(v) for k, v in (params or {}).items()}
        t = registry.Tool(name, "plugins", description, fn, schema, [k for k in schema if k not in optional], permission,
                          available=available, reads=tuple(reads), asks=tuple(asks))
        t.cap = True
        capabilities.GROUPS.setdefault("plugins", "tools the user added")
        capabilities.CAPS[name] = t
        registry.add(t)
        owners[name] = _loading
        if done:
            say.DONE[name] = done
        if failed:
            say.TRY[name] = failed
        return fn
    return register


def load() -> None:
    """Load installed packages and the user's own files. One broken plugin never stops the others."""
    try:
        points = list(metadata.entry_points(group=GROUP))
    except Exception:  # noqa: BLE001
        points = []
    for point in points:
        _load(f"{point.name} ({getattr(point.dist, 'name', 'package')})", point.load)
    if os.path.isdir(FOLDER):
        for file in sorted(os.listdir(FOLDER)):
            if file.endswith(".py") and not file.startswith("_"):
                _load(os.path.join(FOLDER, file), lambda f=file: _run_file(os.path.join(FOLDER, f)))


def _run_file(path: str) -> None:
    st = os.stat(path)  # group-writable is normal where every user has a group of their own (Fedora, Debian)
    foreign_group = st.st_mode & 0o020 and st.st_gid != os.getgid()
    if st.st_uid not in (os.getuid(), 0) or st.st_mode & 0o002 or foreign_group:
        raise PermissionError("other users can write to this file, so it is not loaded")
    spec = util.spec_from_file_location("rory_tool_" + os.path.basename(path)[:-3], path)
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)


def _load(where: str, run) -> None:
    global _loading
    _loading = where
    try:
        run()
        loaded[where] = "ok"
    except Exception as error:  # noqa: BLE001
        loaded[where] = f"{type(error).__name__}: {error}"
        log.exception("tools: %s failed to load", where)
    finally:
        _loading = "this program"
