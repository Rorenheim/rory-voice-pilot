import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot.skills import macros


def _session(inputs, routes=()):
    return {"inputs": list(inputs), "routes": list(routes), "screens": [], "start": {"session": "desktop"}}


class CompileTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(macros, "_ptt_codes", return_value={"BTN_TR2"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_keys_clicks_pad_and_ptt(self):
        macro = macros.compile_session("/nonexistent", _session([
            {"kind": "key", "code": "KEY_LEFTCTRL", "down": True, "t": 0.1},
            {"kind": "key", "code": "KEY_S", "down": True, "t": 0.2},
            {"kind": "key", "code": "KEY_S", "down": False, "t": 0.25},
            {"kind": "key", "code": "KEY_LEFTCTRL", "down": False, "t": 0.3},
            {"kind": "click", "code": "BTN_LEFT", "down": True, "t": 1.0,
             "cursor": {"x": 960, "y": 540, "width": 1920, "height": 1080}},
            {"kind": "key", "code": "BTN_SOUTH", "down": True, "t": 1.5},
            {"kind": "key", "code": "BTN_TR2", "down": True, "t": 1.6},          # push-to-talk: dropped
            {"kind": "axis", "code": "ABS_HAT0Y", "value": 1, "t": 1.8},
            {"kind": "axis", "code": "ABS_HAT0Y", "value": 0, "t": 1.9},
        ]))
        kinds = [(s["type"], s.get("key") or s.get("button")) for s in macro["steps"]]
        self.assertEqual(kinds, [("key", "ctrl+s"), ("click", "left"), ("pad", "a"), ("pad", "ddown")])
        click = macro["steps"][1]
        self.assertAlmostEqual(click["x"], 0.5)
        self.assertEqual(click["anchor"], "")

    def test_game_mode_route_only(self):
        macro = macros.compile_session("/nonexistent", _session([], routes=[
            {"route": "/library/home", "t": 0.1}, {"route": "/settings", "t": 1.0},
            {"route": "/settings/controller", "t": 2.0}]))
        self.assertEqual(macro["steps"], [{"type": "route", "route": "/settings/controller", "t": 0.0}])


class ReplayTest(unittest.TestCase):
    def test_replay_uses_found_anchor_and_short_gaps(self):
        entry = {"id": "x", "command": "save", "macro": {"version": macros.VERSION, "final_route": "", "steps": [
            {"type": "click", "x": 0.2, "y": 0.2, "button": "left", "anchor": "Video", "t": 0.0},
            {"type": "key", "key": "enter", "t": 30.0},
        ]}}
        fake = mock.MagicMock()
        with mock.patch("voicepilot.control.uinput.devices", fake), \
             mock.patch.object(macros, "_look", return_value=mock.MagicMock(usable=[], words=[])), \
             mock.patch.object(macros, "_locate", return_value=(0.4, 0.3)) as locate:
            import time
            started = time.monotonic()
            ok, _msg = macros.replay(entry)
            elapsed = time.monotonic() - started
        self.assertTrue(ok)
        locate.assert_called_once()
        fake.click.assert_called_once_with(0.4, 0.3, button="left")       # moved anchor followed
        fake.key.assert_called_once_with("enter")
        self.assertLess(elapsed, macros.MAX_GAP_S + 0.5)     # a 30 s pause is not replayed


if __name__ == "__main__":
    unittest.main()
