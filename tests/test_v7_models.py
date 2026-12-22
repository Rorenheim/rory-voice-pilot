"""Model choice by free video memory, and the doctor."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot import cli, doctor
from voicepilot.core import llm as model
from voicepilot.core import config, hardware


class Choice(unittest.TestCase):
    def setting(self, **changes):
        cfg = {**config.DEFAULTS, **changes}
        p = mock.patch.object(config, "load", lambda *a, **k: cfg)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(model.use, None)

    def memory(self, total, free, loaded=None):
        for name, value in (("vram", lambda: (total, free)), ("loaded", lambda: loaded or {})):
            p = mock.patch.object(hardware, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_big_model_only_when_it_fits(self):
        self.setting(bigger_model=True)
        for free, want in ((12, "qwen3.5:9b"), (5, "qwen3.5:4b")):
            self.memory(24, free)
            model.choose({"session": "desktop"})
            self.assertEqual(model.current(), want)

    def test_the_bigger_model_is_off_unless_switched_on(self):
        self.assertIs(config.DEFAULTS["bigger_model"], False)
        self.setting(bigger_model=False)
        self.memory(24, 24)
        model.choose({"session": "desktop"})
        self.assertEqual(model.current(), "qwen3.5:4b")

    def test_small_model_next_to_a_game(self):
        self.setting(bigger_model=True)
        self.memory(24, 20)
        model.choose({"session": "desktop", "running_game": "Hades"})
        self.assertEqual(model.current(), "qwen3.5:4b")

    def test_the_users_choice_wins(self):
        self.setting(agent_model="mine:7b", agent_model_desktop="")
        self.memory(24, 24)
        model.choose({"session": "desktop"})
        self.assertEqual(model.current(), "mine:7b")

    def test_auto_leaves_a_full_card_to_the_game(self):
        self.setting(inference="auto")
        with mock.patch("voicepilot.skills.games.running", lambda: [{"name": "Hades"}]):
            self.memory(8, 1)
            self.assertFalse(model._on_gpu(model.current()))
            self.memory(24, 12)
            self.assertTrue(model._on_gpu(model.current()))
        self.memory(8, 1, {"qwen3.5:4b": 1.0})  # it is on the card already
        self.assertTrue(hardware.fits("qwen3.5:4b", in_game=True))

    def test_recommendation_by_card(self):
        self.memory(24, 20)
        self.assertEqual(hardware.recommended()["agent_model_desktop"], "qwen3.5:9b")
        self.memory(8, 8)
        self.assertEqual(hardware.recommended()["agent_model_desktop"], "")

    def test_a_missing_model_is_not_saved(self):
        with mock.patch("voicepilot.core.llm.installed_models", lambda: ["a:1b"]), \
                mock.patch.object(config, "update") as update:
            self.assertEqual(cli._models(["set", "agent_model", "b:1b"]), 1)
            update.assert_not_called()
            self.assertEqual(cli._models(["set", "agent_model", "a:1b"]), 0)
            update.assert_called_once_with({"agent_model": "a:1b"})


class Doctor(unittest.TestCase):
    def test_a_failing_probe_does_not_hide_the_rest(self):
        with mock.patch.multiple(doctor, _models=mock.Mock(side_effect=RuntimeError("x"), __name__="_models"),
                                 _servers=lambda: [], _steam=lambda: [], _tools=lambda: [], _voice=lambda: []):
            found = doctor.checks()
        self.assertEqual(found[0][:2], ("problem", "models"))
        self.assertGreater(len(found), 2)


if __name__ == "__main__":
    unittest.main()
