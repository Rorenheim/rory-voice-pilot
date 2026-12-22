"""The simulated TV and its tasks: every task starts unsolved, and names settings that exist."""

import unittest
from unittest import mock

import isolate  # noqa: F401

from voicepilot.bench import sim_gamemode as g
from voicepilot.bench.sim_steam import FakePage, GameModeWorld
from voicepilot.skills import steam_settings

SOLVED_AT_START = {"ch_look_leave", "co_nevermind", "ch_back", "ch_same_twice", "fail_none"}


class Tasks(unittest.TestCase):
    def test_names_and_settings_exist(self):
        names = [t["name"] for t in g.GAMEMODE]
        self.assertEqual(len(names), len(set(names)))
        known = {c["key"] for rows in FakePage({}).rows.values() for c in rows}
        for t in g.GAMEMODE:
            self.assertFalse(set(t["sets"]) - known, t["name"])

    def test_no_task_is_done_before_it_starts(self):
        for t in g.GAMEMODE:
            w = GameModeWorld(**t["world"])
            w.values_before, w.tune_before = dict(w.values), dict(w.tune)
            if t["name"] not in SOLVED_AT_START:
                self.assertFalse(t["goal"](w, ""), t["name"])


class Page(unittest.TestCase):
    def test_the_real_settings_code_changes_the_fake_page(self):
        def model(_system, _goal, hits, _extra):
            return {"line": next(i for i, e in enumerate(hits) if e["name"] == "Reduce Motion"), "change": "on", "value": ""}

        with GameModeWorld() as w, mock.patch.object(steam_settings, "_choose", model):
            self.assertTrue(w.steam_set_setting("turn on Reduce Motion")["ok"])
            self.assertTrue(w.values["Accessibility/Reduce Motion"])
            self.assertTrue(w.at("settings/Accessibility"))

    def test_a_placeholder_click_opens_the_wrong_page(self):
        with GameModeWorld(page="settings/Display") as w:
            w.ui_click("#<n>")
            self.assertTrue(w.at("settings/Keyboard"))
            self.assertEqual(w.placeholder_clicks, 1)
            w.ui_click("Display (left menu)")
            self.assertTrue(w.at("settings/Display"))

    def test_opening_tabs_submenus_and_going_back(self):
        with GameModeWorld() as w:
            w.steam_open_page("settings", "controller", "advanced")
            self.assertTrue(w.at("settings/Controller/Show Advanced Settings"))
            w.steam_back()
            self.assertTrue(w.at("settings/Controller"))


if __name__ == "__main__":
    unittest.main()
