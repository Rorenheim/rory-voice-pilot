"""The sleep timer and the settings a game keeps while it runs."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import time
import unittest
from datetime import datetime
from unittest import mock

from voicepilot import capabilities, daemon
from voicepilot.agent import engine, entry, steps, store
from voicepilot.bench.simworld import SimWorld
from voicepilot.core import watchers
from test_undo_text_media import run_step

YES = mock.patch.object(engine, "_wait_for_user", return_value={"yes": True})


class Base(unittest.TestCase):
    def setUp(self):
        watchers._warning = watchers._finished_since = None
        watchers._gone = 0
        self.told = []
        for p in (mock.patch.object(watchers, "_tell", lambda text: self.told.append(text) or True),
                  mock.patch.object(watchers, "_card", lambda text: None)):
            p.start()
            self.addCleanup(p.stop)

    def step(self, name, /, **args):
        return run_step(engine.create("x", "test"), name, **args)


class SleepTimer(Base):
    def test_it_asks_warns_then_acts_once(self):
        with SimWorld() as w, YES as asked:
            out = self.step("power", action="shutdown", when="in 30 minutes")
            self.assertIn("Shut down the PC today at" if "today" in out["message"] else "Shut down the PC", asked.call_args.args[3])
            self.assertIn("will shut down", out["message"])
            due = watchers.pending()["due"]
            watchers.tick(due - 300)
            self.assertEqual((self.told, w.power), ([], []))
            watchers.tick(due - 60)
            self.assertIn("in one minute", self.told[0])
            watchers.tick(due - 5)
            self.assertEqual(w.power, [])
            watchers.tick(due + 1)
            watchers.tick(due + 2)
            self.assertEqual(w.power, ["shutdown"])
            self.assertIsNone(watchers.pending())

    def test_no_means_no_timer(self):
        with SimWorld(), mock.patch.object(engine, "_wait_for_user", return_value={"yes": False}):
            self.step("power", action="sleep", when="in 10 minutes")
            self.assertIsNone(watchers.pending())

    def test_a_cancelled_warning_does_nothing(self):
        for how in ("words", "button", "tool"):
            with self.subTest(how), SimWorld() as w, YES:
                self.step("power", action="shutdown", when="in 5 minutes")
                due = watchers.pending()["due"]
                watchers.tick(due - 60)
                self.assertTrue(watchers.warning())
                if how == "words":
                    ok, said = daemon.Pilot._handle(mock.Mock(_help_text=lambda t: t), mock.Mock(), {}, mock.Mock(), "stop")
                    self.assertIn("stays on", said)
                elif how == "button":
                    pilot = mock.Mock(busy=False, capture=mock.Mock(active=False))
                    daemon.Pilot.on_press(pilot)
                    pilot._listen.assert_not_called()
                else:
                    self.step("power", action="cancel_timer")
                watchers.tick(due + 1)
                self.assertEqual(w.power, [])

    def test_a_missed_timer_is_dropped(self):
        with SimWorld() as w, YES:
            self.step("power", action="shutdown", when="in 5 minutes")
            watchers.tick(watchers.pending()["due"] + 3600)  # the PC was off
            self.assertIsNone(watchers.pending())
            self.step("power", action="shutdown", when="in 5 minutes")
            due = watchers.pending()["due"]
            watchers.tick(due - 60)
            watchers.tick(due + 3600)  # asleep during the warning
            self.assertEqual((w.power, watchers.pending()), ([], None))

    def test_no_way_to_warn_means_no_shutdown(self):
        with SimWorld() as w, YES, mock.patch.object(watchers, "_tell", return_value=False):
            self.step("power", action="shutdown", when="in 5 minutes")
            due = watchers.pending()["due"]
            watchers.tick(due - 60)
            watchers.tick(due + 1)
            self.assertEqual((w.power, watchers.pending()), ([], None))

    def test_after_the_downloads(self):
        # a PC that was started a minute ago, like the machines that run these tests on GitHub
        with SimWorld() as w, YES, mock.patch.object(time, "clock_gettime", return_value=60.0):
            self.step("power", action="shutdown", when="downloads finished")
            now = time.time()
            watchers.tick(now)
            w.downloads = {"Hades": "done"}
            watchers.tick(now + 10)
            self.assertEqual(self.told, [])  # it could be the gap between two downloads
            with mock.patch.object(watchers, "_unfinished", return_value=None):
                watchers.tick(now + 100)
            self.assertEqual(self.told, [])  # not readable is not finished
            watchers.tick(now + 110)
            watchers.tick(now + 160)
            self.assertEqual(len(self.told), 1)
            watchers.tick(now + 221)
            self.assertEqual(w.power, ["shutdown"])

    def test_nothing_downloading_sets_nothing(self):
        with SimWorld(downloads={}), YES:
            self.assertIn("nothing is downloading", self.step("power", action="sleep", when="downloads finished")["error"])

    def test_downloads_timer_from_before_a_restart(self):
        with SimWorld(), YES:
            self.step("power", action="shutdown", when="downloads finished")
            store.execute("UPDATE power_timers SET created=1")
            watchers.tick()
            self.assertIsNone(watchers.pending())

    def test_times(self):
        night = datetime(2026, 12, 22, 22, 15)
        for said, hour, minute in (("at 11", 23, 0), ("at 7:30", 7, 30), ("at 1", 1, 0), ("30 minutes", 22, 45),
                                   ("in half an hour", 22, 45), ("at 11 pm", 23, 0), ("tomorrow at 9", 9, 0), ("at 23:10", 23, 10)):
            with self.subTest(said):
                due = watchers.parse(said, night)
                self.assertEqual((due.hour, due.minute), (hour, minute))
                self.assertGreater(due, night)
        self.assertIsNone(watchers.parse("later", night))

    def test_a_forgotten_time_never_means_now(self):
        for said in ("shut down in 20 minutes", "turn the pc off at 11 pm", "shut down when the downloads are done"):
            self.assertTrue(steps._tidy("power", {"action": "shutdown"}, said).get("when"), said)
        self.assertFalse(steps._tidy("power", {"action": "shutdown"}, "shut down the pc").get("when"))
        self.assertEqual(watchers.question("shutdown"), "Shut down the PC now?")

    def test_spoken_power_requests_reach_the_question(self):
        with SimWorld():
            for said in ("shut down the pc in 30 minutes", "reboot", "uninstall Hades"):
                self.assertIsNone(entry._answered(said, None, None, {}), said)
            self.assertEqual(entry._answered("quit to desktop", None, None, {})[1], "That action is blocked.")
        for action in ("sleep", "restart", "shutdown"):
            self.assertTrue(capabilities.CAPS["power"].needs_approval({"action": action, "when": "in 1 hour"}))


class GameProfile(Base):
    def make(self, **settings):
        self.assertTrue(self.step("game_profile", action="set", game="Hades", **settings)["ok"])

    def test_set_at_the_start_and_put_back_at_the_end(self):
        with SimWorld(session="gamescope", tune={"fps_limit": 0}) as w:
            self.make(fps_limit=60, hdr=False, output="USB Headset")
            watchers._profile_tick()
            self.assertEqual((w.hdr, w.sink), (True, "TV (HDMI)"))
            w.running = "Hades"
            watchers._profile_tick()
            self.assertEqual((w.tune["fps_limit"], w.hdr, w.sink), (60, False, "USB Headset"))
            w.running = ""
            watchers._profile_tick()
            self.assertEqual(w.hdr, False)  # one check could be a launcher handing over
            watchers._profile_tick()
            self.assertEqual((w.tune["fps_limit"], w.hdr, w.sink), (0, True, "TV (HDMI)"))

    def test_what_the_user_changed_stays(self):
        with SimWorld(session="gamescope", running="Hades") as w:
            self.make(hdr=False, output="USB Headset")
            watchers._profile_tick()
            w.sink = "Desk Speakers"
            w.running = ""
            watchers._profile_tick()
            watchers._profile_tick()
            self.assertEqual((w.hdr, w.sink), (True, "Desk Speakers"))

    def test_restored_after_a_crash(self):
        with SimWorld(running="Hades") as w:
            self.make(hdr=False)
            real = watchers._set
            with mock.patch.object(watchers, "_set", lambda k, v: real(k, v) and (_ for _ in ()).throw(RuntimeError("crash"))):
                self.assertRaises(RuntimeError, watchers._profile_tick)
            self.assertFalse(w.hdr)
            w.running = ""
            watchers._gone = 0  # Rory starts again
            watchers._profile_tick()
            watchers._profile_tick()
            self.assertTrue(w.hdr)

    def test_list_delete_and_nothing_given(self):
        with SimWorld():
            self.assertFalse(self.step("game_profile", action="set", game="Hades")["ok"])
            self.make(hdr=True)
            self.make(fps_limit=40)
            self.assertEqual(self.step("game_profile", action="list")["profiles"], [{"game": "Hades", "hdr": True, "fps_limit": 40}])
            self.assertTrue(self.step("game_profile", action="delete", game="Hades")["ok"])
            self.assertEqual(watchers.profiles(), [])

    def test_the_desktop_has_no_fps_limit(self):
        with SimWorld(running="Hades") as w:
            out = self.step("game_profile", action="set", fps_limit=60)
            self.assertIn("Game Mode only", out["message"])
            watchers._profile_tick()
            self.assertNotIn("fps_limit", w.tune)

    def test_the_panel_lists_and_deletes(self):
        from voicepilot.api import server

        handle = server._api
        with SimWorld(timer=("sleep", 30), scenes={"movie night": [["audio_volume", {"percent": 30}]]},
                      profiles={"Hades": {"hdr": False}}):
            got = handle("saved", {})
            self.assertIn("go to sleep", got["timer"])
            self.assertEqual(got["profiles"][0]["text"], "HDR off")
            self.assertIn("30", got["scenes"][0]["text"])
            for kind, name in (("timer", ""), ("scene", "movie night"), ("profile", got["profiles"][0]["appid"])):
                self.assertTrue(handle("saved_delete", {"kind": kind, "name": name})["deleted"])
            got = handle("saved", {})
            self.assertEqual((got["timer"], got["profiles"], got["scenes"]), ("", [], []))


if __name__ == "__main__":
    unittest.main()
