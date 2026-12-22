"""Remote MCP servers (Streamable HTTP), with OAuth 2.1 sign-in, as extra Rory tools.

Servers are listed in ~/.config/voice-pilot/mcp_servers.json:
  [{"name": "notion", "url": "https://mcp.example.com/mcp", "auth": "oauth" | "none" | "bearer",
    "scope": "optional scopes", "token_env": "ENV_VAR_FOR_BEARER", "enabled": true}]

OAuth: the MCP SDK discovers the server's authorization server, registers Rory as a client (dynamic client
registration) and runs the authorization-code flow with PKCE. The sign-in page opens in the user's regular
browser; a one-shot callback listener on 127.0.0.1 receives the code. Tokens and the client registration are
kept per server in ~/.local/share/voice-pilot/mcp-auth/<name>.json (mode 0600) and refreshed by the SDK.
Tokens are never logged or sent anywhere but the server they belong to.

Sign-in is only interactive when the user asks for it (the login command, or the panel); at startup Rory
connects only to servers that need no sign-in or already have tokens.

Permissions: a remote tool is "read" only when the server marks it read-only; anything else asks first
("sensitive") unless the server entry lists it in "reversible".

python3 -m voicepilot.integrations.mcp_remote list | add NAME URL [--auth oauth|none|bearer] [--scope S]
                                              | login NAME | logout NAME | remove NAME | tools NAME
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

log = logging.getLogger("voicepilot")
logging.getLogger("mcp").setLevel(logging.CRITICAL)  # its tracebacks: what matters of them is in the health log
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "voice-pilot")
SERVERS_FILE = os.path.join(CONFIG_DIR, "mcp_servers.json")
AUTH_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                        "voice-pilot", "mcp-auth")
CALLBACK_PORT = int(os.environ.get("VP_MCP_CALLBACK_PORT", "33418"))
REDIRECT_URI = f"http://127.0.0.1:{CALLBACK_PORT}/callback"
_NAME = re.compile(r"^[a-z][a-z0-9_]{1,24}$")


# ---- server list

def servers() -> list[dict]:
    try:
        with open(SERVERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    return [s for s in data if isinstance(s, dict) and _NAME.match(str(s.get("name", ""))) and s.get("url")]


def _save_servers(items: list[dict]) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = SERVERS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=1)
    os.replace(tmp, SERVERS_FILE)


def add(name: str, url: str, auth: str = "oauth", scope: str = "") -> dict:
    if not _NAME.match(name):
        return {"ok": False, "error": "name: lowercase letters, digits, _; start with a letter"}
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" and parsed.hostname not in ("127.0.0.1", "localhost"):
        return {"ok": False, "error": "remote MCP servers must use https"}
    items = [s for s in servers() if s["name"] != name]
    items.append({"name": name, "url": url, "auth": auth, "scope": scope, "enabled": True})
    _save_servers(items)
    return {"ok": True, "name": name, "next": "login" if auth == "oauth" else "restart Rory"}


def remove(name: str) -> dict:
    _save_servers([s for s in servers() if s["name"] != name])
    logout(name)
    return {"ok": True}


# ---- token storage

def _auth_path(name: str) -> str:
    return os.path.join(AUTH_DIR, f"{name}.json")


def _read(name: str) -> dict:
    try:
        with open(_auth_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write(name: str, data: dict) -> None:
    os.makedirs(AUTH_DIR, mode=0o700, exist_ok=True)
    path = _auth_path(name)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def signed_in(name: str) -> bool:
    return bool(_read(name).get("tokens"))


def signed_in_at(name: str) -> float:
    """When the stored sign-in last changed; 0 = there is none."""
    try:
        return os.path.getmtime(_auth_path(name))
    except OSError:
        return 0.0


def logout(name: str) -> dict:
    try:
        os.remove(_auth_path(name))
    except OSError:
        pass
    return {"ok": True}


class FileTokenStorage:
    """mcp.client.auth.TokenStorage backed by a 0600 file per server."""

    def __init__(self, name: str):
        self.name = name

    async def get_tokens(self):
        from mcp.shared.auth import OAuthToken

        raw = _read(self.name).get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens) -> None:
        data = _read(self.name)
        data["tokens"] = json.loads(tokens.model_dump_json(exclude_none=True))
        _write(self.name, data)

    async def get_client_info(self):
        from mcp.shared.auth import OAuthClientInformationFull

        raw = _read(self.name).get("client")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info) -> None:
        data = _read(self.name)
        data["client"] = json.loads(client_info.model_dump_json(exclude_none=True))
        _write(self.name, data)


# ---- interactive sign-in

class _Callback:
    """One-shot listener for the OAuth redirect on 127.0.0.1."""

    def __init__(self):
        self.result: dict = {}
        self.done = threading.Event()

    def serve(self, timeout: float = 300) -> dict:
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 - http.server API
                url = urllib.parse.urlparse(self.path)
                if url.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = urllib.parse.parse_qs(url.query)
                owner.result = {k: v[0] for k, v in q.items()}
                ok = "code" in owner.result
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(("<h2>Rory: signed in. You can close this tab.</h2>" if ok else
                                  "<h2>Rory: sign-in did not finish.</h2>").encode())
                owner.done.set()

            def log_message(self, *args):  # keep codes out of the logs
                pass

        server = HTTPServer(("127.0.0.1", CALLBACK_PORT), Handler)
        server.timeout = 1
        try:
            waited = 0.0
            while not self.done.is_set() and waited < timeout:
                server.handle_request()
                waited += 1
        finally:
            server.server_close()
        return self.result


def _provider(spec: dict, interactive: bool):
    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

    callback = _Callback()
    listener: dict = {}

    async def redirect(url: str) -> None:
        if not interactive:
            raise PermissionError("needs sign-in: run the login command or use the panel")
        listener["thread"] = threading.Thread(target=lambda: listener.setdefault("r", callback.serve()),
                                              daemon=True)
        listener["thread"].start()
        print(f"Sign in to {spec['name']} in your browser. If it did not open, open:\n{url}", flush=True)
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001 - the printed link still works
            pass

    async def wait_code():
        while not callback.done.is_set():
            await asyncio.sleep(0.3)
        r = callback.result
        if "code" not in r:
            raise RuntimeError(f"sign-in failed: {r.get('error_description') or r.get('error') or 'no code'}")
        return AuthorizationCodeResult(code=r["code"], state=r.get("state"), iss=r.get("iss"))

    meta = OAuthClientMetadata(client_name="Rory (voice assistant)", redirect_uris=[REDIRECT_URI],
                               grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                               token_endpoint_auth_method="none", scope=spec.get("scope") or None)
    return OAuthClientProvider(server_url=spec["url"], client_metadata=meta, storage=FileTokenStorage(spec["name"]),
                               redirect_handler=redirect, callback_handler=wait_code)


async def open_session(stack, spec: dict, interactive: bool = False):
    """Connect one server inside an AsyncExitStack; returns (ClientSession, tools)."""
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    auth = None
    headers = {}
    kind = spec.get("auth", "oauth")
    if kind == "oauth":
        if not interactive and not signed_in(spec["name"]):
            raise PermissionError("needs sign-in: run the login command or use the panel")
        auth = _provider(spec, interactive)
    elif kind == "bearer":
        token = os.environ.get(str(spec.get("token_env") or ""), "")
        if not token:
            raise PermissionError(f"set {spec.get('token_env')} for {spec['name']}")
        headers["Authorization"] = f"Bearer {token}"
    client = await stack.enter_async_context(httpx2.AsyncClient(auth=auth, headers=headers, timeout=30,
                                                                follow_redirects=True))
    streams = await stack.enter_async_context(streamable_http_client(spec["url"], http_client=client))
    read, write = streams[0], streams[1]
    session = await stack.enter_async_context(ClientSession(read, write))
    await session.initialize()
    listed = await session.list_tools()
    return session, listed.tools


def permission(spec: dict, tool) -> str:
    ann = getattr(tool, "annotations", None)
    if ann is not None and getattr(ann, "read_only_hint", None) is True:
        return "read"
    if tool.name in set(spec.get("reversible") or []) and not getattr(ann, "destructive_hint", False):
        return "reversible"
    return "sensitive"


def login(name: str) -> dict:
    spec = next((s for s in servers() if s["name"] == name), None)
    if spec is None:
        return {"ok": False, "error": f"no server called {name}; add it first"}

    async def go():
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as stack:
            _session, tools = await open_session(stack, spec, interactive=True)
            return [t.name for t in tools]

    try:
        names = asyncio.run(go())
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "server": name, "tools": names, "next": "systemctl --user restart voice-pilot"}


def list_tools(name: str) -> dict:
    spec = next((s for s in servers() if s["name"] == name), None)
    if spec is None:
        return {"ok": False, "error": f"no server called {name}"}

    async def go():
        from contextlib import AsyncExitStack

        async with AsyncExitStack() as stack:
            _session, tools = await open_session(stack, spec)
            return [{"name": t.name, "permission": permission(spec, t), "description": (t.description or "")[:100]}
                    for t in tools]

    try:
        return {"ok": True, "tools": asyncio.run(go())}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def status() -> list[dict]:
    return [{"name": s["name"], "url": s["url"], "auth": s.get("auth", "oauth"), "enabled": s.get("enabled", True),
             "signed_in": signed_in(s["name"]) if s.get("auth", "oauth") == "oauth" else None} for s in servers()]


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "list":
        print(json.dumps(status(), indent=1))
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "add" and len(rest) >= 2:
        auth = rest[rest.index("--auth") + 1] if "--auth" in rest else "oauth"
        scope = rest[rest.index("--scope") + 1] if "--scope" in rest else ""
        out = add(rest[0], rest[1], auth, scope)
    elif cmd == "login" and rest:
        out = login(rest[0])
    elif cmd == "logout" and rest:
        out = logout(rest[0])
    elif cmd == "remove" and rest:
        out = remove(rest[0])
    elif cmd == "tools" and rest:
        out = list_tools(rest[0])
    else:
        print(__doc__)
        return 2
    print(json.dumps(out, indent=1))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
