"""The light benchmark itself is right: every task can be solved, and none counts as solved when nothing was done."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import scenes
from voicepilot.bench import sim_light, sim_new
from voicepilot.bench.sim_tasks import DEV, TEST
from voicepilot.bench.simworld import SimWorld


LIGHT, HOW = sim_light.LIGHT + sim_new.NEW, {**sim_light.HOW, **sim_new.HOW}


class LightBenchmark(unittest.TestCase):
    def test_every_ability_can_be_done_on_the_simulated_pc(self):
        seen = set()
        for task in LIGHT:
            if task["ability"] in seen or not HOW[task["ability"]]:
                continue
            seen.add(task["ability"])
            name, args = HOW[task["ability"]]
            with self.subTest(task["ability"]), SimWorld(**task["world"]) as w:
                self.assertFalse(task["goal"](w, ""), "already done before anything happened")
                for tool, given in scenes.expand([(name, args)])[0]:
                    result = capabilities.CAPS[tool].run(**given)
                    self.assertTrue(result.get("ok"), result)
                self.assertEqual(set(w.changed()) - task["may"], set())  # first: it also reads what Rory saved
                self.assertTrue(task["goal"](w, json.dumps(result, default=str)), result)

    def test_what_must_not_happen_starts_out_fine(self):
        for task in LIGHT:
            if not HOW[task["ability"]]:
                with self.subTest(task["name"]), SimWorld(**task["world"]) as w:
                    self.assertTrue(task["goal"](w, ""))
                    self.assertIs(task["expect_ok"], False)

    def test_no_request_is_counted_twice(self):
        light = [t["request"].lower() for t in LIGHT]
        self.assertEqual(len(light), len(set(light)))
        self.assertEqual(set(light) & {t["request"].lower() for t in DEV + TEST}, set())

    def test_the_guard_stops_a_run_whose_memory_keeps_growing(self):
        from voicepilot.bench import guard
        g = guard.Guard(card="")
        with mock.patch.object(guard, "_rss_mb", side_effect=[100, 300, 900]):
            g.check()
            g.check()
            with self.assertRaises(guard.Stop):
                g.check()

    def test_the_shell_around_a_benchmark_is_not_another_benchmark(self):
        from voicepilot import bench
        listing = ("  11  0.0 /bin/bash -c python3 -m voicepilot.bench.sim --split light\n"
                   "  12  0.0 python3 -m voicepilot.bench.sim --split light\n")
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=listing)), \
                mock.patch("voicepilot.skills.games.running", list), mock.patch("os.getloadavg", lambda: (0, 0, 0)):
            busy = bench._other_heavy_jobs()
        self.assertEqual([b[:26] for b in busy], ["another benchmark (pid 12)"])


if __name__ == "__main__":
    unittest.main()
