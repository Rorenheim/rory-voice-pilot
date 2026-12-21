"""Wake phrases, complaint routing, loop guards, and already-open targets."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from types import SimpleNamespace
from unittest import mock

from voicepilot.router import intent as intent_model
from voicepilot.router import router, rules
from voicepilot.skills import action_cache, agent, answers, steamui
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


class ComplaintAndTabRouteTest(unittest.TestCase):
    def setUp(self):
        self.no_macros = mock.patch("voicepilot.skills.watch.match", return_value=None)
        self.no_macros.start()
        self.no_llm = mock.patch.object(intent_model, "parse", side_effect=AssertionError("LLM called"))
        self.no_llm.start()

    def tearDown(self):
        mock.patch.stopall()

    def test_display_complaint_is_answered(self):
        said = "Why you clicked on display? I didn't ask you to click on display."
        self.assertTrue(answers.looks_like_question(said))
        found = router.route(said, "", False)
        self.assertEqual((found.kind, found.skill), ("question", "answer_me"))

    def test_gamepad_settings_open_controller(self):
        ruled = rules.match("Open my Gamepad settings.")
        self.assertIsNotNone(ruled)
        self.assertEqual(ruled["action"], "steam_settings")
        self.assertEqual(ruled["target"], "controller")
        found = router.route("Open my Gamepad settings.", "", False)
        self.assertEqual(found.skill, "steam_settings")
        self.assertEqual(found.intent.get("target"), "controller")

    def test_friends_tab_is_not_friends_settings(self):
        self.assertEqual(steamui.settings_tab("Open my friends tab."), "")
        ruled = rules.match("Open my friends tab.")
        self.assertIsNotNone(ruled)
        self.assertEqual(ruled["action"], "open_steam")
        self.assertEqual(ruled["target"], "friends")
        found = router.route("Open my friends tab.", "", False)
        self.assertEqual(found.skill, "open_steam")

    def test_friends_settings_still_open_the_tab(self):
        self.assertEqual(steamui.settings_tab("Open friends settings."), "friends")
        ruled = rules.match("Open friends settings.")
        self.assertEqual(ruled["action"], "steam_settings")
        self.assertEqual(ruled["target"], "friends")

    def test_profile_is_not_friends_settings(self):
        self.assertEqual(steamui.settings_tab("Open my profile."), "")
        self.assertIsNone(rules.match("Open my profile."))

    def test_display_settings_still_open(self):
        ruled = rules.match("open display settings")
        self.assertEqual(ruled["action"], "steam_settings")
        self.assertEqual(ruled["target"], "display")

    def test_bare_display_does_not_open_settings(self):
        self.assertIsNone(rules.match("display"))
        self.assertIsNone(rules.match("friends"))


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

    def test_profile_is_not_forced_through_steam_settings_nav(self):
        self.assertIsNone(agent._STEAM_NAV.search("Open my profile. It's an image on a right top corner."))
        self.assertIsNotNone(agent._STEAM_NAV.search("Go to Details on the screen."))

    def test_useless_open_steam_steps_are_dropped(self):
        self.assertEqual(agent.useful_steps(["Open Steam"]), [])
        self.assertEqual(agent.useful_steps(["Open Steam", "Click on Profile"]), ["Click on Profile"])

    def test_stale_cache_target_is_rejected(self):
        hit = {"skill": "steam_settings", "fields": {"target": "settings"}}
        self.assertFalse(action_cache.matches_route(hit, "steam_settings", {"target": "controller"}))
        self.assertTrue(action_cache.matches_route(
            {"skill": "steam_settings", "fields": {"target": "controller"}},
            "steam_settings", {"target": "controller"}))


if __name__ == "__main__":
    unittest.main()
