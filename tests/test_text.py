"""Transcript clean-up: wake phrase stripping and repeated sentences."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest

from voicepilot.voice.stt import dedupe
from voicepilot.voice.wake import strip_wake


class StripWakeTest(unittest.TestCase):
    def test_wake_phrase_variants_are_removed(self):
        for text in ("Hey Rory, open Cuphead", "Hey, Rory. Open Cuphead"):
            self.assertEqual(strip_wake(text).lower().rstrip("."), "open cuphead", text)

    def test_command_verb_after_greeting_is_kept(self):
        self.assertEqual(strip_wake("Hey, open Steam"), "open Steam")

    def test_plain_command_is_untouched(self):
        self.assertEqual(strip_wake("open cuphead"), "open cuphead")


class DedupeTest(unittest.TestCase):
    def test_repeated_sentence_is_dropped(self):
        self.assertEqual(dedupe("Open Mega Man X. Open Mega Man X."), "Open Mega Man X.")

    def test_two_different_sentences_stay(self):
        self.assertEqual(dedupe("Open Steam. Close Steam."), "Open Steam. Close Steam.")


if __name__ == "__main__":
    unittest.main()


class VadTest(unittest.TestCase):
    def test_silence_is_not_speech(self):
        from voicepilot.voice import vad
        if not vad.available():
            self.skipTest("onnxruntime or the Silero model is missing")
        stream = vad.Stream()
        self.assertLess(max(stream.prob(b"\0" * 1600) for _ in range(20)), 0.1)
