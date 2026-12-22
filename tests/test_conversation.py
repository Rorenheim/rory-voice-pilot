"""v4 conversation thread: expiry, reset, follow-up gating, teaching words, English-only guard."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import time
import unittest
from unittest import mock

from voicepilot.agent import context, conversation, store


class ThreadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "rory.db"))
        conversation.reset()

    def tearDown(self):
        conversation.reset()
        self.tmp.cleanup()

    def _say(self, text, reply="Done.", ok=True):
        conversation.begin()
        conversation.record({"text": text, "result": reply, "ok": ok, "route": "engine"})

    def test_turns_are_kept_until_idle_then_reset(self):
        self._say("Go to my friends list in Steam", "Opened your friends list.")
        self.assertFalse(conversation.current().empty())
        for idle, gone in ((89, False), (91, True)):
            with mock.patch.object(conversation.time, "monotonic", return_value=time.monotonic() + idle):
                self.assertEqual(conversation.current().empty(), gone, idle)

    def test_how_long_a_thread_lives_is_a_setting(self):
        self._say("Go to my friends list in Steam", "Opened your friends list.")
        with mock.patch.object(conversation.config, "load", return_value={"thread_idle_s": 300}), \
                mock.patch.object(conversation.time, "monotonic", return_value=time.monotonic() + 200):
            self.assertFalse(conversation.current().empty())

    def test_busy_thread_never_expires(self):
        self._say("open the browser")
        conversation.begin()  # a task is running
        later = time.monotonic() + 10_000
        with mock.patch.object(conversation.time, "monotonic", return_value=later):
            self.assertFalse(conversation.current().empty())

    def test_reset_words(self):
        for text in ("start over", "new topic", "forget that", "never mind"):
            self.assertTrue(conversation.wants_reset(text), text)
        self.assertFalse(conversation.wants_reset("forget that I prefer 120 fps"))

    def test_followups_lean_on_thread_only_when_there_is_one(self):
        self.assertFalse(conversation.leans_on_thread("do that"))  # nothing to lean on yet
        self._say("Search for cats on the web", "Searched.")
        for text in ("You didn't press enter. Do that.", "Not in settings, but in Steam", "type it there",
                     "the other one", "who of them is online?"):
            self.assertTrue(conversation.leans_on_thread(text), text)
        self.assertFalse(conversation.leans_on_thread("open Steam downloads"))

    def test_new_request_is_not_rewritten(self):
        self._say("open the browser")
        with mock.patch("voicepilot.core.llm.json_call") as call:
            self.assertEqual(conversation.resolve("open Steam downloads"), ("open Steam downloads", "new"))
            call.assert_not_called()

    def test_bare_yes_no_is_never_rewritten(self):
        self._say("send Alex a message hi", "May I send 'hi' to Alex?")
        with mock.patch("voicepilot.core.llm.json_call") as call:
            for text in ("no", "yes do it", "no don't"):
                self.assertEqual(conversation.resolve(text)[1], "new", text)
            call.assert_not_called()

    def test_followup_is_rewritten_with_the_thread(self):
        self._say("Go to my friends list in Steam", "Opened Steam Friends & Chat settings.")
        with mock.patch("voicepilot.core.llm.json_call",
                        return_value={"request": "Open my Steam friends list itself, not the settings tab",
                                      "kind": "correction"}) as call:
            self.assertEqual(conversation.resolve("Not in settings, but in Steam"),
                             ("Open my Steam friends list itself, not the settings tab", "correction"))
        prompt = call.call_args[0][0][1]["content"]
        self.assertIn("Go to my friends list in Steam", prompt)

    def test_not_english(self):
        self.assertTrue(conversation.not_english("Открой стим пожалуйста"))
        self.assertFalse(conversation.not_english("open Steam"))
        self.assertFalse(conversation.not_english("ok"))


class TeachingTest(unittest.TestCase):
    def test_complaints_and_corrections_are_not_teaching(self):
        for text in ("You didn't press enter", "Not in settings, but in Steam", "that's wrong",
                     "it opened the browser three times", "Do that"):
            self.assertFalse(context.is_teaching(text), text)

    def test_explicit_teaching(self):
        for text in ("remember that I prefer 120 fps", "from now on use Chrome", "always mute Discord",
                     "never restart PipeWire", "next time check routing first"):
            self.assertTrue(context.is_teaching(text), text)


class SayAgainTest(unittest.TestCase):
    def test_only_a_plain_request_repeats_the_last_reply(self):
        from voicepilot.agent import conversation

        conversation.reset()
        conversation.record({"text": "how loud is it", "result": "The volume is 40%.", "ok": True})
        for text in ("repeat that", "sorry, what did you say?", "can you say that again please", "uhm what was that", "I didn't catch that"):
            self.assertEqual(conversation.said_before(text), "The volume is 40%.", text)
        for text in ("repeat the song", "what was that game I played yesterday", "say it to Robin", "do that again"):
            self.assertIsNone(conversation.said_before(text), text)
        conversation.reset()


if __name__ == "__main__":
    unittest.main()
