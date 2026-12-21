"""Rory's panel outside Decky. One interface (decky-plugin/dist/index.js), three places to open it:

  Decky       decky-plugin/, when Decky Loader is installed
  Steam       panel/steam.py puts it in Steam's Quick Access menu, through the same local debugger Decky uses
  its own app python3 -m voicepilot.panel: a window on the desktop or a "game" in Game Mode

panel/static/host.js stands in for the few Decky components the interface uses. Every call goes through the Plugin class
of decky-plugin/main.py, so there is one list of what a panel may do."""

from __future__ import annotations

import importlib.util
import json
import logging
import os

from voicepilot.core import config

log = logging.getLogger("voicepilot")
PLUGIN = os.path.join(config.ROOT, "decky-plugin")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_plugin = None


def bundle() -> str:
    """The whole interface as one script. Evaluating it defines window.__rory.start(root, send)."""
    def read(*parts: str) -> str:
        with open(os.path.join(*parts), encoding="utf-8") as handle:
            return handle.read()

    interface = read(PLUGIN, "dist", "index.js")
    tail = "export default plugin;"
    if interface.count(tail) != 1:
        raise RuntimeError("the panel's interface has an unexpected format")
    host = read(STATIC, "host.js").replace("/*INTERFACE*/", interface.replace(tail, "return plugin;"))
    # The libraries attach to `self`; here that is a private object, so nothing on the page is touched.
    return ("(function () {\nconst lib = {};\n"
            "(function (self, exports, module, define) {" + read(STATIC, "preact.js") + "\n}).call(lib, lib);\n"
            "(function (self, exports, module, define) {" + read(STATIC, "preact-hooks.js") + "\n}).call(lib, lib);\n"
            + host + "\n})();")


def plugin():
    global _plugin
    if _plugin is None:
        spec = importlib.util.spec_from_file_location("rory_panel_backend", os.path.join(PLUGIN, "main.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _plugin = module.Plugin()
    return _plugin


def allowed() -> set[str]:
    return {n for n in dir(type(plugin())) if not n.startswith("_")}


async def call(name: str, args: list) -> dict:
    """What Decky's callable(name)(...args) does."""
    if name not in allowed() or not isinstance(args, list):
        return {"ok": False, "error": "Unknown request.", "data": None}
    try:
        return await getattr(plugin(), name)(*args)
    except TypeError:
        return {"ok": False, "error": "Bad request.", "data": None}
    except Exception:  # noqa: BLE001 - the panel shows the error and goes on
        log.exception("panel: %s failed", name)
        return {"ok": False, "error": "That request failed.", "data": None}


async def answer(message: str) -> str | None:
    """One message from a page, {"id", "name", "args"} -> the script that hands it the result."""
    try:
        data = json.loads(message)
        number, name, args = int(data["id"]), str(data["name"]), data.get("args") or []
    except (ValueError, KeyError, TypeError):
        return None
    return f"window.__rory && window.__rory.resolve({number}, {json.dumps(await call(name, args))})"
