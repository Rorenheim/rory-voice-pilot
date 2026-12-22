import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from screens import App, on_screen, words
from voicepilot.bench.sim_apps import APPS
from voicepilot.perceive import controls
from voicepilot.skills import agent, operate


def model(*turns):
    """Stands in for the model: (step, [(control name, value)]) for each turn; it gets every yes/no question right."""
    turns = list(turns)

    def choose(_goal, listed, _page, _hints=""):
        step, wanted = turns.pop(0) if turns else ("not_here", [])
        return step, [(c, v) for name, v in wanted for c in listed if c.name == name][:len(wanted)]
    return choose


class ControlsTest(unittest.TestCase):
    def test_states_are_read_from_the_picture(self):
        right = wrong = 0
        for key, spec in APPS.items():
            if spec.get("blind"):
                continue
            for page in spec["pages"]:
                app = App(key, page)
                found = {c.name: c for c in controls.from_picture(app.picture(), words(app))}
                for c in app.controls():
                    if c["kind"] in ("toggle", "slider", "choice"):
                        got, want = found.get(c["label"]), app.values[c["label"]]
                        same = got and got.state is not None and (abs(got.state - want) <= 3 if c["kind"] == "slider" else got.state == want)
                        right, wrong = right + bool(same), wrong + (not same)
        self.assertGreaterEqual(right, 0.9 * (right + wrong), (right, wrong))

    def test_a_flipped_switch_is_a_change_and_a_clock_is_not(self):
        app = App("lumen", "Settings")
        with on_screen(app):
            before = agent.Observation()
            app.values["Gapless playback"] = True
            after = agent.Observation()
            self.assertTrue(after.differs(before, (0.85, 0.28)))
            self.assertFalse(agent.Observation().differs(after))
        a, b = mock.Mock(spec=[]), mock.Mock(spec=[])
        for o, clock in ((a, "12:01"), (b, "12:02")):
            o.digest, o.controls, o.small, o.words = clock, {}, bytes(480 * 270), [mock.Mock(text="Songs"), mock.Mock(text=clock)]
        self.assertFalse(agent.Observation.differs(a, b))

    def test_the_tree_gives_name_state_and_place(self):
        found = controls.from_tree([
            {"role": "check box", "name": "Wrap lines", "states": ["showing", "checked"], "click_at": [100, 50]},
            {"role": "slider", "name": "Zoom", "value": 5, "value_max": 10, "rect": {"x": 100, "y": 90, "width": 200, "height": 20}, "click_at": [200, 100]},
            {"role": "password text", "name": "Password", "click_at": [100, 150]},
            {"role": "push button", "name": "Elsewhere", "click_at": None}], 1000, 500)
        self.assertEqual([(c.kind, c.name, c.state) for c in found], [("switch", "Wrap lines", True), ("slider", "Zoom", 50)])
        self.assertEqual((found[0].x, found[0].y), (0.1, 0.1))


class OperateTest(unittest.TestCase):
    def use(self, app, *turns, goal="do it", way=None, **decided):
        def way_of(_goal, listed, page):
            return next((c for c in listed if c.name == way and way.lower() not in page.opened), None)
        with on_screen(app), mock.patch.object(operate, "_choose", model(*turns)), mock.patch.object(operate, "_way", way_of), \
                mock.patch.object(operate, "_fits", lambda *a: decided.get("fits", True)), mock.patch.object(operate, "_complete", lambda *a: True), \
                mock.patch.object(operate, "_is_it", lambda *a: decided.get("final", True)), \
                mock.patch.object(operate, "_value", lambda g, c, v: {"on": True, "off": False}.get(v, int(v) if v.isdigit() else v)):
            return operate.run(goal)

    def test_a_switch_on_another_page(self):
        app = App("lumen")
        self.assertEqual(self.use(app, ("open", []), ("set", [("Dark mode", "off")]), way="Settings"), (True, "Dark mode is off."))
        self.assertEqual(app.changed(), {"Dark mode": False})

    def test_sliders_and_choices_are_checked(self):
        app = App("lumen", "Equalizer")
        self.assertTrue(self.use(app, ("set", [("Bass", "100")]))[0])
        self.assertGreaterEqual(app.values["Bass"], 96)
        app = App("couchtube", "Settings")
        self.assertEqual(self.use(app, ("set", [("Quality", "1080p")])), (True, "Quality is at 1080p."))
        self.assertEqual(app.changed(), {"Quality": "1080p"})

    def test_two_switches_and_one_that_is_right_already(self):
        app = App("couchtube", "Settings")
        ok, said = self.use(app, ("set", [("Subtitles", "on"), ("Autoplay", "on")]))
        self.assertTrue(ok)
        self.assertIn("already on", said)
        self.assertEqual(app.changed(), {"Subtitles": True})

    def test_a_dead_control_is_not_called_done(self):
        app = App("lumen", "Settings")
        app.click = lambda *a, **k: None
        ok, said = self.use(app, ("set", [("Dark mode", "off")]))
        self.assertFalse(ok)
        self.assertIn("didn't change", said)

    def test_looking_around_never_says_yes(self):
        app = App("couchtube", "History")
        self.use(app, ("open", []), ("not_here", []), way="Clear history", final=False)
        self.assertEqual(app.changed(), {})

    def test_what_changes_things_is_no_way_to_look(self):
        listed = [controls.Control("item", n, 0.5, 0.5) for n in ("Clear history", "Yes", "Uninstall", "Settings")]
        with mock.patch.object(operate.llm, "decide", return_value=[1.0]) as decide:
            self.assertEqual(operate._way("dark mode", listed, operate.Page()).name, "Settings")
        self.assertEqual(decide.call_args[0][2], ["Settings"])

    def test_text_comes_from_the_user(self):
        self.assertTrue(operate._was_said("jazz", "search for jazz"))
        self.assertFalse(operate._was_said("Book Title", "add a book"))
        self.assertFalse(operate._was_said("add a book", "add a book"))

    def test_nothing_usable_is_left_to_the_other_way(self):
        app = App("lumen")
        with on_screen(app), mock.patch("voicepilot.perceive.ocr.read", lambda *a, **k: []):
            self.assertIsNone(operate.run("anything"))


if __name__ == "__main__":
    unittest.main()
