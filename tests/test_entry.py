"""The one way in: what is answered before planning, and that everything else reaches the planner."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot.agent import engine, entry, store
from voicepilot.core import tasks
from voicepilot.notes import voice as notes
from voicepilot.skills import macros, messengers, watch


class OneWayIn(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "rory.db"))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(messengers.clear)
        self.commands = []
        for target, name, value in ((watch, "load_commands", lambda: self.commands), (entry, "warm", lambda: None),
                                    (notes, "handle", lambda text: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.planned = []
        patch = mock.patch.object(engine, "run", lambda text, *a, **k: (self.planned.append(text), (True, "ok"))[1])
        patch.start()
        self.addCleanup(patch.stop)

    def say(self, text):
        trace = {}
        task = mock.Mock(token=tasks.CancelToken())
        return entry.run(text, task, None, trace), trace

    def test_a_request_is_planned_without_the_wake_words_leftovers(self):
        for said, asked in (("Air Rory, open settings", "open settings"), ("open Discord", "open Discord"),
                            ("Errory go to the store and open Hades", "go to the store and open Hades")):
            self.say(said)
            self.assertEqual(self.planned.pop(), asked)

    def test_a_taught_command_is_replayed_without_a_model(self):
        self.commands = [{"command": "open my controller layout"}]
        with mock.patch.object(macros, "replay", return_value=(True, "Done.")) as replay:
            (ok, _reply), trace = self.say("open my controller layout")
        self.assertTrue(ok)
        self.assertEqual(trace["route"], "learned")
        replay.assert_called_once_with(self.commands[0])
        self.assertEqual(self.planned, [])

    def test_a_drafted_message_is_sent_only_when_confirmed(self):
        with mock.patch.object(messengers, "pending", return_value={"contact": "x"}), \
                mock.patch.object(messengers, "confirm", return_value=(True, "Sent.")) as send, \
                mock.patch.object(messengers, "cancel", return_value=(True, "Cancelled.")) as cancel:
            self.assertEqual(self.say("send it")[0][1], "Sent.")
            self.assertEqual(self.say("yes")[0][1], "Sent.")
            self.assertEqual(self.say("don't send")[0][1], "Cancelled.")
            self.say("open Discord")  # another request leaves the draft alone
        self.assertEqual((send.call_count, cancel.call_count, self.planned), (2, 1, ["open Discord"]))

    def test_a_bare_yes_with_nothing_waiting_starts_nothing(self):
        for said in ("yes", "no thanks", "okay"):
            self.assertFalse(self.say(said)[0][0])
        self.assertEqual(self.planned, [])

    def test_leaving_the_session_is_blocked(self):
        self.assertEqual(self.say("exit to desktop")[0], (False, "That action is blocked."))
        self.assertEqual(self.planned, [])


class WebTest(unittest.TestCase):
    def test_urls(self):
        from voicepilot.skills import web

        self.assertEqual(web.url_for("open LinkedIn"), "https://www.linkedin.com/")
        self.assertEqual(web.url_for("go to youtube.com"), "https://youtube.com")
        self.assertIsNone(web.url_for("open zorblax"))
        self.assertTrue(web.BROWSER_WORDS.match(web.site_name("open the browser")))


class ModelTest(unittest.TestCase):
    def test_agent_model_setting(self):
        from voicepilot.core import llm

        with mock.patch("voicepilot.core.config.load", return_value={"agent_model": "x-vl", "llm_model": "small"}):
            self.assertEqual(llm.agent_model(), "x-vl")
            self.assertEqual(llm.action_model(), "small")


if __name__ == "__main__":
    unittest.main()
