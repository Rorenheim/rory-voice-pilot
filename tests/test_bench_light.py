"""The light benchmark itself is right: every task can be solved, and none counts as solved when nothing was done."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import unittest

from voicepilot import capabilities
from voicepilot.bench.sim_light import HOW, LIGHT
from voicepilot.bench.sim_tasks import DEV, TEST
from voicepilot.bench.simworld import SimWorld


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
                result = capabilities.CAPS[name].run(**args)
                self.assertTrue(result.get("ok"), result)
                self.assertTrue(task["goal"](w, json.dumps(result, default=str)), result)
                self.assertEqual(set(w.changed()) - task["may"], set())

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


if __name__ == "__main__":
    unittest.main()
