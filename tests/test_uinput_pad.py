"""Virtual pad stays connected for a whole command thread."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot.control.uinput import Devices


class FakePad:
    def __init__(self, *args, **kwargs):
        self.closed = False
        self.writes = []

    def write(self, *args):
        self.writes.append(args)

    def syn(self):
        pass

    def close(self):
        self.closed = True


class PadHoldTest(unittest.TestCase):
    def test_start_does_not_connect_the_pad(self):
        devices = Devices()
        with mock.patch("voicepilot.control.uinput.live_session.session", return_value="gamescope"), \
             mock.patch("voicepilot.control.uinput.gamescope_input.start", return_value=True), \
             mock.patch.object(devices, "_gamepad") as gamepad:
            devices.start()
        gamepad.assert_not_called()
        self.assertIsNone(devices._pad)

    def test_nested_holds_keep_one_pad_until_the_thread_ends(self):
        devices = Devices()
        pads = []

        def make_pad(*args, **kwargs):
            pad = FakePad()
            pads.append(pad)
            return pad

        with mock.patch("voicepilot.control.uinput.UInput", side_effect=make_pad), \
             mock.patch("voicepilot.control.uinput.time.sleep"):
            devices.hold_pad()
            devices.hold_pad()
            devices.pad_button("a")
            devices.pad_button("ddown")
            self.assertEqual(len(pads), 1)
            devices.release_pad()
            self.assertFalse(pads[0].closed)
            devices.drop_idle_pad()
            self.assertFalse(pads[0].closed)
            devices.release_pad()
            self.assertTrue(pads[0].closed)
            self.assertIsNone(devices._pad)

    def test_idle_drop_disconnects_a_lazily_created_pad(self):
        devices = Devices()
        pads = []

        def make_pad(*args, **kwargs):
            pad = FakePad()
            pads.append(pad)
            return pad

        with mock.patch("voicepilot.control.uinput.UInput", side_effect=make_pad), \
             mock.patch("voicepilot.control.uinput.time.sleep"):
            devices.pad_button("a")
            self.assertEqual(len(pads), 1)
            devices.drop_idle_pad()
            self.assertTrue(pads[0].closed)
            self.assertIsNone(devices._pad)
