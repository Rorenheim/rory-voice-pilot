"""Wake phrases, the screen agent's loop guards, and already-open targets."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from types import SimpleNamespace

from voicepilot.skills import agent
from voicepilot.voice.wake import heard_wake, strip_wake


class WakePhraseTest(unittest.TestCase):
    def test_only_rory_hey_rory_hi_rory(self):
        for text in ("rory", "hey rory", "hi rory", "Rory", "[unk] hey rory", "hey rori"):
            self.assertTrue(heard_wake(text), text)

    def test_loose_hits_are_ignored(self):
        for text in ("a rory", "[unk] a rory", "[unk] rory hey rory", "hey", "aurora",
                     "rory hey rory"):
            self.assertFalse(heard_wake(text), text)
        self.assertTrue(heard_wake("[unk] rory"))

    def test_strip_keeps_the_command(self):
        self.assertEqual(strip_wake("Hey Rory, open Cuphead").lower().rstrip("."), "open cuphead")
        self.assertEqual(strip_wake("Rory open Steam").lower(), "open steam")
        self.assertEqual(strip_wake("Hi Rory, close settings").lower(), "close settings")


class LoopGuardTest(unittest.TestCase):
    def test_third_identical_click_is_blocked(self):
        recent = ["click:deadlock", "click:deadlock"]
        self.assertTrue(agent.repeated_or_oscillating(recent, "click:deadlock"))
        self.assertFalse(agent.repeated_or_oscillating(["click:deadlock"], "click:deadlock"))
        self.assertTrue(agent._forbidden("Power"))
        self.assertTrue(agent._forbidden("Turn Off System"))

    def test_menu_friends_oscillation_is_blocked(self):
        recent = ["click:menu", "click:friends&chat", "click:menu"]
        self.assertTrue(agent.repeated_or_oscillating(recent, "click:friends&chat"))
        self.assertFalse(agent.repeated_or_oscillating(recent, "click:profile"))

    def test_named_target_already_open_is_done(self):
        self.assertTrue(agent.goal_reached("Go to Details on the screen.", last_label="Details"))
        self.assertTrue(agent.goal_reached("Open controller settings", page="/settings/controller"))
        self.assertFalse(agent.goal_reached("Open controller settings", page="/settings/display"))
        self.assertFalse(agent.goal_reached(
            "Go to Settings, open Customization, and change my Startup Screen to Hades.",
            page="/settings/customization"))

    def test_ocr_id_follows_the_named_label(self):
        words = [SimpleNamespace(text="Display"), SimpleNamespace(text="Details")]
        chosen = agent.word_for_click(words, 0, "Opening Details", "Go to Details on the screen.")
        self.assertEqual(chosen.text, "Details")

    def test_useless_open_steam_steps_are_dropped(self):
        self.assertEqual(agent.useful_steps(["Open Steam"]), [])
        self.assertEqual(agent.useful_steps(["Open Steam", "Click on Profile"]), ["Click on Profile"])


if __name__ == "__main__":
    unittest.main()
