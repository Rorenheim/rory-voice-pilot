"""Things that once only worked on the author's PC: the game list, the clipboard and the power limit."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.integrations import clipboard, performance, steam
from voicepilot.skills import games


class Games(unittest.TestCase):
    def test_games_come_from_steams_own_files(self):
        def manifest(appid, name, flags):
            return f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"StateFlags"\t\t"{flags}"\n\t"installdir"\t\t"x"\n}}\n'
        with tempfile.TemporaryDirectory() as root:
            os.makedirs(f"{root}/steamapps")
            for appid, name, flags in ((1, "Hades", 4), (2, "Still Downloading", 1026), (3, "Proton 9.0", 4),
                                       (228980, "Steamworks Common Redistributables", 4)):
                with open(f"{root}/steamapps/appmanifest_{appid}.acf", "w", encoding="utf-8") as handle:
                    handle.write(manifest(appid, name, flags))
            with mock.patch.object(steam, "STEAM_ROOT", root), mock.patch.object(games, "_cache", (0.0, [])):
                self.assertEqual(games.installed(), [{"appid": "1", "name": "Hades"}])


class PowerLimit(unittest.TestCase):
    CARD = {"now": 291, "low": 261, "high": 350}

    def test_only_within_the_cards_range(self):
        with mock.patch.object(performance, "_power_cap", lambda: self.CARD), \
                mock.patch.object(performance.subprocess, "run") as run:
            for watts in (100, 999):
                self.assertEqual(performance.gpu_power(watts)["outcome"], "declined")
            self.assertEqual(performance.gpu_power()["watts"], 291)
            run.assert_not_called()

    def test_a_change_that_did_not_stick_is_not_done(self):
        with mock.patch.object(performance, "_power_cap", lambda: self.CARD), \
                mock.patch.object(performance.subprocess, "run", lambda *a, **k: mock.Mock(returncode=0)):
            self.assertEqual(performance.gpu_power(300)["outcome"], "unverified")

    def test_setting_it_asks_first(self):
        t = capabilities.CAPS["power"]
        self.assertTrue(t.needs_approval({"action": "set_gpu_limit", "watts": 300}))
        self.assertFalse(t.needs_approval({"action": "gpu_limit"}))


class Clipboard(unittest.TestCase):
    def test_kdes_wild_authorization_entry_counts(self):
        from voicepilot.control import x11

        cookie = b"MIT-MAGIC-COOKIE-1"
        entries = [(256, b"other-name", b"0", cookie, b"a"), (65535, b"", b"1", cookie, b"b"), (65535, b"", b"0", cookie, b"c")]
        self.assertEqual(x11.wild_cookie(entries, 0), (cookie, b"c"))
        self.assertIsNone(x11.wild_cookie(entries[:1], 0))

    def test_nothing_to_copy_and_no_clipboard(self):
        self.assertFalse(clipboard.put(" \x00 "))
        with mock.patch.multiple(clipboard, _put_x11=lambda t: False, _put_klipper=lambda t: False, _put_wl_copy=lambda t: False):
            self.assertFalse(clipboard.put("hello"))


if __name__ == "__main__":
    unittest.main()
