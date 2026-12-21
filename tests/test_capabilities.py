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
        with mock.patch.dict(registry.TOOLS, {"do_window": self.fake("do_window")}):
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                r = capabilities.CAPS["window_minimize"].run(name="all")
            self.assertTrue(r.get("unsupported"))
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                capabilities.CAPS["window_minimize"].run(name="all")
        self.assertEqual(self.ran, [("do_window", {"goal": "minimize", "app": ""})])

    def test_display_tune_parses_value_in_game_mode_only(self):
        with mock.patch.dict(registry.TOOLS, {"gamescope_set_fps_limit": self.fake("gamescope_set_fps_limit")}):
            with mock.patch.object(capabilities, "_session", lambda: "desktop"):
                self.assertTrue(capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60")
                                .get("unsupported"))
            with mock.patch.object(capabilities, "_session", lambda: "gamescope"):
                capabilities.CAPS["display_tune"].run(setting="fps_limit", value="60 fps")
        self.assertEqual(self.ran, [("gamescope_set_fps_limit", {"fps": 60})])

    def test_only_capabilities_are_offered(self):
        names = {t.name for t in capabilities.for_groups(list(capabilities.GROUPS))}
        self.assertFalse(any(n.startswith(("kwin_", "gamescope_", "do_")) for n in names))
        self.assertLessEqual(len(names), 80)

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
            self.assertTrue(move.run(action="move", game="Hades", folder="steam").get("unsupported"))
            move.run(action="move", game="Hades", folder="/mnt/games")
        self.assertEqual(self.ran, [("steam_move_install", {"game": "Hades", "folder_index": 1})])


if __name__ == "__main__":
    unittest.main()
