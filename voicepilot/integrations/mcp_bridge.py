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
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CALL_TIMEOUT_S = 30


class Bridge:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.sessions: dict = {}
        self.tools: dict[str, list] = {}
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
            self.ready.set()
            await asyncio.Event().wait()  # keep the sessions open

    def call(self, server: str, tool: str, args: dict) -> dict:
        client = self.sessions.get(server)
        if client is None or self.loop is None:
            return {"ok": False, "status": "unsupported", "reason": f"the {server} MCP server is not running"}
        future: Future = asyncio.run_coroutine_threadsafe(client.call_tool(tool, args), self.loop)
        from voicepilot.core.tasks import abandonable

        result = abandonable(future.result, CALL_TIMEOUT_S)
        return _decode(result)


def _decode(result) -> dict:
    data = getattr(result, "structured_content", None)
    if isinstance(data, dict):
        data = data.get("result", data) if set(data) == {"result"} else data
        if isinstance(data, dict):
            return data
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            try:
                value = json.loads(text)
                return value if isinstance(value, dict) else {"ok": True, "result": value}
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
        domain = SERVERS[server][1]
        for t in listed:
            meta = t.meta or {}
            permission = str(meta.get("permission") or "read")
            schema = t.input_schema or {}
            props = schema.get("properties") or {}
            for prop in props.values():  # keep the schema small for the model
                prop.pop("title", None)

            def run(_server=server, _name=t.name, **args):
                return _bridge.call(_server, _name, args)

            def verify(_args, result):
                if "verified" in result:
                    return bool(result["verified"]), str(result.get("check") or result.get("after") or "")
                return True, ""

            add(Tool(name=f"{server}_{t.name}", domain=domain, description=(t.description or "").strip(),
                     run=run, params=props, required=list(schema.get("required") or []), permission=permission,
                     verify=verify if permission != "read" else None))
