"""Remote MCP config, token storage and the OAuth redirect listener (no network beyond 127.0.0.1)."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import asyncio
import importlib
import os
import stat
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock


class RemoteMcp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": os.path.join(self.tmp.name, "c"),
                                                "XDG_DATA_HOME": os.path.join(self.tmp.name, "d"),
                                                "VP_MCP_CALLBACK_PORT": "33499"})
        self.env.start()
        from voicepilot.integrations import mcp_remote

        self.m = importlib.reload(mcp_remote)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_add_requires_https_and_a_clean_name(self):
        self.assertFalse(self.m.add("Bad Name", "https://x.example/mcp")["ok"])
        self.assertFalse(self.m.add("svc", "http://x.example/mcp")["ok"])
        self.assertTrue(self.m.add("svc", "https://x.example/mcp")["ok"])
        self.assertEqual([s["name"] for s in self.m.servers()], ["svc"])
        self.m.remove("svc")
        self.assertEqual(self.m.servers(), [])

    def test_tokens_round_trip_in_a_private_file(self):
        from mcp.shared.auth import OAuthToken

        store = self.m.FileTokenStorage("svc")
        asyncio.run(store.set_tokens(OAuthToken(access_token="secret", token_type="Bearer", refresh_token="r")))
        got = asyncio.run(store.get_tokens())
        self.assertEqual(got.access_token, "secret")
        mode = stat.S_IMODE(os.stat(self.m._auth_path("svc")).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertTrue(self.m.signed_in("svc"))
        self.m.logout("svc")
        self.assertFalse(self.m.signed_in("svc"))

    def test_unsigned_oauth_server_is_skipped_without_a_browser(self):
        spec = {"name": "svc", "url": "https://x.example/mcp", "auth": "oauth"}

        async def go():
            from contextlib import AsyncExitStack

            async with AsyncExitStack() as stack:
                await self.m.open_session(stack, spec, interactive=False)
        with mock.patch("webbrowser.open") as opened:
            with self.assertRaises(PermissionError):
                asyncio.run(go())
        opened.assert_not_called()

    def test_callback_listener_gets_the_code(self):
        cb = self.m._Callback()
        t = threading.Thread(target=cb.serve, kwargs={"timeout": 10}, daemon=True)
        t.start()
        time.sleep(0.3)
        urllib.request.urlopen(f"http://127.0.0.1:33499/callback?code=abc&state=xyz", timeout=5).read()
        t.join(5)
        self.assertEqual(cb.result, {"code": "abc", "state": "xyz"})

    def test_permission_defaults_to_asking(self):
        from mcp.types import Tool, ToolAnnotations

        ro = Tool(name="a", input_schema={"type": "object"}, annotations=ToolAnnotations(read_only_hint=True))
        rw = Tool(name="b", input_schema={"type": "object"})
        self.assertEqual(self.m.permission({}, ro), "read")
        self.assertEqual(self.m.permission({}, rw), "sensitive")
        self.assertEqual(self.m.permission({"reversible": ["b"]}, rw), "reversible")


if __name__ == "__main__":
    unittest.main()
