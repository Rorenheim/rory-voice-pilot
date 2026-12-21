"""v3 Task Engine behaviour with a scripted model and test tools (no Ollama, no real system)."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot.agent import context, engine, store, tools
from voicepilot.agent.tools import Tool
from voicepilot.core.tasks import CancelToken, Cancelled


def call(name, **args):
    return {"content": "", "tool_calls": [{"name": name, "arguments": args}]}


class FakeModel:
    """Plans, executor turns and goal verdicts are consumed in order; running out is a test failure."""

    def __init__(self, plan, turns, goals=(), replans=()):
        self.plan, self.turns, self.goals, self.replans = list(plan), list(turns), list(goals), list(replans)
        self.executor_calls = 0

    def json_call(self, messages, schema, num_predict=700):
        props = schema.get("properties") or {}
        if "achieved" in props:
            return self.goals.pop(0) if self.goals else {"achieved": True, "missing": ""}
        system = messages[0]["content"]
        if system == engine.PLANNER:
            return {"steps": self.plan}
        return {"steps": self.replans.pop(0) if self.replans else []}

    def chat(self, messages, tools=None, schema=None, num_predict=700):
        if messages[0]["content"] == engine.REPLY:
            return {"content": "reply", "tool_calls": []}
        self.executor_calls += 1
        if not self.turns:
            raise AssertionError("the executor was asked for more turns than scripted")
        return self.turns.pop(0)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "rory.db"))
        from voicepilot.core import config as _config

        real_load = _config.load
        self._engine_mode = mock.patch.object(_config, "load", lambda: dict(real_load(), engine="plan"))
        self._engine_mode.start()  # these tests cover the plan-then-steps engine
        self.calls = []
        self.saved = dict(tools.TOOLS)
        tools.TOOLS.clear()
        self.state = {"mode": "desktop"}

        def send(text):
            self.calls.append(("send", text))
            return {"ok": True, "sent": text}

        def read():
            self.calls.append(("read",))
            return {"ok": True, "value": 1}

        def change(value):
            self.calls.append(("change", value))
            return {"ok": True, "after": value, "verified": True}

        def tab():
            self.calls.append(("tab",))
            if self.state["mode"] != "big":
                return {"ok": False, "status": "unsupported", "reason": "switch mode first"}
            return {"ok": True}

        def mode():
            self.calls.append(("mode",))
            self.state["mode"] = "big"
            return {"ok": True, "after": "big", "verified": True}

        for t in (Tool("t_send", "test", "Send a message.", send, {"text": {"type": "string"}}, ["text"],
                       permission="sensitive"),
                  Tool("t_read", "test", "Read the state.", read),
                  Tool("t_change", "test", "Change the value.", change, {"value": {"type": "string"}}, ["value"],
                       permission="reversible"),
                  Tool("t_tab", "test", "Open the tab.", tab),
                  Tool("t_mode", "test", "Switch mode.", mode, permission="reversible")):
            tools.add(t)
        patches = [mock.patch.object(context, "environment", return_value={}),
                   mock.patch.object(context, "domains", return_value=["test"]),
                   mock.patch.object(tools, "load", return_value=None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._engine_mode.stop()
        tools.TOOLS.clear()
        tools.TOOLS.update(self.saved)
        self.tmp.cleanup()

    def run_with(self, fake, request, task_id=None):
        with mock.patch.object(engine.model, "json_call", fake.json_call), \
                mock.patch.object(engine.model, "chat", fake.chat):
            return engine.run(request, "test", CancelToken(), task_id=task_id)

    def test_sensitive_call_waits_then_runs_exactly_the_approved_call(self):
        fake = FakeModel(["send hi"], [call("t_send", text="hi")])
        ok, reply = self.run_with(fake, "send hi")
        self.assertTrue(ok)
        self.assertIn("May I send a message?", reply)
        self.assertEqual(self.calls, [])
        waiting = engine.pending_approval()
        self.assertEqual(waiting["kind"], "approval")
        self.assertTrue(engine.answer(waiting["task_id"], True, "yes"))
        ok, _ = self.run_with(fake, "send hi", task_id=waiting["task_id"])
        self.assertTrue(ok)
        self.assertEqual(self.calls, [("send", "hi")])
        self.assertEqual(fake.executor_calls, 1, "the approved call must run without asking the model again")
        self.assertEqual(engine.get(waiting["task_id"])["status"], "done")
        self.assertIsNone(engine.pending_approval())

    def test_approved_sensitive_call_is_not_repeated_after_a_replan(self):
        fake = FakeModel(["send hi"], [call("t_send", text="hi"), call("t_send", text="hi again"),
                                       call("step_done", summary="already sent")],
                         goals=[{"achieved": False, "missing": "no reply yet"}, {"achieved": True, "missing": ""}],
                         replans=[["send it again"]])
        self.run_with(fake, "send hi")
        waiting = engine.pending_approval()
        engine.answer(waiting["task_id"], True, "yes")
        self.run_with(fake, "send hi", task_id=waiting["task_id"])
        self.assertEqual(self.calls, [("send", "hi")])
        self.assertIsNone(engine.pending_approval(), "it must not ask a second time either")

    def test_declined_call_is_not_made(self):
        fake = FakeModel(["send hi"], [call("t_send", text="hi")])
        self.run_with(fake, "send hi")
        waiting = engine.pending_approval()
        engine.answer(waiting["task_id"], False, "no")
        ok, _ = self.run_with(fake, "send hi", task_id=waiting["task_id"])
        self.assertFalse(ok)
        self.assertEqual(self.calls, [])

    def test_goal_check_plans_the_missing_part(self):
        fake = FakeModel(["read the state"], [call("t_read"), call("step_done", summary="read it"),
                                              call("t_change", value="5"), call("step_done", summary="changed")],
                         goals=[{"achieved": False, "missing": "the value was not changed"},
                                {"achieved": True, "missing": ""}],
                         replans=[["change the value to 5"]])
        ok, _ = self.run_with(fake, "set the value to 5")
        self.assertTrue(ok)
        self.assertIn(("change", "5"), self.calls)

    def test_not_achieved_is_not_reported_as_success(self):
        fake = FakeModel(["read the state"], [call("t_read"), call("step_done", summary="read it")],
                         goals=[{"achieved": False, "missing": "nothing was changed"}] * 4, replans=[[]])
        ok, _ = self.run_with(fake, "set the value to 5")
        self.assertFalse(ok)

    def test_question_answered_by_reads_skips_the_goal_check(self):
        fake = FakeModel(["read the state"], [call("t_read"), call("step_done", summary="value is 1")],
                         goals=[{"achieved": False, "missing": "should not be asked"}])
        ok, _ = self.run_with(fake, "show me the state")
        self.assertTrue(ok)
        self.assertEqual(len(fake.goals), 1, "a pure question must not go through the goal check")

    def test_remembered_never_rule_removes_the_tool(self):
        from voicepilot import memory

        memory.add_procedure("quiet", "test", ["send"], ["tell the user"], ["never send a message"])
        fake = FakeModel(["send hi"], [call("step_failed", reason="not allowed")], replans=[[]])
        with mock.patch.object(memory, "retrieve", lambda *a, **k: {
                "procedures": [{"name": "quiet", "scope": "test", "steps": [], "constraints": ["never send a message"]}],
                "preferences": [], "episodes": []}):
            self.run_with(fake, "send hi")
        offered = next(e["data"]["tools"] for e in engine.get(engine.recent(1)[0]["id"])["events"] if e["kind"] == "context")
        self.assertNotIn("t_send", offered)
        self.assertIn("t_read", offered)
        self.assertEqual(self.calls, [])

    def test_failed_call_can_be_retried_after_a_change(self):
        fake = FakeModel(["open the tab"], [call("t_tab"), call("t_mode"), call("t_tab"),
                                            call("step_done", summary="tab open")])
        ok, _ = self.run_with(fake, "open the tab")
        self.assertTrue(ok)
        self.assertEqual([c[0] for c in self.calls], ["tab", "mode", "tab"])

    def test_cancelled_task_is_marked(self):
        fake = FakeModel(["read"], [call("t_read"), call("step_done", summary="x")])
        token = CancelToken()
        token.set("test")
        with mock.patch.object(engine.model, "json_call", fake.json_call), \
                mock.patch.object(engine.model, "chat", fake.chat):
            with self.assertRaises(Cancelled):
                engine.run("read", "test", token)
        self.assertEqual(engine.recent(1)[0]["status"], "cancelled")


class GatingTest(unittest.TestCase):
    def tools(self, *names):
        return [Tool(n, "game", n, lambda: {}) for n in names]

    def test_lifecycle_tools_need_the_words(self):
        all_ = self.tools("do_open_game", "steam_launch", "audio_restart_services", "t_read")

        def names(text):
            return [t.name for t in context.gate_lifecycle(text, all_)]
        self.assertEqual(names("set Deadlock launch options to -novid"), ["t_read"])
        self.assertEqual(names("open deadlock"), ["do_open_game", "steam_launch", "t_read"])
        self.assertEqual(names("Deadlock has no sound, fix it"), ["audio_restart_services", "t_read"])
        self.assertEqual(names("remember that I like to start deadlock muted"), ["t_read"])

    def test_teaching_is_recognised(self):
        self.assertTrue(context.is_teaching("remember that I prefer 120 fps in Deadlock"))
        self.assertTrue(context.is_teaching("from now on check routing first"))
        self.assertFalse(context.is_teaching("limit fps to 120"))


if __name__ == "__main__":
    unittest.main()
