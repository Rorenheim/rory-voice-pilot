"""Which tool fits a step in its context, going back to an earlier tool, and copied placeholders."""
import unittest
from types import SimpleNamespace
from unittest import mock

import steam_catalog
from voicepilot import capabilities
from voicepilot.agent import priority, steps

STEAM = {"session": "gamescope", "focused": {"app": "Steam"}}
GAME = {"session": "gamescope", "focused": {"app": "Cuphead"}, "running_game": "Cuphead"}


class PriorityTest(unittest.TestCase):
    def setUp(self):
        steam_catalog.use(self, full=True)
        patch = mock.patch.object(capabilities, "_session", lambda: "gamescope")
        patch.start()
        self.addCleanup(patch.stop)
        self.tools = [t for t in capabilities.CAPS.values() if t.permission != "blocked"]

    def score(self, text, snap=STEAM, outcomes=()):
        return priority.scores(text, self.tools, snap, outcomes)

    def test_a_settings_page_beats_clicking(self):
        s = self.score("open my Display Settings")
        self.assertEqual(priority.best(s, 1)[0][0], "steam_page")
        asked = priority.objection([("ui_click", {"target": "Display"})], ["open my Display Settings"], self.tools, STEAM)
        self.assertIn("steam_page", asked)
        self.assertIn("display", asked)

    def test_free_form_work_stays_on_the_screen(self):
        for text in ("click on Skip", "clear the search field", "press the Save button"):
            self.assertEqual(priority.objection([("ui_click", {"target": "x"})], [text], self.tools, STEAM), "", text)

    def test_the_place_in_front_decides_and_a_named_place_wins(self):
        text = "change the resolution"
        here, there = self.score(text, STEAM), self.score(text, GAME)
        self.assertGreater(there["game_setting"], here["game_setting"])
        self.assertGreater(self.score("change the resolution in steam", GAME)["steam_setting"], there["steam_setting"])

    def test_a_tool_that_failed_counts_less(self):
        before = self.score("open the display settings")["steam_page"]
        after = self.score("open the display settings", outcomes=[{"tool": "steam_page", "ok": False}])["steam_page"]
        self.assertLess(after, before)

    def test_every_tool_keeps_a_score(self):
        self.assertEqual(set(self.score("open Steam")), {t.name for t in self.tools})


class GoingBackTest(unittest.TestCase):
    def job(self, *ran):
        return SimpleNamespace(outcomes=[{"tool": n, "args": a, "ok": True, "result": {"ok": True}} for n, a in ran])

    def test_going_back_to_a_page_is_normal(self):
        display, audio = ("steam_page", {"tab": "display"}), ("steam_page", {"tab": "audio"})
        self.assertEqual(steps._without_repeats(self.job(display, audio), [display]), [display])
        self.assertEqual(steps._without_repeats(self.job(audio, display), [display]), [])

    def test_the_same_plan_again_does_nothing(self):
        plan = [("steam_page", {"tab": "display"}), ("audio_volume", {"change": 10})]
        self.assertEqual(steps._without_repeats(self.job(*plan), plan), [])

    def test_a_change_never_runs_twice(self):
        louder, page = ("audio_volume", {"change": 10}), ("steam_page", {"tab": "audio"})
        self.assertEqual(steps._without_repeats(self.job(louder, page), [louder]), [])


class PlaceholderTest(unittest.TestCase):
    def test_copied_placeholders_are_refused(self):
        for value in ("#<n>", "<name>", "{x}", "[game]"):
            self.assertTrue(steps._spilled({"target": value}), value)
        for value in ("Display", "Save (left)", "4", "<3 Robin and me"):
            self.assertFalse(steps._spilled({"target": value}), value)


class PageSaidTest(unittest.TestCase):
    """The page the user named wins over the plan's."""

    def setUp(self):
        steam_catalog.use(self, full=True)

    def said(self, words, **planned):
        return capabilities._page_said(planned, words, words)

    def test_a_submenu_is_opened_not_the_page_above_it(self):
        self.assertEqual(self.said("open the HTTP proxy settings", page="settings", tab="internet"),
                         {"page": "settings", "tab": "internet", "submenu": "HTTP Proxy"})

    def test_settings_of_the_store_are_not_the_store(self):
        self.assertEqual(self.said("open the store settings", page="store"), {"page": "settings", "tab": "store"})
        self.assertEqual(self.said("open the store", page="store"), {"page": "store"})

    def test_words_that_name_no_page_change_nothing(self):
        self.assertEqual(self.said("take me home", page="home"), {"page": "home"})
        self.assertEqual(self.said("", page="settings", tab="audio"), {"page": "settings", "tab": "audio"})


if __name__ == "__main__":
    unittest.main()
