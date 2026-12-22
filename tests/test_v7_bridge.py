"""The MCP bridge: Rory's own tools in-process, external servers reconnecting, honest verification."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import asyncio
import threading
import time
import types
import unittest
from unittest import mock

from voicepilot.agent import tools as registry
from voicepilot.agent.tools import Tool
from voicepilot.control import session
from voicepilot.integrations import mcp_bridge as b


class Dropped(Exception):
    pass


class FakeSession:
    def __init__(self, fail: int = 0):
        self.calls, self.fail = [], fail

    async def call_tool(self, tool, args):
        self.calls.append((tool, args))
        if self.fail:
            self.fail -= 1
            raise Dropped("pipe closed")
        return types.SimpleNamespace(is_error=False, structured_content={"value": len(self.calls)}, content=[])


class BridgeTests(unittest.TestCase):
    def bridge(self, sessions, wanted=lambda: True):
        br = b.Bridge()
        opened = []

        async def connect(_stack):
            opened.append(1)
            return sessions[min(len(opened), len(sessions)) - 1], []
        br.links["x"] = b.Link("x", connect, wanted)
        br.loop = asyncio.new_event_loop()
        threading.Thread(target=br._run, daemon=True).start()
        self.addCleanup(lambda: br.loop.call_soon_threadsafe(br.loop.stop))
        br.links["x"].settled.wait(5)
        return br, opened

    def test_read_is_sent_again_after_a_reconnect(self):
        first, second = FakeSession(fail=1), FakeSession()
        br, opened = self.bridge([first, second])
        self.assertTrue(br.call("x", "look", {}, read_only=True)["ok"])
        self.assertEqual((len(opened), len(first.calls), len(second.calls)), (2, 1, 1))

    def test_change_is_never_sent_twice(self):
        first, second = FakeSession(fail=1), FakeSession()
        br, _ = self.bridge([first, second])
        r = br.call("x", "click", {})
        self.assertFalse(r["ok"])
        self.assertIn("check whether it happened", r["reason"])
        self.assertEqual(second.calls, [])
        end = time.monotonic() + 5
        while not br.available("x") and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(br.call("x", "click", {})["ok"])  # the next call finds it reconnected

    def test_connects_when_it_becomes_wanted(self):
        want = [False]
        br, opened = self.bridge([FakeSession()], wanted=lambda: want[0])
        self.assertFalse(br.available("x"))
        self.assertEqual(opened, [])
        want[0] = True
        r = br.call("x", "look", {}, read_only=True)
        self.assertTrue(r["ok"], r)

    def test_own_tools_need_no_connection(self):
        with mock.patch.dict(registry.TOOLS, clear=True):
            b._register_own()
            self.assertIn("steam_get_client_state", registry.TOOLS)
            tool = registry.TOOLS["gamescope_set_vrr"]
            with mock.patch("voicepilot.integrations.gamescope_mcp.server._active", return_value=False):
                self.assertEqual(tool.run(enabled=True)["outcome"], "unavailable")

    def test_accepted_without_feedback_is_not_a_failure(self):
        self.assertEqual(b._verify({}, {"ok": True, "verified": None, "check": "no read-back"}), (None, "no read-back"))
        self.assertEqual(b._verify({}, {"ok": True, "verified": False})[0], False)


class ShadowTests(unittest.TestCase):
    def test_import_order_does_not_matter(self):
        for order in ("raw first", "cap first"):
            raw, cap = Tool("zz_same", "x", "raw", dict), Tool("zz_same", "x", "cap", dict)
            cap.cap = True
            with mock.patch.dict(registry.TOOLS), mock.patch.dict(registry.SHADOWED):
                for t in ((raw, cap) if order == "raw first" else (cap, raw)):
                    registry.add(t)
                self.assertIs(registry.TOOLS["zz_same"], cap, order)
                self.assertIs(registry.SHADOWED["zz_same"], raw, order)


class SessionTests(unittest.TestCase):
    """pid -> (parent, name, command line)"""
    def check(self, procs):
        with mock.patch.multiple(session, _user_pids=lambda: list(procs), _ppid=lambda p: procs.get(p, (None,))[0],
                                 _proc_name=lambda p: procs.get(p, (0, ""))[1],
                                 _cmdline=lambda p: procs.get(p, (0, "", ""))[2]):
            return session.session()

    def test_game_mode(self):
        self.assertEqual(self.check({10: (1, "gamescope-sessi", "sh"), 11: (10, "gamescope", "gamescope --steam -e"),
                                     12: (11, "steam", "steam -gamepadui")}), "gamescope")

    def test_nested_from_a_launch_option(self):
        self.assertEqual(self.check({5: (1, "kwin_wayland", "kwin"), 12: (1, "steam", "steam"),
                                     13: (12, "reaper", "reaper"), 14: (13, "gamescope", "gamescope -W 1920 -- game")}),
                         "desktop")

    def test_nested_started_by_hand(self):
        self.assertEqual(self.check({5: (1, "kwin_wayland", "kwin"), 14: (1, "gamescope", "gamescope -- vkcube")}),
                         "desktop")


if __name__ == "__main__":
    unittest.main()
