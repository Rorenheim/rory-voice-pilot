"""Wake word stage 1, the pill's short line, and Gamescope MCP tools against a fake display."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot.hud.text import LIMIT, short
from voicepilot.voice import wake


class WakeStageOne(unittest.TestCase):
    def test_accepts_the_three_phrases(self):
        for text in ("rory", "hey rory", "hi rory", "hey rory [unk]", "hi rory [unk] [unk]", "[unk] hey rory"):
            self.assertTrue(wake.heard_wake(text), text)

    def test_rejects_mid_sentence_and_old_mishears(self):
        for text in ("[unk] lori", "lori", "[unk] [unk] rory", "a rory", "[unk] [unk] hey rory", "", "[unk]",
                     "hey rory [unk] rory"):
            self.assertFalse(wake.heard_wake(text), text)

    def test_whisper_confirmation_pattern(self):
        for text in ("Hey Rory, open Steam.", "Rory.", "Hi Rory", "hey, rory open cuphead"):
            self.assertTrue(wake.STRIP.match(text), text)
        for text in ("I'm not a little.", "Open Steam settings.", "Sorry, what?", "So I told her"):
            self.assertFalse(wake.STRIP.match(text), text)

    def test_confirm_reads_whisper(self):
        with mock.patch("voicepilot.voice.stt.hear", return_value=("Hey Rory, open Steam.", {})):
            self.assertEqual(wake.confirm(b"\0" * 3200), (True, "Hey Rory, open Steam."))
        with mock.patch("voicepilot.voice.stt.hear", return_value=("I'm not a little.", {})):
            self.assertFalse(wake.confirm(b"\0" * 3200)[0])

    def test_confirm_trusts_vosk_when_whisper_fails(self):
        with mock.patch("voicepilot.voice.stt.hear", side_effect=OSError("down")):
            self.assertTrue(wake.confirm(b"\0" * 3200)[0])


class PillText(unittest.TestCase):
    def test_step_words_become_progressive(self):
        self.assertEqual(short("acting", step_text="Open Steam settings"), "Opening Steam settings")

    def test_tool_names_and_quotes_are_dropped(self):
        line = short("acting", detail="Running steam_open_settings (tab=general)")
        self.assertNotIn("_", line)
        self.assertNotIn("(", line)

    def test_always_short(self):
        for stage in ("acting", "looking", "waiting", "thinking", "done"):
            line = short(stage, detail="Go to the customization tab in Steam settings and change the startup movie "
                                       "to something different, then confirm it", step_text="x" * 80)
            self.assertLessEqual(len(line), LIMIT, (stage, line))

    def test_fixed_stages(self):
        self.assertEqual(short("listening"), "Listening")
        self.assertEqual(short("failed", detail="a long explanation of why"), "Couldn't do that")
        self.assertEqual(short("done", detail="Muted Deadlock"), "Muted Deadlock")
        self.assertEqual(short("done", detail="Steam settings were opened and the tab was found."), "Done")


class PillGoesAway(unittest.TestCase):
    """gamescope keeps the last frame of an unmapped overlay, so an empty one must be drawn before hiding."""

    def setUp(self):
        try:
            from voicepilot.hud import hud
        except (ImportError, ValueError) as exc:
            self.skipTest(f"no GTK: {exc}")
        self.hud = hud
        self.pill = mock.Mock(leaving=True, pill_on=True, appear=0.0, note=None, note_appear=0.0, tick_at=0.0)
        self.pill._empty = lambda: hud.Pill._empty(self.pill)

    def test_an_empty_frame_comes_before_the_unmap(self):
        with mock.patch.object(self.hud.GLib, "timeout_add") as later:
            self.assertFalse(self.hud.Pill._tick(self.pill))
        self.pill.queue_draw.assert_called_once()
        self.pill.hide.assert_not_called()
        later.assert_called_once_with(self.hud.EMPTY_MS, self.pill._unmap)
        self.hud.Pill._unmap(self.pill)
        self.pill.hide.assert_called_once()

    def test_a_new_state_meanwhile_keeps_the_window(self):
        self.hud.Pill._unmap(self.pill)  # pill_on: something is showing again
        self.pill.hide.assert_not_called()


class FakeDisplay:
    def __init__(self):
        self.atoms = {}

    def read(self, names=()):
        return {n: self.atoms[n] for n in names if n in self.atoms}

    def write(self, atom, values):
        from voicepilot.integrations.gamescope_mcp import server as g

        if atom in g.STRING_ATOMS:
            self.atoms[atom] = values[0]
        else:  # what xprop stores and gamescope reads back: cardinals, floats bit-cast
            raw = [g._f2u(v) if atom in g.FLOAT_ATOMS else int(v) for v in values]
            decoded = [g._u2f(r) if atom in g.FLOAT_ATOMS else r for r in raw]
            self.atoms[atom] = decoded[0] if len(decoded) == 1 else decoded
        return ""


class GamescopeTools(unittest.TestCase):
    def setUp(self):
        from voicepilot.integrations.gamescope_mcp import server as g

        self.g = g
        self.fake = FakeDisplay()
        patches = [mock.patch.object(g, "_active", return_value=True),
                   mock.patch.object(g, "_atoms", side_effect=lambda names=g.WATCH: self.fake.read(names)),
                   mock.patch.object(g, "_set_atom", side_effect=self.fake.write),
                   mock.patch.object(g.time, "sleep")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_fps_limit_verifies(self):
        result = self.g.set_fps_limit(40)
        self.assertTrue(result["ok"])
        self.assertIsNone(result["verified"])  # accepted; gamescope has no feedback for it
        self.assertEqual(result["after"], 40)

    def test_value_that_does_not_stick_is_a_failure(self):
        with mock.patch.object(self.g, "_set_atom", side_effect=lambda a, v: self.fake.atoms.update({a: 60}) or ""):
            result = self.g.set_fps_limit(40)
        self.assertFalse(result["ok"])
        self.assertIs(result["verified"], False)

    def test_vrr_uses_gamescopes_feedback(self):
        self.fake.atoms.update(GAMESCOPE_VRR_CAPABLE=1, GAMESCOPE_VRR_FEEDBACK=1)
        self.assertIs(self.g.set_vrr(True)["verified"], True)
        self.assertEqual(self.g.get_display_state()["vrr_in_use"], 1)
        self.fake.atoms["GAMESCOPE_VRR_CAPABLE"] = 0
        self.assertEqual(self.g.set_vrr(True)["outcome"], "unavailable")

    def test_tv_refresh_rate_allows_mode_switching_once(self):
        self.fake.atoms.update(GAMESCOPE_DISPLAY_IS_EXTERNAL=1, GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK=60)
        ran = []

        def ctl(*args):
            ran.append(args)
            if len(args) == 2:
                self.fake.atoms["GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"] = 120
            return 0, f"[gamescope] Info console: {args[0]}: false\nAllow dynamic mode switching"
        clock = iter(range(0, 1000, 2))
        with mock.patch.object(self.g, "_gamescopectl", ctl), \
                mock.patch.object(self.g.time, "monotonic", lambda: next(clock)):
            result = self.g.set_refresh_rate(120)
        self.assertEqual(ran, [(self.g.EXTERNAL_MODES,), (self.g.EXTERNAL_MODES, "true")])
        self.assertIs(result["verified"], True)

    def test_night_mode_floats_round_trip(self):
        result = self.g.set_night_mode(35)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["after"][0], 0.35, places=3)

    def test_float_packing(self):
        self.assertAlmostEqual(self.g._u2f(self.g._f2u(0.42)), 0.42, places=4)

    def test_refresh_rate_uses_external_atom_on_a_tv(self):
        self.fake.atoms["GAMESCOPE_DISPLAY_IS_EXTERNAL"] = 1
        self.fake.atoms["GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"] = 120
        result = self.g.set_refresh_rate(120)
        self.assertIn("GAMESCOPE_DYNAMIC_REFRESH_EXTERNAL", self.fake.atoms)
        self.assertTrue(result["verified"])

    def test_blocked_convars_are_refused(self):
        with mock.patch.object(self.g, "_gamescopectl",
                               return_value=(0, "shutdown: Shut down\ncomposite_force: Force composition\n"
                                                "drm_debug_disable_ctm: chicken bit")):
            known = self.g.list_convars()["convars"]
            self.assertEqual(list(known), ["composite_force"])
            self.assertFalse(self.g.set_convar("shutdown", "1")["ok"])

    def test_unsupported_outside_game_mode(self):
        with mock.patch.object(self.g, "_active", return_value=False):
            self.assertEqual(self.g.set_night_mode(10)["outcome"], "unavailable")
            self.assertEqual(self.g.click(500, 500)["outcome"], "unavailable")


if __name__ == "__main__":
    unittest.main()
