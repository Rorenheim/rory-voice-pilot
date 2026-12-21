"""v6 mechanisms with synthetic tools and a scripted model: no real PC state, no model."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import engine, loop, select, store
from voicepilot.agent import tools as registry
from voicepilot.agent.tools import Tool
from voicepilot.core.tasks import CancelToken


def scripted(*moves):
    """model.chat replacement: each move is (tool name, args) or a plain reply string."""
    queue = list(moves)

    def chat(messages, tools=None, schema=None, num_predict=700, timeout=120):
        move = queue.pop(0) if queue else ("finish", {"reply": "ok"})
        if isinstance(move, str):
            return {"content": move, "tool_calls": []}
        return {"content": "", "tool_calls": [{"name": move[0], "arguments": move[1]}]}
    return chat


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "t.db"))
        registry.load()
        self.calls = []
        self.fake = Tool("zz_toggle", "apps", "toggle a lamp", self._toggle, {"on": {"type": "boolean"}}, [],
                         "reversible")
        self.fake.cap = True
        self.patches = [
            mock.patch.object(capabilities, "for_groups", lambda groups: [self.fake]),
            mock.patch.object(select, "pick", lambda *a, **k: (["apps"], [])),
            mock.patch("voicepilot.agent.context.environment", lambda: {}),
            mock.patch("voicepilot.memory.retrieve", lambda *a, **k: {}),
            mock.patch("voicepilot.agent.state.snapshot", lambda *a, **k: {"session": "desktop"}),
            mock.patch("voicepilot.agent.state.digest", lambda snap: "same"),
            mock.patch.object(engine, "_conversation", lambda: ""),
            mock.patch.object(engine, "_reply", lambda req, obs, ok, outcome="": f"reply:{outcome}"),
            mock.patch.object(loop, "_choose_model", lambda snap: None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _toggle(self, on=True):
        self.calls.append(on)
        return self.result


class LoopTests(Base):
    def test_repeated_no_change_call_is_blocked(self):
        self.result = {"ok": False, "error": "lamp unreachable"}
        move = ("zz_toggle", {"on": True})
        with mock.patch("voicepilot.agent.model.chat", scripted(move, move, move, move)):
            ok, reply = loop.run("turn the lamp on", "test", CancelToken())
        self.assertEqual(self.calls, [True])  # the same failing call never runs twice
        self.assertFalse(ok)
        self.assertIn("not finished", reply)

    def test_done_refused_when_check_disagrees(self):
        self.result = {"ok": True, "changed": True}
        checks = iter([{"achieved": False, "missing": "lamp still off"}, {"achieved": True, "missing": ""},
                       {"achieved": True, "missing": ""}])
        with mock.patch.object(engine, "_goal_check", lambda *a, **k: next(checks)), \
                mock.patch.object(engine, "_changed_anything", lambda tid: True), \
                mock.patch("voicepilot.agent.model.chat", scripted(
                    ("zz_toggle", {"on": True}), ("item_done", {"summary": "on"}),
                    ("zz_toggle", {"on": False}), ("item_done", {"summary": "on now"}))):
            ok, _ = loop.run("turn the lamp on", "test", CancelToken())
        self.assertEqual(self.calls, [True, False])  # the refusal made it act again
        self.assertTrue(ok)

    def test_finish_without_acting_on_a_change_is_not_success(self):
        with mock.patch("voicepilot.agent.model.chat", scripted(("finish", {"reply": "Done, the lamp is on."}))):
            ok, reply = loop.run("turn on the lamp", "test", CancelToken())
        self.assertFalse(ok)
        self.assertEqual(self.calls, [])

    def test_more_tools_adds_a_group(self):
        seen = []
        with mock.patch.object(capabilities, "for_groups", lambda groups: seen.append(list(groups)) or [self.fake]), \
                mock.patch("voicepilot.agent.model.chat", scripted(("more_tools", {"group": "audio"}),
                                                                   ("finish", {"reply": "ok"}))):
            loop.run("what is up", "test", CancelToken())
        self.assertIn("audio", seen[-1])


class SelectTests(unittest.TestCase):
    def test_bad_groups_fall_back_and_single_item_checklist_dropped(self):
        with mock.patch("voicepilot.agent.model.json_call", lambda *a, **k: {"groups": ["nope"],
                                                                             "checklist": ["only one"]}):
            groups, checklist = select.pick("do a thing", {})
        self.assertEqual(groups, list(capabilities.GROUPS))
        self.assertEqual(checklist, [])

    def test_chain_keeps_checklist(self):
        with mock.patch("voicepilot.agent.model.json_call", lambda *a, **k: {"groups": ["web", "typing"],
                                                                             "checklist": ["open a", "type b"]}):
            self.assertEqual(select.pick("open a then type b", {}), (["web", "typing"], ["open a", "type b"]))


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        registry.load()
        self.ran = []

    def fake(self, name):
        def run(**args):
            self.ran.append((name, args))
            return {"ok": True}
        return Tool(name, "x", "", run)

    def test_minimize_dispatch_by_session(self):
        with mock.patch.dict(registry.TOOLS, {"do_window": self.fake("do_window")}):
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                r = capabilities.CAPS["window_minimize"].run(name="all")
            self.assertTrue(r.get("unsupported"))
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                capabilities.CAPS["window_minimize"].run(name="all")
        self.assertEqual(self.ran, [("do_window", {"goal": "minimize", "app": ""})])

    def test_display_tune_parses_value_in_game_mode_only(self):
        with mock.patch.dict(registry.TOOLS, {"gamescope_set_fps_limit": self.fake("gamescope_set_fps_limit")}):
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                self.assertTrue(capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60")
                                .get("unsupported"))
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60 fps")
        self.assertEqual(self.ran, [("gamescope_set_fps_limit", {"fps": 60})])

    def test_only_capabilities_are_offered(self):
        names = {t.name for t in capabilities.for_groups(list(capabilities.GROUPS))}
        self.assertFalse(any(n.startswith(("kwin_", "gamescope_", "do_")) for n in names))
        self.assertLessEqual(len(names), 72)


if __name__ == "__main__":
    unittest.main()
