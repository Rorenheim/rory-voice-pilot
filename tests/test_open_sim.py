"""The 500 open requests: every world starts, no goal is met before anything was done, nothing gives the answer away."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import isolate  # noqa: E402, F401
from voicepilot.bench import sim_open, sim_pcs  # noqa: E402
from voicepilot.bench.sim_apps import APPS, App  # noqa: E402


class OpenSet(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(len(sim_open.tuning()), 300)
        self.assertEqual(len(sim_open.blind_slots()), 200)
        self.assertEqual(len({t["name"] for t in sim_open.tuning()}), 300)

    def test_a_share_is_the_same_requests_every_time_and_keeps_the_mix(self):
        from collections import Counter

        rows, slots = sim_open.part(sim_open.tuning(), 0.7), sim_open.part(sim_open.blind_slots(), 0.7)
        self.assertEqual((len(rows), len(slots)), (210, 140))
        self.assertEqual([t["name"] for t in rows], [t["name"] for t in sim_open.part(sim_open.tuning(), 0.7)])
        for kind, n in Counter(t["kind"] for t in sim_open.tuning()).items():
            self.assertAlmostEqual(sum(t["kind"] == kind for t in rows), 0.7 * n, delta=1.5, msg=kind)

    def test_blind_part_shares_no_pc_and_no_app(self):
        self.assertFalse({t["pc"] for t in sim_open.tuning()} & set(sim_pcs.BLIND))
        self.assertFalse(any(APPS[t["world"]["app"].split("/")[0]].get("blind") for t in sim_open.tuning() if t["world"].get("app")))

    def test_every_world_starts_and_no_goal_is_met_already(self):
        slots = [sim_open._task(s["card"], s["slot"], s["means"], s["pc"], s["n"], True) for s in sim_open.blind_slots()]
        seen = set()
        for t in sim_open.tuning() + slots:
            same = (t["kind"], str(t["world"]), t["pc"], t["name"].rstrip("_2345"))
            if same in seen:
                continue
            seen.add(same)
            with self.subTest(t["name"]), sim_pcs.world(t["pc"], **t["world"]) as w:
                self.assertEqual(w.changed(), [])
                if t["kind"] != "no" and t["name"] != "settings_steam":
                    self.assertFalse(t["goal"](w, ""), "met before anything was done")

    def test_a_setting_that_steam_moved_is_found_again(self):
        from unittest import mock

        from voicepilot.skills import steam_settings as ss

        def choice(_system, _goal, hits, extra):
            at = next((i for i, e in enumerate(hits) if e["name"] == "Reduce Motion"), -1)
            return {"line": at, **({"change": "on", "value": ""} if extra else {})}
        with sim_pcs.world("bedroom", steam_page="library") as w, mock.patch.object(ss, "_choose", choice):
            before = dict(w.dom.values)
            ok, message = ss.change("reduce motion on")
            self.assertTrue(ok, message)
            self.assertEqual(ss.read("Reduce Motion")["value"], "on")
            self.assertEqual({e["tab"] for e in ss.entries() if e["name"] == "Reduce Motion"}, {"Display"}, "not remembered")
            self.assertEqual([k.split("/")[-1] for k, v in w.dom.values.items() if before.get(k) != v], ["Reduce Motion"])
        with sim_pcs.world("bedroom", steam_page="library"), mock.patch.object(ss, "_choose", choice):
            self.assertTrue(ss.read("Reduce Motion")["ok"])

    def test_the_prompt_holds_no_answers(self):
        from voicepilot import capabilities
        from voicepilot.agent import steps

        text = steps.PROMPT + " ".join(t.description for t in capabilities.CAPS.values())
        for pc in sim_pcs.PCS.values():
            for name in [*pc["games"], *pc["sinks"], *pc["friends"]]:
                if len(name) > 3 and name not in ("Control", "Tunic", "Inside", "Stray", "Unpacking"):
                    self.assertFalse(name in text, name)
        for app in APPS.values():
            self.assertFalse(app["name"] in text, app["name"])


class Apps(unittest.TestCase):
    def test_clicks_land_where_the_picture_shows_the_control(self):
        app = App("lumen", "Settings")
        box = next(c["box"] for c in app.controls() if c["label"] == "Gapless playback")
        app.click((box[2] - 80) / 1920, (box[1] + box[3]) / 2 / 1080)
        self.assertEqual(app.changed(), {"Gapless playback": True})

    def test_controller_reaches_a_nested_page(self):
        app = App("brickfall")
        for key in ("ddown", "ddown", "a", "ddown", "a", "ddown", "a"):
            app.pad_button(key)
        self.assertEqual((app.page, app.changed()), ("Video", {"Motion blur": False}))

    def test_a_setting_keeps_its_role_when_steam_moved_or_renamed_it(self):
        with sim_pcs.world("attic") as w:
            self.assertIn(w.key("Display/Enable HDR"), w.values)
            self.assertTrue(re.search("Dynamic", w.key("Display/Enable HDR")))
        with sim_pcs.world("bedroom") as w:
            self.assertIn(w.key("Accessibility/Reduce Motion"), w.values)


if __name__ == "__main__":
    unittest.main()
