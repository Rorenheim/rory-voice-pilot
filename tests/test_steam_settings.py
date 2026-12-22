"""Matching words to Steam's settings, including short and misheard choice names."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest

import steam_catalog

from voicepilot.skills import steam_settings


class LookupTest(unittest.TestCase):
    """Against the crawled catalog: what people say finds the right place in Steam's settings."""

    def setUp(self):
        steam_catalog.use(self, full=True)

    def best(self, said, n=1):
        return [steam_settings.where(e) for _s, e in steam_settings.lookup(said, 14) if e["kind"] not in ("tab", "submenu")][:n]

    def test_the_words_people_use(self):
        for said, place in {
            "turn on reduce motion": "Accessibility > Reduce Motion", "high contrast mode": "Accessibility > High Contrast Mode",
            "switch the download region to Austria": "Downloads > Download region",
            "shuffle my startup movies": "Customization > Shuffle Startup Movie",
            "show download rates in bits per second": "Downloads > Display download rates in bits per second",
            "enable the http proxy": "Internet > HTTP Proxy > Enable HTTP Proxy",
            "idle controllers should shut down after 15 minutes": "Controller > Show Advanced Settings > Idle Gamepad Shutdown Timeout",
            "turn off the ui sounds": "Audio > Enable UI sounds",
        }.items():
            self.assertIn(place, self.best(said, 10), said)

    def test_choices_are_found_by_their_options_and_other_names(self):
        for said in ("change my boot screen to Special Delivery", "I want the frog deck boot video"):
            self.assertIn("Customization > Startup Movie", self.best(said, 3), said)

    def test_pages_are_named_completely_or_not_at_all(self):
        for said, place in {"open my Display Settings": "Display", "take me to the friends and chat settings": "Friends & Chat",
                            "the chat filtering options": "Friends & Chat > Chat Filtering",
                            "mature content settings": "Store > Mature Content"}.items():
            self.assertEqual(steam_settings.where(steam_settings.page_named(said)), place, said)
        for said in ("pause the music", "start Hades", "close that"):
            self.assertIsNone(steam_settings.page_named(said), said)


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
