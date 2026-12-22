"""Capabilities: one tool per thing the user can ask for, sent to the right implementation."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import tools as registry
from voicepilot.agent.tools import Tool


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        registry.load()
        self.ran = []

    def fake(self, name):
        def run(**args):
            self.ran.append((name, args))
            return {"ok": True}
        return Tool(name, "x", "", run)

    def test_minimize_dispatch_by_session(self):
        with mock.patch.dict(registry.TOOLS, {n: self.fake(n) for n in ("window_action", "gamescope_focus_app")}):
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                self.assertTrue(capabilities.CAPS["window_minimize"].run(name="all")["ok"])
            self.assertEqual(self.ran.pop(), ("gamescope_focus_app", {"app": "Steam"}))  # no windows there: Steam comes back
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                capabilities.CAPS["window_minimize"].run(name="all")
        self.assertEqual(self.ran, [("window_action", {"action": "minimize", "name": ""})])

    def test_the_power_word_that_was_said_wins(self):
        tidy = capabilities.CAPS["power"].tidy
        for said, planned, want in (("when it's done downloading just shut down", "sleep", "shutdown"), ("go to sleep", "sleep", "sleep"),
                                    ("reboot it", "shutdown", "restart"), ("don't sleep, shut down", "shutdown", "shutdown"),
                                    ("is a sleep timer set", "status", "status")):
            self.assertEqual(tidy({"action": planned, "when": "x"}, said, "")["action"], want, said)

    def test_a_sign_before_the_underscan_means_nothing(self):
        with mock.patch.object(capabilities, "_session", return_value="gamescope"), \
                mock.patch.object(capabilities, "call", return_value={"ok": True}) as call:
            capabilities.CAPS["display_tune"].run(setting="underscan", value=":-5")
        call.assert_called_with("gamescope_set_underscan", level=5)

    def test_display_tune_parses_value_in_game_mode_only(self):
        with mock.patch.dict(registry.TOOLS, {"gamescope_set_fps_limit": self.fake("gamescope_set_fps_limit")}):
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                self.assertEqual(capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60")["outcome"],
                                 "unavailable")
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60 fps")
        self.assertEqual(self.ran, [("gamescope_set_fps_limit", {"fps": 60})])

    def test_a_move_without_a_clear_folder_names_the_choices(self):
        folders = {"ok": True, "folders": [{"index": 0, "path": "/home/user/Steam"}, {"index": 1, "path": "/mnt/games/Steam"}]}
        for folder in ("", "steam", "attic"):
            with mock.patch.object(capabilities, "call", lambda name, **a: folders):
                r = capabilities.CAPS["steam_storage"].run(action="move", game="Hades", folder=folder)
            self.assertFalse(r["ok"])
            self.assertEqual(r["outcome"], "failed")  # it can be planned again
            self.assertIn("1 = /mnt/games/Steam", r["reason"])

    def test_system_info_keeps_everything_that_was_found(self):
        with mock.patch.object(capabilities, "call", lambda name, **a: {"ok": True, "gpu": "Radeon", "facts": {"cpu": "Ryzen"}}):
            r = capabilities.CAPS["system_info"].run()
        self.assertEqual((r["gpu"], r["facts"]), ("Radeon", {"cpu": "Ryzen"}))

    def test_only_capabilities_are_offered(self):
        names = {t.name for t in capabilities.for_groups(list(capabilities.GROUPS))}
        self.assertFalse(any(n.startswith(("kwin_", "gamescope_")) for n in names))
        self.assertLessEqual(len(names), 90)

    def test_a_question_about_proton_never_clears_it(self):
        with mock.patch.dict(registry.TOOLS, {n: self.fake(n) for n in ("steam_clear_compat_tool", "steam_get_game")}):
            capabilities.CAPS["steam_proton"].run(game="Cuphead", version="")
        self.assertEqual([n for n, _ in self.ran], ["steam_get_game"])

    def test_the_store_page_of_a_game_not_owned(self):
        items = [{"type": "app", "name": "Hades II", "id": 2, "price": {"currency": "EUR", "initial": 2900, "final": 2900}},
                 {"type": "app", "name": "Hades Original Soundtrack", "id": 3},
                 {"type": "app", "name": "Hades", "id": 1, "price": {"currency": "EUR", "initial": 2450, "final": 612}}]
        with mock.patch("voicepilot.integrations.steam_store._search", lambda term: items), \
                mock.patch.dict(registry.TOOLS, {"steam_open_store_page": self.fake("steam_open_store_page")}):
            r = capabilities.CAPS["steam_page"].run(page="store", game="Hades")
        self.assertEqual(self.ran, [("steam_open_store_page", {"appid": 1})])
        self.assertIn("6.12 EUR (instead of 24.50)", r["message"])

    def test_moving_a_game_needs_one_clear_folder(self):
        folders = [{"index": 0, "path": "/home/me/Steam"}, {"index": 1, "path": "/mnt/games/Steam"}]
        listing = Tool("steam_list_install_folders", "x", "", lambda: {"ok": True, "folders": folders})
        with mock.patch.dict(registry.TOOLS, {"steam_list_install_folders": listing,
                                              "steam_move_install": self.fake("steam_move_install")}):
            move = capabilities.CAPS["steam_storage"]
            self.assertTrue(move.needs_approval({"action": "move"}))
            self.assertFalse(move.run(action="move", game="Hades", folder="steam")["ok"])
            move.run(action="move", game="Hades", folder="/mnt/games")
        self.assertEqual(self.ran, [("steam_move_install", {"game": "Hades", "folder_index": 1})])


if __name__ == "__main__":
    unittest.main()
