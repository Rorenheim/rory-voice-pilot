"""Tools from Rory's own servers and from external MCP servers, in one registry.

Steam and Gamescope are Rory's own code, so their tools run in this process: no child process to
die, no pipe to hang on. The same modules still run as stand-alone MCP servers for other clients
(python3 -m voicepilot.integrations.steam_mcp.server).

External servers (kwin-mcp, and remote ones the user added) are supervised: each has its own task
on one background event loop that connects, watches for a lost connection and reconnects. When it can't,
core/health.py says when to try again. kwin-mcp is connected only while the KDE desktop is live, so switching between Game Mode
and the desktop works without restarting Rory.

Each tool's permission class comes from its meta ("read" / "reversible" / "sensitive" / "blocked").
A set tool reports "verified": True (read back from the system), False (it did not take) or None
(accepted, but nothing reports the effect).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout

from voicepilot.core import health
from voicepilot.core.outcome import failed, unavailable, unclear
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")

# Rory's own servers: name -> (module, tool domain). They run in this process.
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
# These read the accessibility bus, and kwin-mcp's helper crashes when that is gone.
KWIN_TREE = {"accessibility_tree", "list_windows", "find_ui_elements", "wait_for_element", "invoke_ui_action"}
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


# Input tools use the daemon's own virtual devices (one keyboard and pad, already known to Steam).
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
    """The KDE Plasma Wayland desktop is what is on screen right now (asked again on every check)."""
    try:
        from voicepilot.control import session

        if session.session() != "desktop":
            return False
        env = session.env()
    except Exception:  # noqa: BLE001
        return False
    return env.get("XDG_SESSION_TYPE") == "wayland" and "KDE" in env.get("XDG_CURRENT_DESKTOP", "")


def _external_wanted(name: str) -> bool:
    import shutil

    from voicepilot.core import config

    spec = EXTERNAL[name]
    if name == "kwin" and (str(config.load().get("kwin_mcp", "auto")) == "off" or not _kde_wayland()):
        return False
    return bool(shutil.which(spec["command"]))


ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALL_TIMEOUT_S = 30
WATCH_S = 15            # how often an idle connection checks whether it is still wanted


class Link:
    """One external server: its live session, and the switches its supervising task listens to."""

    def __init__(self, name: str, connect, wanted, changed=None):
        self.name, self.connect, self.wanted = name, connect, wanted
        self.changed = changed or (lambda: None)  # another value means a new try may work at once (a sign-in)
        self.session = None
        self.tools: list = []
        self.settled = threading.Event()    # the first attempt is over (connected, failed or not wanted)
        self.up = threading.Event()
        self.lost: asyncio.Event | None = None
        self.wake: asyncio.Event | None = None


class Bridge:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.links: dict[str, Link] = {}
        self.remote: dict[str, dict] = {}  # name -> server entry, for connected remote (HTTP) servers
        self.thread: threading.Thread | None = None
        self.on_tools = None               # called with (name, tools) whenever a server connects

    def start(self) -> None:
        if self.thread is not None:
            return
        for name in EXTERNAL:
            self.links[name] = Link(name, lambda stack, n=name: self._open_external(stack, n),
                                    lambda n=name: _external_wanted(n))
        for spec in self._remote_specs():
            if spec["name"] not in self.links:
                self.links[spec["name"]] = Link(spec["name"], lambda stack, s=spec: self._open_remote(stack, s),
                                                lambda: True, lambda n=spec["name"]: self._signed_in(n))
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True, name="mcp-bridge")
        self.thread.start()
        deadline = time.monotonic() + 20
        for link in self.links.values():
            link.settled.wait(max(0.0, deadline - time.monotonic()))

    def _remote_specs(self) -> list[dict]:
        try:
            from voicepilot.integrations import mcp_remote

            return [s for s in mcp_remote.servers() if s.get("enabled", True)]
        except Exception:  # noqa: BLE001 - remote servers are optional
            log.exception("mcp: the list of remote servers could not be read")
            return []

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        for link in self.links.values():
            self.loop.create_task(self._supervise(link))
        self.loop.run_forever()

    async def _supervise(self, link: Link) -> None:
        """Keep one server connected while it is wanted. Connect and close happen in this one task, which
        the MCP client's cancel scopes require."""
        from contextlib import AsyncExitStack

        link.lost, link.wake = asyncio.Event(), asyncio.Event()
        drops = 0  # connections in a row that were lost soon after they opened
        while True:
            link.wake.clear()
            if not await asyncio.to_thread(link.wanted):
                link.settled.set()
                await self._pause(link.wake, WATCH_S)
                continue
            try:
                async with AsyncExitStack() as stack:
                    link.session, link.tools = await asyncio.wait_for(link.connect(stack), 20)
                    link.lost.clear()
                    health.worked(link.name)
                    opened = time.monotonic()
                    if self.on_tools is not None:
                        await asyncio.to_thread(self.on_tools, link.name, link.tools)
                    link.up.set()
                    link.settled.set()
                    log.info("mcp: %s ready with %d tools", link.name, len(link.tools))
                    while not link.lost.is_set():
                        await self._pause(link.lost, WATCH_S)
                        if not link.lost.is_set() and not await asyncio.to_thread(link.wanted):
                            log.info("mcp: %s closed, it is not needed in this session", link.name)
                            break
                    drops = drops + 1 if time.monotonic() - opened < 30 and link.lost.is_set() else 0
                    if drops > 2:
                        health.failed(link.name, "the connection keeps dropping")
            except (asyncio.CancelledError, GeneratorExit, KeyboardInterrupt, SystemExit):
                raise  # Rory is shutting down: that is not the server's failure
            except BaseException as exc:  # noqa: BLE001 - anyio reports a dead child as an exception group
                cause = _root(exc)
                if isinstance(cause, PermissionError):  # signing in needs the user
                    health.failed(link.name, str(cause) or health.SIGN_IN, sign_in=True)
                else:
                    health.failed(link.name, f"{type(cause).__name__}: {cause}")
            finally:
                link.session = None
                link.up.clear()
                link.settled.set()
            await self._until_worth_it(link)

    async def _until_worth_it(self, link: Link) -> None:
        """Wait as long as health says, or until something changed that makes a new try sensible."""
        before = link.changed()
        while not health.usable(link.name):
            left = next((d["next_try_s"] for d in health.report() if d["name"] == link.name), 0)
            await self._pause(link.wake, max(0.2, min(left, WATCH_S)))
            if link.changed() != before:
                health.clear(link.name)

    @staticmethod
    def _signed_in(name: str) -> float:
        from voicepilot.integrations import mcp_remote

        return mcp_remote.signed_in_at(name)

    @staticmethod
    async def _pause(event: asyncio.Event, seconds: float) -> None:
        try:
            await asyncio.wait_for(event.wait(), seconds)
        except (asyncio.TimeoutError, TimeoutError):
            pass

    async def _open_external(self, stack, name: str):
        import shutil

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        from voicepilot.control import session as live

        spec = EXTERNAL[name]
        # The full path: the live session's PATH, used below, doesn't know the folder Rory was built in.
        params = StdioServerParameters(command=shutil.which(spec["command"]) or spec["command"], args=list(spec["args"]), env=live.env())
        read, write = await stack.enter_async_context(stdio_client(params))
        client = await stack.enter_async_context(ClientSession(read, write))
        await client.initialize()
        if spec.get("init"):
            tool, args = spec["init"]
            result = await client.call_tool(tool, args)
            if getattr(result, "is_error", False):
                raise RuntimeError(_decode(result).get("text") or f"{tool} failed")
        listed = await client.list_tools()
        return client, [t for t in listed.tools if spec["permission"](t.name)]

    async def _open_remote(self, stack, spec: dict):
        from voicepilot.integrations import mcp_remote

        session, tools = await mcp_remote.open_session(stack, spec)
        self.remote[spec["name"]] = spec
        return session, tools

    def available(self, server: str) -> bool:
        link = self.links.get(server)
        return link is not None and link.session is not None

    def _signal(self, event: asyncio.Event | None) -> None:
        if event is not None and self.loop is not None:
            self.loop.call_soon_threadsafe(event.set)

    def call(self, server: str, tool: str, args: dict, read_only: bool = False) -> dict:
        """One call. A lost connection is re-opened; only a read-only call is then sent again, because a
        change may have happened before the connection dropped."""
        if server == "kwin" and tool in KWIN_TREE:
            from voicepilot.integrations import a11y

            if not a11y.alive():
                return unavailable(a11y.GONE)
        link = self.links.get(server)
        if link is None or self.loop is None:
            return unavailable(f"the {server} MCP server is not running")
        from voicepilot.core.tasks import abandonable

        for attempt in (0, 1):
            session = link.session
            if session is None and health.usable(server):  # connecting right now, or just dropped
                self._signal(link.wake)
                link.up.wait(6)
                session = link.session
            if session is None:
                why = health.why(server)
                return unavailable(f"{server} is not connected" + (f" ({why})" if why else ""))
            future: Future = asyncio.run_coroutine_threadsafe(session.call_tool(tool, args), self.loop)
            try:
                return _decode(abandonable(future.result, CALL_TIMEOUT_S))
            except (TimeoutError, FutureTimeout):
                future.cancel()
                link.session = None
                link.up.clear()
                self._signal(link.lost)
                why = f"{server} did not answer in {CALL_TIMEOUT_S} s"
                return failed(why, retry=True) if read_only else unclear(why)
            except Cancelled:
                future.cancel()
                raise
            except Exception as exc:  # noqa: BLE001 - the connection is gone
                log.warning("mcp: %s.%s failed: %s", server, tool, type(exc).__name__)
                link.session = None
                link.up.clear()
                self._signal(link.lost)
                if not read_only or attempt:
                    why = f"the connection to {server} dropped during {tool}"
                    return failed(why, retry=True) if read_only else unclear(why)
        return unavailable(f"{server} is not reachable")


def _root(exc: BaseException) -> BaseException:
    """The error inside the exception groups the MCP client wraps around it. A missing sign-in counts first."""
    if not isinstance(exc, BaseExceptionGroup):
        cause = exc.__cause__
        return cause if isinstance(cause, PermissionError) else exc
    inner = [_root(e) for e in exc.exceptions]
    return next((e for e in inner if isinstance(e, PermissionError)), inner[0])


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


def _verify(_args, result):
    """The server already read the state back: pass its answer on. None = accepted, effect not reported."""
    if "verified" in result:
        v = result["verified"]
        return (None if v is None else bool(v)), str(result.get("check") or result.get("after") or "")
    return True, ""


def _local_runner(module, name: str):
    import inspect

    fn = getattr(module, name)
    if not inspect.iscoroutinefunction(fn):
        return fn

    def run(**args):
        from voicepilot.core.tasks import abandonable

        return abandonable(lambda: asyncio.run(fn(**args)))
    return run


def _register(server: str, domain: str, listed: list, permission, runner, describe=None, available=None,
              service: str = "") -> None:
    from voicepilot.agent import schemas
    from voicepilot.agent.tools import Tool, add

    def one(t) -> None:
        schema = t.input_schema or {}
        props = schemas.inline(schema.get("properties") or {}, schema)  # the definitions don't travel with a tool
        for prop in props.values():  # keep the schema small for the model
            prop.pop("title", None)
        allowed = permission(t)
        text = (t.description or "").strip()
        add(Tool(name=f"{server}_{t.name}", domain=domain, description=describe(text, props) if describe else text,
                 run=runner(t.name, allowed), params=props, required=list(schema.get("required") or []),
                 permission=allowed, verify=_verify if allowed != "read" else None, available=available,
                 service=service))

    for t in listed:
        try:
            one(t)
        except Exception:  # noqa: BLE001 - one odd tool must not take the server's others down
            log.exception("tools: %s_%s left out", server, getattr(t, "name", "?"))


def _register_own() -> None:
    import importlib

    for server, (path, domain) in SERVERS.items():
        try:
            module = importlib.import_module(path)
            listed = asyncio.run(module.server.list_tools())
        except Exception:  # noqa: BLE001 - one broken server must not take the others down
            log.exception("tools: %s failed to load", server)
            continue
        _register(server, domain, listed, lambda t: str((t.meta or {}).get("permission") or "read"),
                  lambda name, _p, s=server, m=module: LOCAL.get((s, name)) or _local_runner(m, name))


def _register_external(name: str, listed: list) -> None:
    """A server connected (or came back, maybe with other tools): put its tools in the registry."""
    def runner(tool, permission):
        def run(**args):
            result = _bridge.call(name, tool, args, read_only=permission == "read")
            return _add_click_points(result) if name == "kwin" else result
        return run

    def available():
        return _bridge.available(name)

    remote = _bridge.remote.get(name)
    if remote is None:
        spec = EXTERNAL[name]
        _register(name, spec["domain"], listed, lambda t: spec["permission"](t.name), runner, available=available,
                  service=name)
        return
    from voicepilot.integrations import mcp_remote

    def describe(text, props):  # text from a third-party server: label it, keep it short
        _trim_schema(props)
        return f"[{name} service] " + text[:300]
    _register(name, "services", listed, lambda t: mcp_remote.permission(remote, t), runner, describe, available, name)
    capabilities = sys.modules.get("voicepilot.capabilities")
    if capabilities is not None:  # otherwise still loading: tools.load() installs them at the end
        capabilities.install()


def register_all() -> None:
    """Add Rory's own tools, then connect the external servers and add theirs."""
    _register_own()
    _bridge.on_tools = _register_external
    _bridge.start()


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
