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


class PlannedValuesTest(unittest.TestCase):
    """The user's words repair what the plan got wrong."""

    def tuned(self, words, setting, value):
        out = capabilities._said_number({"setting": setting, "value": value}, words, words)
        return out["setting"], out["value"]

    def test_off_is_off(self):
        self.assertEqual(self.tuned("take the frame limit off again", "fps_limit", "default"), ("fps_limit", "off"))
        self.assertEqual(self.tuned("vibrance back to zero", "vibrance", "oh, wait"), ("vibrance", "off"))
        self.assertEqual(self.tuned("background blur off", "blur", "f"), ("blur", "off"))

    def test_the_option_that_was_named(self):
        self.assertEqual(self.tuned("show the performance overlay on level 2", "fps_limit", "on")[0], "overlay")
        self.assertEqual(self.tuned("limit it to 60", "fps_limit", "60"), ("fps_limit", "60"))
        self.assertEqual(self.tuned("use FSR", "scaling", "fsr"), ("scaling", "fsr"))

    def test_the_last_number_counts_after_a_change_of_mind(self):
        self.assertEqual(self.tuned("cap the fps at 30, no, 60", "fps_limit", "30"), ("fps_limit", "60"))
        self.assertEqual(self.tuned("set it from 30 to 60 fps", "fps_limit", "60"), ("fps_limit", "60"))

    def test_what_the_plan_forgot(self):
        self.assertEqual(capabilities._menu_said({"menu": "quick_access"}, "", "open friends in the quick menu")["tab"], "friends")
        words = "open the properties of Cuphead"
        self.assertEqual(capabilities._page_said({"page": "game", "game": "Cuphead"}, words, words)["section"], "properties")
        with mock.patch.object(capabilities, "call", lambda *_a, **_k: {"collections": [{"name": "Roguelikes"}, {"name": "Co-op"}]}):
            out = capabilities._collection_said({"action": "remove", "game": "Hades"}, "", "take Hades out of roguelikes")
        self.assertEqual(out["name"], "Roguelikes")

    def test_the_setting_keeps_the_users_words(self):
        out = capabilities._setting_said({"change": "startup movie"}, "", "pick the Hades startup movie")
        self.assertEqual(out["change"], "pick the Hades startup movie")

    def test_the_tv_cannot_do_it_is_the_end_of_it(self):
        job = SimpleNamespace(snap=STEAM, outcomes=[])
        o = {"tool": "display_tune", "args": {}, "ok": False, "result": {"ok": False, "outcome": "unavailable", "reason": "no VRR"}}
        self.assertTrue(steps._screen_cannot(job, o))
        self.assertFalse(steps._screen_cannot(SimpleNamespace(snap={"session": "desktop"}), o))


class NamedSettingsTest(unittest.TestCase):
    def setUp(self):
        steam_catalog.use(self, full=True)

    def names(self, text):
        return [e["name"] for e in priority.settings_named(text)]

    def test_a_setting_of_steam_is_recognised(self):
        self.assertEqual(self.names("turn on reduce motion"), ["Reduce Motion"])
        self.assertIn("Download region", self.names("switch the download region to Austria"))

    def test_everyday_words_and_gamescope_features_are_not(self):
        for text in ("volume to 30", "HDR on please", "limit the fps to 60", "set color vibrance to 70", "put the console to sleep"):
            self.assertEqual(self.names(text), [], text)

    def test_telling_a_value_is_not_changing_it(self):
        tools = [t for t in capabilities.CAPS.values() if t.name.startswith("steam_setting")]
        planned = [("steam_setting_value", {"setting": "User Interface Scale"})]
        self.assertIn("steam_setting", priority.objection(planned, ["set the user interface scale to 90"], tools, STEAM))
        self.assertEqual(priority.objection(planned, ["what's the user interface scale"], tools, STEAM), "")

    def test_opening_a_page_changes_no_setting(self):
        from voicepilot.skills import steam_settings, steamdom

        with mock.patch.object(steamdom, "available", lambda: True), \
                mock.patch.object(steam_settings, "open_page", return_value=(True, "")) as opened, \
                mock.patch.object(steam_settings, "_choose", side_effect=AssertionError("asked the model")):
            self.assertTrue(steam_settings.change("open the Steam display settings")[0])
        opened.assert_called_once_with("Display", "")


if __name__ == "__main__":
    unittest.main()
