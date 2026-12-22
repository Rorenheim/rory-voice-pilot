"""How a tool call ends (core/outcome.py), which services are down (core/health.py), and Tool.call(), which joins them."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot.agent.tools import Tool
from voicepilot.core import health, outcome
from voicepilot.core.tasks import Cancelled


def tool(run, **about):
    return Tool("thing", "system", "A thing.", run, {}, [], "reversible", **about)


class Outcomes(unittest.TestCase):
    def test_every_result_gets_exactly_one(self):
        for raw, kind in (({"ok": True}, "done"), ({}, "done"), ("text", "done"), (False, "failed"),
                          ({"ok": False, "error": "x"}, "failed"), ({"ok": True, "verified": False}, "unverified"),
                          ({"outcome": "nonsense", "ok": False}, "failed"), (outcome.declined("no"), "declined")):
            result = outcome.settle(raw)
            self.assertEqual((result["outcome"], result["ok"]), (kind, kind == "done"), raw)

    def test_the_wording_decides_nothing(self):
        for text in ("not available", "timed out", "unsupported", "declined by the user"):
            result = tool(lambda t=text: {"ok": False, "error": t}).call({})
            self.assertEqual((result["outcome"], result.get("retry")), ("failed", None), text)

    def test_only_a_brief_error_is_worth_another_try(self):
        def boom(error):
            def run():
                raise error
            t = tool(run)
            t.permission = "read"
            return t.call({})
        self.assertTrue(boom(TimeoutError("slow"))["retry"])
        self.assertNotIn("retry", boom(ValueError("bad")))

    def test_a_change_that_timed_out_is_unclear_unless_it_never_left(self):
        def boom(error, **about):
            return tool(mock.Mock(side_effect=error), **about).call({})
        for error in (TimeoutError("slow"), ConnectionResetError("gone")):
            result = boom(error)
            self.assertEqual((result["outcome"], result["ok"], result.get("retry")), ("unclear", False, None))
        self.assertEqual(boom(ConnectionRefusedError("nobody there"))["outcome"], "failed")
        self.assertTrue(boom(ConnectionRefusedError("nobody there"))["retry"])

    def test_reading_back_settles_an_unclear_change(self):
        for good, kind, again in ((True, "done", None), (False, "failed", True), (None, "unclear", None)):
            result = tool(mock.Mock(side_effect=TimeoutError("slow")), verify=lambda _a, _r, g=good: (g, "seen")).call({})
            self.assertEqual((result["outcome"], result["ok"], result.get("retry")), (kind, good is True, again))

    def test_a_crash_is_a_failed_step_and_a_stop_is_a_stop(self):
        self.assertEqual(tool(lambda: 1 / 0).call({})["outcome"], "failed")
        self.assertEqual(tool(lambda: {}).call({"extra": 1})["outcome"], "failed")
        with self.assertRaises(Cancelled):
            tool(mock.Mock(side_effect=Cancelled())).call({})

    def test_what_does_not_show_is_unverified(self):
        for good, kind in ((True, "done"), (False, "unverified"), (None, "done")):
            self.assertEqual(tool(lambda: {"ok": True}, verify=lambda _a, _r, g=good: (g, "seen")).call({})["outcome"], kind)


class Health(unittest.TestCase):
    def setUp(self):
        health.reset()
        self.addCleanup(health.reset)
        self.now = 1000.0
        patch = mock.patch.object(health.time, "monotonic", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)

    def test_waits_grow_and_one_outage_is_one_line(self):
        with self.assertLogs("voicepilot", "INFO") as logs:
            waits = [health.failed("notion", "refused") for _ in range(8)]
            health.worked("notion")
        self.assertEqual(waits, [2, 10, 60, 300, 900, 3600, 3600, 3600])
        self.assertEqual(len(logs.output), 2, logs.output)  # down, back

    def test_a_down_service_is_left_alone_until_its_time(self):
        run = mock.Mock(return_value={"ok": True})
        t = tool(run, service="notion")
        health.failed("notion", "refused")
        self.assertFalse(t.usable())
        result = t.call({})
        self.assertEqual(result["outcome"], "unavailable")
        self.assertIn("refused", result["reason"])
        run.assert_not_called()
        self.now += 3
        self.assertTrue(t.usable())
        self.assertEqual(t.call({})["outcome"], "done")

    def test_signing_in_wakes_it_at_once(self):
        self.assertEqual(health.failed("notion", health.SIGN_IN, sign_in=True), 3600)
        self.assertTrue(health.report()[0]["sign_in"])
        health.clear("notion")
        self.assertTrue(health.usable("notion"))

    def test_the_status_says_what_is_down(self):
        health.failed("notion", "refused")
        self.now += 1
        self.assertEqual(health.report(), [{"name": "notion", "why": "refused", "failures": 1, "sign_in": False,
                                            "down_for_s": 1, "next_try_s": 1}])


if __name__ == "__main__":
    unittest.main()
