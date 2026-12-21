"""MCP client for the agent: starts Rory's MCP servers over stdio and exposes their tools.

One background asyncio thread holds a session per server for the life of the process, so a
tool call costs one round trip, not a Python start-up. Each MCP tool becomes an agent Tool in
the server's domain; its permission class comes from the tool's meta ("read" / "reversible" /
"sensitive" / "blocked"), and set tools are verified by the server itself (they return
"verified"), which the engine's verification gate reads.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from concurrent.futures import Future

log = logging.getLogger("voicepilot")

SERVERS = {
    "gamescope": ("voicepilot.integrations.gamescope_mcp.server", "gamescope"),
    "steam": ("voicepilot.integrations.steam_mcp.server", "steam"),
}

# Third-party MCP servers. kwin-mcp drives the live KDE Plasma 6 Wayland desktop: KWin's own
# input interface (no portal prompt), KWin screenshots, and the AT-SPI accessibility tree.
KWIN_READ = {"screenshot", "accessibility_tree", "find_ui_elements", "list_windows", "active_window",
             "window_geometry", "virtual_desktops", "wait_for_element", "wayland_info"}
KWIN_REVERSIBLE = {"invoke_ui_action", "mouse_click", "mouse_move", "mouse_scroll", "mouse_drag",
                   "mouse_button_down", "mouse_button_up", "keyboard_type", "keyboard_type_unicode",
                   "keyboard_key", "keyboard_key_down", "keyboard_key_up", "focus_window",
                   "window_set_geometry", "window_set_desktop", "launch_app"}
EXTERNAL = {
    "kwin": {
        "command": "kwin-mcp",
        "args": ["--default-live-session", "--screenshot-max-edge", "1600"],
        "domain": "desktop",
        "init": ("session_connect", {"enable_accessibility": True}),
        "permission": lambda name: ("read" if name in KWIN_READ else
                                    "reversible" if name in KWIN_REVERSIBLE else None),
    },
}


def _gs_click(x: int, y: int, button: str = "left") -> dict:
    from voicepilot.control.uinput import devices

    devices.click(max(0, min(1000, int(x))) / 1000, max(0, min(1000, int(y))) / 1000, button)
    return {"ok": True, "verified": None, "check": "take a screenshot to see the result"}


def _gs_press(buttons: str, repeat: int = 1) -> dict:
    import re
    import time

    from voicepilot.control.uinput import devices

    names = [b for b in re.split(r"[\s,]+", buttons or "") if b]
    pressed = []
    for _ in range(max(1, min(10, int(repeat)))):
        for name in names:
            pressed.append(name if devices.pad_button(name) else f"{name}?")
            time.sleep(0.12)
    bad = sorted({n for n in pressed if n.endswith("?")})
    return {"ok": bool(names) and not bad, "pressed": pressed, "error": f"unknown buttons {bad}" if bad else None}


def _gs_key(keys: str) -> dict:
    import re

    from voicepilot.control.uinput import devices

    done = [k for k in re.split(r"[\s,]+", keys or "") if k and devices.key(k)]
    return {"ok": bool(done), "pressed": done}


def _gs_type(text: str) -> dict:
    from voicepilot.control.uinput import devices

    devices.type_text(str(text)[:500])
    return {"ok": True, "typed": len(str(text)[:500])}


# Input tools run on the daemon's own virtual devices (one keyboard and pad, already known to
# Steam), not on new ones the MCP server process would have to create.
LOCAL = {("gamescope", "click"): _gs_click, ("gamescope", "press"): _gs_press,
         ("gamescope", "key"): _gs_key, ("gamescope", "type_text"): _gs_type}


def _add_click_points(result: dict) -> dict:
    """Give every element kwin-mcp finds the point to click (the centre of its rectangle), so the
    model never has to do arithmetic on coordinates."""
    for element in result.get("elements") or []:
        rect = element.get("rect") or {}
        if all(isinstance(rect.get(k), (int, float)) for k in ("x", "y", "width", "height")) and rect["width"] > 0:
            element["click_at"] = [int(rect["x"] + rect["width"] / 2), int(rect["y"] + rect["height"] / 2)]
    return result


def _kde_wayland() -> bool:
    if os.environ.get("XDG_SESSION_TYPE") != "wayland" or "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", ""):
        return False
    try:
        from voicepilot.control import session

        return session.session() == "desktop"
    except Exception:  # noqa: BLE001
        return False


def _wanted_external() -> dict:
    import shutil

    from voicepilot.core import config

    if str(config.load().get("kwin_mcp", "auto")) == "off" or not _kde_wayland():
        return {}
    return {name: spec for name, spec in EXTERNAL.items() if shutil.which(spec["command"])}
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALL_TIMEOUT_S = 30


class Bridge:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.sessions: dict = {}
        self.tools: dict[str, list] = {}
        self.remote: dict[str, dict] = {}  # name -> server entry, for connected remote (HTTP) servers
        self.ready = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        if self.thread is not None:
            return
        self.thread = threading.Thread(target=self._run, daemon=True, name="mcp-bridge")
        self.thread.start()
        self.ready.wait(20)

    def _run(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._main())

    async def _main(self) -> None:
        from contextlib import AsyncExitStack

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async with AsyncExitStack() as stack:
            env = dict(os.environ, PYTHONPATH=ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
            import importlib.util

            for name, (module, _domain) in SERVERS.items():
                if importlib.util.find_spec(module) is None:
                    continue
                try:
                    params = StdioServerParameters(command=sys.executable, args=["-m", module], env=env, cwd=ROOT)
                    read, write = await stack.enter_async_context(stdio_client(params))
                    client = await stack.enter_async_context(ClientSession(read, write))
                    await client.initialize()
                    listed = await client.list_tools()
                    self.sessions[name] = client
                    self.tools[name] = listed.tools
                    log.info("mcp: %s ready with %d tools", name, len(listed.tools))
                except Exception:  # noqa: BLE001 - one broken server must not take the others down
                    log.exception("mcp: %s failed to start", name)
            for name, spec in _wanted_external().items():
                try:
                    params = StdioServerParameters(command=spec["command"], args=list(spec["args"]), env=dict(os.environ))
                    read, write = await stack.enter_async_context(stdio_client(params))
                    client = await stack.enter_async_context(ClientSession(read, write))
                    await client.initialize()
                    if spec.get("init"):
                        tool, args = spec["init"]
                        result = await client.call_tool(tool, args)
                        if getattr(result, "is_error", False):
                            raise RuntimeError(_decode(result).get("text") or f"{tool} failed")
                    listed = await client.list_tools()
                    keep = [t for t in listed.tools if spec["permission"](t.name)]
                    self.sessions[name] = client
                    self.tools[name] = keep
                    log.info("mcp: %s ready with %d tools", name, len(keep))
                except Exception:  # noqa: BLE001
                    log.exception("mcp: %s failed to start", name)
            await self._remote(stack)
            self.ready.set()
            await asyncio.Event().wait()  # keep the sessions open

    async def _remote(self, stack) -> None:
        """Remote MCP servers the user added (mcp_remote); only those that need no sign-in or have tokens."""
        from voicepilot.integrations import mcp_remote

        for spec in mcp_remote.servers():
            name = spec["name"]
            if not spec.get("enabled", True) or name in self.sessions:
                continue
            try:
                session, tools = await asyncio.wait_for(mcp_remote.open_session(stack, spec), 20)
            except PermissionError as why:
                log.info("mcp: %s not connected (%s)", name, why)
                continue
            except Exception as exc:  # noqa: BLE001 - one unreachable service never blocks the rest
                log.warning("mcp: %s failed to connect: %s", name, type(exc).__name__)
                continue
            self.sessions[name] = session
            self.tools[name] = tools
            self.remote[name] = spec
            log.info("mcp: %s (remote) ready with %d tools", name, len(tools))

    def call(self, server: str, tool: str, args: dict) -> dict:
        client = self.sessions.get(server)
        if client is None or self.loop is None:
            return {"ok": False, "status": "unsupported", "reason": f"the {server} MCP server is not running"}
        future: Future = asyncio.run_coroutine_threadsafe(client.call_tool(tool, args), self.loop)
        from voicepilot.core.tasks import abandonable

        result = abandonable(future.result, CALL_TIMEOUT_S)
        return _decode(result)


def _decode(result) -> dict:
    failed = bool(getattr(result, "is_error", False))
    data = getattr(result, "structured_content", None)
    if isinstance(data, dict):
        data = data.get("result", data) if set(data) == {"result"} else data
        if isinstance(data, dict):
            data.setdefault("ok", not failed)  # third-party servers rarely say ok: no error means it worked
            return data
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                value = json.loads(text)
                if isinstance(value, dict):
                    value.setdefault("ok", not failed)
                    return value
                return {"ok": not failed, "result": value}
            except ValueError:
                return {"ok": not getattr(result, "is_error", False), "text": text[:1000]}
    return {"ok": not getattr(result, "is_error", False)}


_bridge = Bridge()


def bridge() -> Bridge:
    return _bridge


def register_all() -> None:
    """Start the servers and add their tools to the agent registry."""
    from voicepilot.agent.tools import Tool, add

    _bridge.start()
    for server, listed in _bridge.tools.items():
        spec = EXTERNAL.get(server)
        remote = _bridge.remote.get(server)
        domain = "services" if remote else spec["domain"] if spec else SERVERS[server][1]
        for t in listed:
            meta = t.meta or {}
            if remote:
                from voicepilot.integrations import mcp_remote

                permission = mcp_remote.permission(remote, t)
            else:
                permission = spec["permission"](t.name) if spec else str(meta.get("permission") or "read")
            schema = t.input_schema or {}
            props = schema.get("properties") or {}
            for prop in props.values():  # keep the schema small for the model
                prop.pop("title", None)
            if remote:
                _trim_schema(props)

            def run(_server=server, _name=t.name, **args):
                local = LOCAL.get((_server, _name))
                if local is not None:
                    return local(**args)
                result = _bridge.call(_server, _name, args)
                return _add_click_points(result) if _server == "kwin" else result

            def verify(_args, result):
                if "verified" in result:
                    return bool(result["verified"]), str(result.get("check") or result.get("after") or "")
                return True, ""

            description = (t.description or "").strip()
            if remote:  # text from a third-party server: label it, keep it short
                description = f"[{server} service] " + description[:300]
            add(Tool(name=f"{server}_{t.name}", domain=domain, description=description,
                     run=run, params=props, required=list(schema.get("required") or []), permission=permission,
                     verify=verify if permission != "read" else None))


def _trim_schema(node, depth: int = 0) -> None:
    """Third-party schemas can be huge: shorten descriptions and drop examples, in place."""
    if isinstance(node, dict):
        for key in ("examples", "example", "default", "$comment"):
            node.pop(key, None)
        if isinstance(node.get("description"), str):
            node["description"] = node["description"][:160]
        for value in node.values():
            if depth < 8:
                _trim_schema(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            _trim_schema(value, depth + 1)
