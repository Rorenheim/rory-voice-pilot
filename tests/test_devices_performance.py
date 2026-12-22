"""Bluetooth pairing and battery, the performance check's rules, and Steam's performance overlay."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import asyncio
import base64
import subprocess
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import engine, steps
from voicepilot.bench.simworld import SimWorld
from voicepilot.integrations import bluetooth, performance
from voicepilot.integrations.steam_mcp import server
from test_undo_text_media import run_step

UPOWER = """Device: /org/freedesktop/UPower/devices/keyboard
  model:                Desk Keys
  serial:               aa:aa:aa:aa:aa:01
  keyboard
    present:             yes
    percentage:          206%

Device: /org/freedesktop/UPower/devices/pad
  model:                Xbox Wireless Controller
  serial:               aa:aa:aa:aa:aa:02
  gaming-input
    percentage:          70%

Device: /org/freedesktop/UPower/devices/DisplayDevice
  unknown
    percentage:          0%

Daemon:
  daemon-version:  1.91.5
"""


class Radio:
    """bluetoothctl with two new devices nearby."""

    def __init__(self, pair_says="Pairing successful"):
        self.new = {"AA:AA:AA:AA:AA:10": "JBL Flip 6", "AA:AA:AA:AA:AA:11": "JBL Go 3", "AA:AA:AA:AA:AA:12": "AA-AA-AA-AA-AA-12"}
        self.paired, self.says, self.ran = {}, pair_says, []

    def __call__(self, *args, timeout=12):
        self.ran.append(args)
        if "pair" in args:
            if self.says == "Pairing successful":
                self.paired[args[-1]] = self.new[args[-1]]
            return self.says
        if args == ("devices", "Paired"):
            return "\n".join(f"Device {m} {n}" for m, n in self.paired.items())
        if args == ("devices",):
            return "\n".join(f"Device {m} {n}" for m, n in self.new.items())
        return "Connected: yes" if args[0] == "info" else ""


class BluetoothTests(unittest.TestCase):
    def pair(self, name, **kw):
        radio = Radio(**kw)
        with mock.patch.object(bluetooth, "_ctl", radio):
            return bluetooth.pair(name), radio

    def test_pairs_the_one_that_was_named(self):
        out, radio = self.pair("jbl flip")
        self.assertEqual((out["ok"], out["device"]), (True, "JBL Flip 6"))
        self.assertIn(("trust", "AA:AA:AA:AA:AA:10"), radio.ran)

    def test_an_unclear_name_pairs_nothing(self):
        for name in ("jbl", "headphones", "", "sony"):
            with self.subTest(name):
                out, radio = self.pair(name)
                self.assertFalse(out["ok"])
                self.assertFalse(any("pair" in r for r in radio.ran))
                self.assertNotIn("AA-AA", out["error"])  # nameless devices are not offered

    def test_a_device_that_needs_a_code_is_refused(self):
        out, _ = self.pair("JBL Flip 6", pair_says="Failed to pair: org.bluez.Error.AuthenticationFailed")
        self.assertFalse(out["ok"])
        self.assertIn("needs a code", out["error"])

    def test_pairing_always_asks_and_names_the_device(self):
        t = capabilities.CAPS["bluetooth"]
        self.assertTrue(t.needs_approval({"action": "pair"}))
        self.assertFalse(t.needs_approval({"action": "battery"}))
        self.assertIn("JBL Flip 6", engine._approval_text(t, {"action": "pair", "device": "JBL Flip 6"}))
        with mock.patch("voicepilot.capabilities.needs._call", return_value={"devices": []}):  # nothing near: look first, no yes for nothing
            self.assertEqual(t.open({"action": "pair"}, "pair a new device")[1]["action"], "scan")
        with SimWorld() as w, mock.patch.object(engine, "_wait_for_user", return_value={"yes": False}):
            self.assertFalse(run_step(engine.create("x", "test"), "bluetooth", action="pair", device="JBL Flip 6")["ok"])
            self.assertNotIn("JBL Flip 6", w.bluetooth)

    def test_a_battery_level_that_makes_no_sense_is_not_repeated(self):
        done = subprocess.CompletedProcess([], 0, stdout=UPOWER)
        with mock.patch.object(bluetooth, "paired", return_value=[]), mock.patch("subprocess.run", return_value=done):
            out = bluetooth.battery()
            self.assertIn("Xbox Wireless Controller is at 70 percent", out["message"])
            self.assertIn("Desk Keys doesn't report", out["message"])
            self.assertEqual([d["percent"] for d in bluetooth.battery("controller")["devices"]], [70])

    def test_missing_programs(self):
        with mock.patch("subprocess.run", side_effect=FileNotFoundError):
            self.assertEqual(bluetooth.batteries(), [])
            self.assertTrue(bluetooth.battery()["ok"])


FINE = {"game": "Hades", "gpu_percent": 60, "gpu_c": 70, "gpu_limit_c": 110, "vram_used_gb": 8.0, "vram_gb": 20.0,
        "models_gb": 0.0, "cpu_percent": 30, "busiest_core_percent": 60, "cpu_c": 65, "cpu_limit_c": 95,
        "memory_free_gb": 16.0, "memory_gb": 32.0, "busiest_program": {"name": "chrome", "cpu_percent": 3}}


class PerformanceTests(unittest.TestCase):
    def test_each_cause(self):
        for change, word in (({"memory_free_gb": 1.0}, "Memory is almost full"), ({"gpu_c": 104}, "card is very hot"),
                             ({"cpu_c": 96}, "processor is very hot"), ({"vram_used_gb": 19.6}, "card's memory is full"),
                             ({"busiest_program": {"name": "ffmpeg", "cpu_percent": 45}}, "ffmpeg is busy"),
                             ({"gpu_percent": 99}, "normal in a demanding game"),
                             ({"busiest_core_percent": 99}, "processor is the limit")):
            with self.subTest(word):
                found = performance.causes({**FINE, **change})
                self.assertEqual(len(found), 1)
                self.assertIn(word, found[0])
        self.assertEqual(performance.causes(FINE), [])

    def test_rory_names_its_own_models(self):
        self.assertIn("My own models use 7 GB", performance.causes({**FINE, "vram_used_gb": 19.8, "models_gb": 7.0})[0])

    def test_a_pc_without_readings_gets_no_invented_cause(self):
        blind = {**FINE, "gpu_percent": None, "gpu_c": None, "gpu_limit_c": None, "vram_used_gb": None, "vram_gb": None,
                 "cpu_c": None, "busiest_program": None}
        self.assertEqual(performance.causes(blind), [])
        with mock.patch.object(performance, "sample", return_value=blind):
            self.assertIn("can't read this graphics card", performance.check()["message"])

    def test_without_psutil(self):
        with mock.patch.object(performance, "sample", side_effect=ImportError):
            self.assertEqual(performance.check()["outcome"], "unavailable")

    def test_it_only_reads(self):
        self.assertEqual(capabilities.CAPS["performance"].permission, "read")


def state(value):
    """CMsgSystemPerfState {limits {}, settings {global {.. perf_overlay_level}}}"""
    shared = bytes([0x08, 1, 0x28, value])
    inner = bytes([0x0A, len(shared)]) + shared
    return base64.b64encode(bytes([0x0A, 0, 0x12, len(inner)]) + inner).decode()


class OverlayTests(unittest.TestCase):
    def set(self, level, reports=lambda v: state(v), exists=True):
        now = {"value": 0}

        async def js(body, timeout=8.0):
            if "RegisterForStateChanges" in body:
                return reports(now["value"])
            if "UpdateSettings(" in body:
                now["value"] = base64.b64decode(body.split('"')[1])[-1]
                return True
            return exists
        with mock.patch.object(server, "js", js):
            return asyncio.run(server.set_performance_overlay(level)), now["value"]

    def test_levels_are_translated_and_read_back(self):
        for level, stored in ((0, 0), (1, 4), (2, 1), (3, 2), (4, 3)):
            out, value = self.set(level)
            self.assertEqual((out["ok"], out["after"], value), (True, level, stored))

    def test_what_cannot_be_checked_is_said(self):
        self.assertIsNone(self.set(2, reports=lambda v: None)[0]["verified"])
        self.assertFalse(self.set(2, reports=lambda v: state(0))[0]["ok"])
        self.assertFalse(self.set(9)[0]["ok"])
        self.assertIn("Game Mode", self.set(2, exists=False)[0]["reason"])

    def test_undo_puts_the_level_back(self):
        with SimWorld(session="gamescope", tune={"overlay": 1}) as w:
            run_step(engine.create("a", "test"), "display_tune", setting="overlay", value="4")
            self.assertEqual(w.tune["overlay"], 4)
            self.assertTrue(run_step(engine.create("undo", "test"), "undo")["ok"])
            self.assertEqual(w.tune["overlay"], 1)


if __name__ == "__main__":
    unittest.main()
