import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import os
import tempfile
import unittest
from unittest import mock

from screens import SIZE, App, on_screen, words
from voicepilot.skills import macros, operate, watch


class Recording:
    """Somebody uses an invented app while Rory watches: inputs, app changes and pictures, as watch.Recorder stores them."""

    def __init__(self, folder, app):
        self.folder, self.app, self.t = folder, app, 0.0
        self.inputs, self.screens, self.apps, self.seen = [], [], [], {}
        self.front(app.id)
        self.shot()

    def front(self, name, **more):
        self.apps.append({"app": name, "title": name, "x": 0, "y": 0, "width": SIZE[0], "height": 1000, "t": self.t, **more})

    def shot(self):
        name = f"shot-{len(self.screens):03d}.png"
        self.app.picture().save(os.path.join(self.folder, name))
        self.screens.append({"file": name, "t": self.t})
        self.seen[self.app.picture().convert("L").resize((96, 54)).tobytes()] = words(self.app)

    def click(self, x, y, act=True):
        self.t += 1.0
        self.inputs.append({"kind": "click", "code": "BTN_LEFT", "down": True, "t": self.t,
                            "cursor": {"x": x * SIZE[0], "y": y * SIZE[1], "width": SIZE[0], "height": SIZE[1]}})
        if act:
            self.app.click(x, y)
        self.t += 1.0
        self.shot()

    def use(self, label, option=None):
        c = next(c for c in self.app.controls() if c["label"] == label)
        x0, y0, x1, y1 = c["box"]
        x = x1 - 85 if c["kind"] == "toggle" else x0 + 60
        if option:
            box = dict(self.app._options(c))[option]
            x = (box[0] + box[2]) / 2
        self.click(x / SIZE[0], (y0 + y1) / 2 / SIZE[1])

    def key(self, *codes):
        for code in codes:
            self.t += 0.1
            self.inputs.append({"kind": "key", "code": code, "down": True, "t": self.t})

    def macro(self):
        def read(image, region=None):
            return self.seen[image.convert("L").resize((96, 54)).tobytes()]
        with mock.patch("voicepilot.perceive.ocr.read", read), mock.patch.object(macros, "_ptt_codes", return_value=set()):
            return macros.compile_session(self.folder, {"inputs": self.inputs, "screens": self.screens, "apps": self.apps,
                                                        "routes": [], "start": {"session": "desktop"}})


class WorkflowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def taught(self):
        rec = Recording(self.dir, App("couchtube"))
        rec.click(1840 / SIZE[0] - 100 / SIZE[0], 64 / SIZE[1])       # the gear, a drawing without a name
        rec.use("Subtitles")
        rec.use("Quality", "1080p")
        return rec.macro()

    def replay(self, macro, app, front=None):
        entry = {"id": "x", "command": "my video setup", "macro": macro}
        with on_screen(app), mock.patch.object(watch, "_front", front or (lambda: {"app": "couchtube"})), \
                mock.patch("voicepilot.integrations.ui._logical_size", lambda: (1920.0, 1080.0)):
            return macros.replay(entry)

    def test_it_is_logged_by_app_and_control(self):
        macro = self.taught()
        self.assertEqual(macros.describe(macro), ["Went to Couchtube", "Clicked a spot on the screen", "Set Subtitles to on",
                                                  "Set Quality to 1080p"])

    def test_it_does_the_same_again(self):
        macro, app = self.taught(), App("couchtube")
        self.assertEqual(self.replay(macro, app), (True, "Done: my video setup."))
        self.assertEqual(app.changed(), {"Subtitles": True, "Quality": "1080p"})

    def test_a_switch_is_set_not_flipped(self):
        macro, app = self.taught(), App("couchtube", Subtitles=True, Quality="1080p")
        self.assertTrue(self.replay(macro, app)[0])
        self.assertEqual(app.changed(), {})

    def test_controls_that_moved_are_found(self):
        macro, app = self.taught(), App("couchtube")
        app.spec["pages"]["Settings"].reverse()
        self.assertTrue(self.replay(macro, app)[0])
        self.assertEqual(app.changed(), {"Subtitles": True, "Quality": "1080p"})

    def test_it_stops_where_something_is_missing(self):
        macro, app = self.taught(), App("couchtube")
        app.spec["pages"]["Settings"] = [c for c in app.spec["pages"]["Settings"] if c["label"] != "Subtitles"]
        with mock.patch.object(operate, "run", return_value=(False, "not there")):
            ok, said = self.replay(macro, app)
        self.assertFalse(ok)
        self.assertIn("step 3 of 4", said)
        self.assertEqual(app.changed(), {})                 # the step after it was not done either

    def test_the_way_an_app_was_opened_becomes_one_step(self):
        rec = Recording(self.dir, App("lumen"))
        rec.click(0.5, 0.97, act=False)                      # the panel, below the window
        rec.t += 0.2
        rec.front("", shell=True)
        rec.key("KEY_K", "KEY_E", "KEY_R", "KEY_ENTER")      # searching in the launcher
        rec.t += 1
        rec.front("org.kde.kernel_post")
        rec.key("KEY_LEFTCTRL", "KEY_N")
        self.assertEqual(macros.describe(rec.macro()), ["Went to Kernel post", "Pressed ctrl+n"])

    def test_an_app_that_is_closed_is_started(self):
        front = iter([{"app": "other"}, {"app": "other"}, {"app": "org.kde.dolphin"}, {"app": "org.kde.dolphin"}])
        macro = {"version": macros.VERSION, "steps": [{"type": "app", "app": "org.kde.dolphin", "t": 0}]}
        with mock.patch.object(macros, "_windows", return_value=[]), \
                mock.patch("voicepilot.skills.desktop.open_app", return_value=(True, "Opening Dolphin.")) as opened:
            self.assertTrue(self.replay(macro, App("lumen"), front=lambda: next(front))[0])
        opened.assert_called_once_with("org.kde.dolphin")

    def test_nothing_is_bought_and_no_password_typed(self):
        for step, word in (({"type": "click", "anchor": "Buy now", "x": .5, "y": .5, "t": 0}, "buy"), ({"type": "secret", "t": 0}, "password")):
            app = App("lumen")
            ok, said = self.replay({"version": macros.VERSION, "steps": [step]}, app)
            self.assertFalse(ok)
            self.assertIn(word, said)
            self.assertEqual(app.actions, 0)


class PrivacyTest(unittest.TestCase):
    def test_keys_in_a_password_field_are_never_kept(self):
        inputs = [{"kind": "key", "code": "KEY_A", "down": True, "t": 1.0}, {"kind": "click", "code": "BTN_LEFT", "t": 2.0},
                  {"kind": "key", "code": "KEY_S", "down": True, "t": 2.2}, {"kind": "key", "code": "KEY_X", "down": True, "t": 3.0},
                  {"kind": "key", "code": "KEY_B", "down": True, "t": 6.0}]
        kept = watch._without_secrets(inputs, [(2.5, 4.0)])      # noticed half a second after the click into the field
        self.assertEqual([i.get("code") or i["kind"] for i in kept], ["KEY_A", "BTN_LEFT", "secret", "KEY_B"])

    def test_a_recording_on_disk_has_no_password(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(watch, "SESSIONS", tmp), \
                mock.patch.object(watch, "_system_snapshot", lambda: {}), mock.patch.object(watch, "_journal", lambda *a: []):
            rec = watch.Recorder()
            os.makedirs(rec.dir)
            rec._events = [{"kind": "click", "code": "BTN_LEFT", "down": True, "t": 1.0}, {"kind": "key", "code": "KEY_Q", "down": True, "t": 1.4}]
            rec._secret = [(1.2, float("inf"))]
            rec.stop()
            with open(os.path.join(rec.dir, "session.json"), encoding="utf-8") as handle:
                text = handle.read()
        self.assertNotIn("KEY_Q", text)
        self.assertIn("typed a password (not recorded)", json.loads(text)["how"])


if __name__ == "__main__":
    unittest.main()
