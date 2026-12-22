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


class SamePageTwiceTest(unittest.TestCase):
    def test_a_page_opens_again_after_another_one(self):
        from voicepilot.agent import engine, store

        def ran(*tabs):
            return [{"data": store.dumps({"tool": "steam_page", "args": {"tab": t}, "result": {"ok": True}})} for t in tabs]
        with mock.patch.object(store, "rows", return_value=ran("audio", "display")):
            self.assertIsNone(engine._launched(1, "steam_page", {"tab": "audio"}))
            self.assertIsNotNone(engine._launched(1, "steam_page", {"tab": "display"}))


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

    def test_a_level_is_a_number(self):
        self.assertEqual(self.tuned("show the performance overlay on level 2", "overlay", "on"), ("overlay", "2"))
        self.assertEqual(self.tuned("turn VRR on on TV 2", "vrr", "on"), ("vrr", "on"))

    def test_the_store_is_not_a_games_store_page(self):
        self.assertEqual(capabilities._store_said({"game": "Cuphead"}, "", "open the store")["game"], "")
        self.assertEqual(capabilities._store_said({"game": "Hades"}, "", "open the store page of Hades")["game"], "Hades")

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

    def test_the_volume_is_not_a_setting_of_steam(self):
        steam_catalog.use(self, full=True)
        planned = [("steam_setting", {"change": "volume to 30"})]
        self.assertEqual(steps._not_asked_for("volume to 30", planned), planned)
        self.assertFalse(priority.is_ours("set the microphone volume in Steam to 80"))
        self.assertEqual(capabilities._about_said({"about": "effects"}, "", "is VRR on"), {"about": "picture"})

    def test_the_words_leave_no_choice(self):
        steam_catalog.use(self, full=True)
        tools = list(capabilities.CAPS.values())
        request = "Close Cuphead, go to Settings, and open my Display Settings."
        planned = [("game_close", {}), ("steam_side_menu", {"menu": "quick_access"}), ("ui_click", {"target": "Display"})]
        words = ["Close Cuphead", "go to Settings", "open my Display Settings"]
        self.assertEqual(priority.settle(planned, words, tools, GAME, request),
                         [("game_close", {}), ("steam_page", {"page": "settings"}), ("steam_page", {"page": "settings", "tab": "display"})])
        value = [("steam_setting_value", {"setting": "User Interface Scale"})]
        self.assertEqual(priority.settle(value, ["set the user interface scale to 90"], tools, STEAM, "x")[0][0], "steam_setting")
        self.assertEqual(priority.settle(value, ["what is the user interface scale"], tools, STEAM, "x"), value)
        click = [("ui_click", {"target": "Skip"})]
        self.assertEqual(priority.settle(click, ["click on Skip"], tools, STEAM, "click on Skip"), click)
        self.assertEqual(priority.settle(click, ["open the display settings"], tools, GAME, "open the display settings"), click)

    def test_what_is_named_outright_wins(self):
        steam_catalog.use(self, full=True)
        tools = list(capabilities.CAPS.values())
        page = lambda *p: ("steam_page", dict(zip(("page", "tab", "submenu"), p)))  # noqa: E731
        change = lambda text: ("steam_setting", {"change": text})  # noqa: E731
        for snap, planned, text, want in (
                (STEAM, ("steam_setting_value", {"setting": "audio"}), "check Audio", page("settings", "audio")),
                (STEAM, ("steam_back", {}), "then go back to Display", page("settings", "display")),
                (STEAM, ("steam_back", {}), "go back", ("steam_back", {})),
                (STEAM, ("steam_setting_value", {"setting": "x"}), "then library settings", page("settings", "library")),
                (STEAM, ("steam_side_menu", {"menu": "quick_access"}), "then settings", page("settings")),
                (STEAM, ("window_focus", {"name": "Steam"}), "open the store", page("store")),
                (STEAM, ("steam_state", {}), "never dim the display", change("never dim the display")),
                (STEAM, ("steam_state", {}), "is the display dimmed", ("steam_state", {})),
                (STEAM, ("power", {"action": "sleep", "when": "in 2 hours"}), "set sleep to 2 hours", change("set sleep to 2 hours")),
                (STEAM, ("power", {"action": "sleep", "when": "in 2 hours"}), "go to sleep in 2 hours", ("power", {"action": "sleep", "when": "in 2 hours"})),
                (STEAM, ("display_tune", {"setting": "night_mode", "value": "15"}), "the dimming to 15 minutes", change("the dimming to 15 minutes")),
                (STEAM, ("display_tune", {"setting": "night_mode", "value": "0"}), "stop forcing composition", ("display_tune", {"setting": "composite", "value": "off"})),
                (STEAM, ("display_tune", {"setting": "night_mode", "value": "50"}), "make it warmer", ("display_tune", {"setting": "night_mode", "value": "50"})),
                (STEAM, ("display_tune", {"setting": "hdr", "value": "mura_correction=false"}), "set hdr mura correction to false",
                 ("display_option", {"action": "set", "name": "hdr_mura_correction", "value": "false"})),
                (GAME, ("game_setting", {"setting": "fps_limit", "value": "120"}), "cap it at 120", ("display_tune", {"setting": "fps_limit", "value": "120"})),
                (GAME, ("game_setting", {"setting": "fps limit", "value": "120"}), "cap the fps at 120 in the game", ("game_setting", {"setting": "fps limit", "value": "120"})),
                (GAME, ("game_launch", {"game": "Cuphead"}), "switch to the game", ("window_focus", {"name": "Cuphead"})),
                (STEAM, ("steam_notifications", {}), "show me my notifications", ("steam_side_menu", {"menu": "quick_access", "tab": "notifications"})),
                ({**GAME, "focused": {"app": "Steam"}}, ("game_menu", {"action": "open"}), "take me back to the game", ("window_focus", {"name": "Cuphead"})),
                (GAME, ("game_menu", {"action": "open"}), "open the game's menu", ("game_menu", {"action": "open"})),
                (STEAM, ("audio_mute", {"mute": False, "app": "Steam"}), "turn on mono audio", change("turn on mono audio")),
                (STEAM, ("audio_mute", {"mute": True}), "mute the sound", ("audio_mute", {"mute": True})),
                (STEAM, ("steam_back", {}), "then back to the bluetooth settings", page("settings", "bluetooth")),
                (STEAM, page("settings", "game recording"), "show my recordings and screenshots", page("media")),
                (STEAM, page("settings", "game recording"), "open the settings for recordings", page("settings", "game recording")),
                (GAME, ("steam_notifications", {}), "show me my friends list", page("friends")),
                (GAME, ("steam_friends", {}), "show me which friends are online", ("steam_friends", {})),
                (STEAM, ("steam_notifications", {}), "do I have notifications", ("steam_notifications", {}))):
            with self.subTest(text):
                self.assertEqual(priority.settle([planned], [text], tools, snap, text), [want])
        request = "go to internet and open other network"
        self.assertEqual(priority.settle([page("settings", "internet")], ["go to internet"], tools, STEAM, request),
                         [page("settings", "internet", "Other network...")])

    def test_never_can_be_an_order(self):
        steam_catalog.use(self, full=True)
        for text, want in (("never dim the display", True), ("the dimming to 15 minutes", True), ("never restart my games without asking", False),
                           ("go to sleep in 2 hours", False), ("always check the logs first", False)):
            self.assertEqual(priority.ordered(text), want, text)
        self.assertIn("steam_setting", [t.name for t in steps.allowed_tools("never dim the display", {})])
        self.assertNotIn("steam_setting", [t.name for t in steps.allowed_tools("never restart PipeWire when Deadlock has no sound", {})])
        planned = [("steam_setting", {"change": "the dimming to 15 minutes"})]
        with mock.patch.object(steps.llm, "json_call", side_effect=AssertionError("asked a model")):
            self.assertEqual(steps._not_asked_for("set sleep to 2 hours and the dimming to 15 minutes", planned), [])

    def test_show_can_be_a_switch(self):
        steam_catalog.use(self, full=True)
        tools = list(capabilities.CAPS.values())
        look = [("steam_setting_value", {"setting": "x"})]
        text = "show download rates in bits per second"
        self.assertEqual(priority.settle(look, [text], tools, STEAM, text), [("steam_setting", {"change": text})])
        for text in ("show me the download speed limit", "show the sleep time"):
            self.assertEqual(priority.settle(look, [text], tools, STEAM, text), look)

    def test_the_level_that_was_said(self):
        level = lambda value, text: capabilities._said_number({"setting": "overlay", "value": value}, text)["value"]  # noqa: E731
        self.assertEqual(level("hidden", "show the performance overlay on level 2"), "2")
        self.assertEqual(level("hidden", "hide the level 2 overlay"), "hidden")

    def test_fake_hdr_is_no_stand_in(self):
        planned = [("display_tune", {"setting": "fake_hdr", "value": "on"})]
        with mock.patch.object(steps.llm, "json_call", return_value={"asked": [False]}):
            self.assertEqual(steps._not_asked_for("turn on ray tracing in the Steam settings", planned), planned)
            self.assertEqual(steps._not_asked_for("turn on fake hdr", planned), [])

    def test_set_to_on_is_no_flip(self):
        from voicepilot.skills import steam_settings

        with mock.patch.object(steam_settings.steamdom, "act", side_effect=AssertionError("flipped")):
            ok, said = steam_settings._apply_item({"id": 1, "label": "Mono Audio", "on": True}, "toggle", "set", "on", "x")
        self.assertTrue(ok)
        self.assertIn("already on", said)

    def test_two_settings_in_one_breath(self):
        steam_catalog.use(self, full=True)
        from voicepilot.skills import steam_settings

        self.assertEqual(steam_settings._each("pick the Hades startup movie and use it as the wake movie"),
                         ["pick the Hades startup movie", "use it as the wake movie"])
        self.assertEqual(steam_settings._each("friends and chat sounds off"), ["friends and chat sounds off"])
        self.assertEqual(steam_settings.page_named("open this play settings")["name"], "Display")
        self.assertEqual(steam_settings.page_named("open the remote play settings")["name"], "Remote Play")

    def test_work_on_the_screen_with_a_tool_of_its_own(self):
        from voicepilot.capabilities import needs

        with mock.patch("voicepilot.skills.games.installed", lambda: [{"name": "Hades"}, {"name": "Cuphead"}]):
            self.assertEqual(needs.on_screen({}, "delete the last word"), ("type_text", {"mode": "delete_word"}))
            self.assertEqual(needs.on_screen({}, "open the controller layout for Hades"), ("steam_page", {"page": "game", "game": "Hades", "section": "controller"}))
            self.assertIsNone(needs.on_screen({}, "press the last button"))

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

    def test_stop_and_dont_mean_off(self):
        from voicepilot.skills import steam_settings, steamdom

        with mock.patch.object(steamdom, "available", lambda: True), mock.patch.object(steamdom, "snapshot", dict), \
                mock.patch.object(steam_settings, "open_page", return_value=(True, "")), \
                mock.patch.object(steam_settings, "_find", return_value={"id": "1"}), \
                mock.patch.object(steam_settings, "_choose", return_value={"line": 0, "change": "on", "value": ""}), \
                mock.patch.object(steam_settings, "_apply_item", return_value=(True, "")) as applied:
            steam_settings.change("stop limiting my download speed")
        self.assertEqual(applied.call_args.args[2], "off")
        self.assertEqual(applied.call_args.args[5], "Limit download speed")

    def test_a_setting_that_is_named_needs_no_second_opinion(self):
        with mock.patch.object(steps.llm, "json_call", side_effect=AssertionError("asked the model")):
            planned = [("steam_setting", {"change": "never dim the display"})]
            self.assertEqual(steps._not_asked_for("never dim the display", planned), [])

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
