"""Routing order: blocked, confirmation, rules, macros, questions, then one LLM call."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot.router import intent as intent_model
from voicepilot.router import registry, router
from voicepilot.skills import messengers, watch


def _llm(action, **fields):
    data = {"action": action, **{name: "" for name in intent_model.FIELDS}}
    data.update(fields)
    return data


class RouterOrderTest(unittest.TestCase):
    def setUp(self):
        self.no_macros = mock.patch.object(watch, "load_commands", return_value=[])
        self.no_macros.start()
        self.no_llm = mock.patch.object(intent_model, "parse", side_effect=AssertionError("LLM called"))
        self.llm = self.no_llm.start()

    def tearDown(self):
        mock.patch.stopall()
        messengers.clear()

    def test_blocked_phrase_never_runs(self):
        found = router.route("shut down the pc", "", False)
        self.assertEqual(found.kind, "blocked")

    def test_rules_skip_the_llm(self):
        found = router.route("turn the volume up by 10", "", False)
        self.assertEqual((found.kind, found.skill), ("rule", "set_volume"))
        self.assertEqual(found.intent["text"], "10")

    def test_pending_message_confirmation_comes_first(self):
        with mock.patch.object(messengers, "pending", return_value={"contact": "x"}), \
             mock.patch.object(messengers, "looks_like_confirm", return_value=True):
            found = router.route("send it", "", False)
        self.assertEqual(found.skill, "confirm_send")

    def test_learned_macro_by_fuzzy_match_without_llm(self):
        demo = {"command": "open my controller layout"}
        with mock.patch.object(watch, "load_commands", return_value=[demo]):
            found = router.route("open my controller layout", "", False)
        self.assertEqual((found.kind, found.skill), ("macro", "learned"))
        self.assertIs(found.macro, demo)

    def test_llm_unknown_goes_to_research_not_the_screen(self):
        self.no_llm.stop()
        with mock.patch.object(intent_model, "parse", return_value=_llm("unknown")), \
                mock.patch("voicepilot.router.repair.fix", return_value=None):
            found = router.route("frobnicate the wibble", "", False)
        self.assertEqual((found.kind, found.skill), ("research", "research"))

    def test_volume_parsed_as_game_setting_becomes_system_volume(self):
        self.no_llm.stop()
        with mock.patch.object(intent_model, "parse", return_value=_llm("change_setting", goal="raise volume")):
            found = router.route("could you raise volume a bit", "", False)
        self.assertEqual(found.skill, "set_volume")

    def test_every_llm_action_has_a_skill(self):
        for name in registry.names():
            self.assertIsNotNone(registry.get(name), name)


if __name__ == "__main__":
    unittest.main()
