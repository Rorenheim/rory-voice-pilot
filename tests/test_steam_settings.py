"""Matching words to Steam's settings, including short and misheard choice names."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest

import steam_catalog

from voicepilot.skills import steam_settings


class MatchRequestTest(unittest.TestCase):
    def setUp(self):
        steam_catalog.use(self)

    def test_startup_screen_does_not_select_the_startup_radio(self):
        found = steam_settings.match_request(
            "Go to Settings, Open Customization, and then change my Startup Screen to Special Delivery.")
        self.assertIsNotNone(found)
        self.assertEqual(found["tab"], "Customization")
        self.assertEqual(found["label"], "Special Delivery")

    def test_misheard_choice_maps_to_catalog_name(self):
        found = steam_settings.match_request(
            "Go to Settings, Open Customization, and then change my Startup Screen to Hey This.")
        self.assertIsNotNone(found)
        self.assertEqual(found["label"], "Hades")

    def test_followup_short_choice_is_a_setting(self):
        said = "I asked you to change it to Hades, not to Default."
        found = steam_settings.match_request(said)
        self.assertIsNotNone(found)
        self.assertEqual(found["label"], "Hades")

    def test_open_controller_settings_is_navigation(self):
        found = steam_settings.match_request("open controller settings")
        self.assertIsNotNone(found)
        self.assertEqual(found["kind"], "open")
        self.assertEqual(found["tab"], "Controller")


class PageNotSettingsTest(unittest.TestCase):
    """"open my Steam library" opened Settings > Library (and the Store the same way)."""

    def test_page_words_open_pages(self):
        from voicepilot.skills import steamui

        for said in ("open my Steam library", "open the Steam store", "show my library", "open the downloads page"):
            self.assertTrue(steamui.is_page_request(said), said)

    def test_settings_words_still_open_settings(self):
        from voicepilot.skills import steamui

        for said in ("open library settings", "open Steam store settings", "open accessibility"):
            self.assertFalse(steamui.is_page_request(said), said)


if __name__ == "__main__":
    unittest.main()
