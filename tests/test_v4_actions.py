"""v4 actions: launch-once, check steps, end of speech, dates, reminders, friends view, Gmail rows."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from datetime import datetime

from voicepilot.agent import engine, store
from voicepilot.core import when
from voicepilot.voice import audio


class LaunchOnceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "rory.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_target_is_found_once_it_succeeded(self):
        task = store.execute("INSERT INTO tasks(request, status, created, updated) VALUES ('x', 'running', 0, 0)")
        self.assertIsNone(engine._launched(task, "web_search", {"query": "cats"}))
        store.execute("INSERT INTO events(task_id, t, kind, data) VALUES (?, 0, 'tool', ?)", task,
                      store.dumps({"tool": "web_search", "args": {"query": "Cats "}, "result": {"ok": True}}))
        self.assertEqual(engine._launched(task, "web_search", {"query": "cats"}), {"ok": True})
        self.assertIsNone(engine._launched(task, "web_search", {"query": "dogs"}))

    def test_check_steps_only_look(self):
        for goal in ("Verify the results are displayed", "Make sure Steam is open", "Check that it worked"):
            self.assertTrue(engine._CHECK_STEP.search(goal), goal)
        self.assertFalse(engine._CHECK_STEP.search("Check my email"))


class EndOfSpeechTest(unittest.TestCase):
    def test_unfinished_sentences_keep_listening(self):
        for text in ("open the browser and", "send Alex a message, um", "turn the volume to", "open Steam,"):
            self.assertTrue(audio.unfinished(text), text)
        for text in ("open the browser.", "send Alex a message saying hi", "what's on today?"):
            self.assertFalse(audio.unfinished(text), text)


class WhenTest(unittest.TestCase):
    NOW = datetime(2026, 12, 21, 14, 0)

    def test_relative_and_clock_times(self):
        self.assertEqual(when.parse("in 20 minutes", self.NOW), datetime(2026, 12, 21, 14, 20))
        self.assertEqual(when.parse("tomorrow at 3", self.NOW), datetime(2026, 12, 22, 15, 0))
        self.assertEqual(when.parse("at 9 am", self.NOW), datetime(2026, 12, 22, 9, 0))  # past today -> tomorrow
        self.assertEqual(when.parse("at 6:30 pm", self.NOW), datetime(2026, 12, 21, 18, 30))
        self.assertIsNone(when.parse("open Steam", self.NOW))

    def test_reminder_request(self):
        from voicepilot import reminders

        got = reminders.parse_request("remind me in 20 minutes to check the oven")
        self.assertIsNotNone(got)
        self.assertEqual(got[0], "check the oven")


class FriendsViewTest(unittest.TestCase):
    def test_friends_list_is_the_view_not_settings(self):
        from voicepilot.skills import steamui

        self.assertTrue(steamui._FRIENDS_VIEW.search("my friends list"))
        self.assertTrue(steamui._FRIENDS_VIEW.search("who's online"))
        self.assertFalse(steamui._FRIENDS_VIEW.search("downloads"))


class GmailRowsTest(unittest.TestCase):
    def test_rows_come_from_starred_lines(self):
        from voicepilot.integrations import google_web

        text = ("Gmail Search mail\nUnread 150 of 2,166\n口☆ Alex Lunch tomorrow? 13:48\n"
                "口☆ Shop Your order has shipped Dec 20\nCompose")
        self.assertEqual(google_web.mail_rows(text), ["Alex Lunch tomorrow?", "Shop Your order has shipped"])


if __name__ == "__main__":
    unittest.main()
