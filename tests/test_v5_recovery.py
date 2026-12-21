"""v5 mechanisms on synthetic data only: no names from this PC's library, no benchmark wording."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest

from voicepilot.agent import conversation, engine, store
from voicepilot.integrations import controller_layout
from voicepilot.skills import games
from voicepilot.voice import recovery

LIBRARY = [
    {"appid": 9001, "name": "Brimstone Harbor"},
    {"appid": 9002, "name": "Tidecaller"},
    {"appid": 9003, "name": "Starfall Tactics"},
    {"appid": 9004, "name": "Starfall Legends"},
    {"appid": 9005, "name": "Quiet Kettle"},
]

LAYOUT = '''"controller_mappings"
{
    "title"     "Invented layout"
    "actions"
    {
        "Play"
        {
            "title"  "#Set_Play"
            "Button"
            {
                "Leap"   { "title" "#Act_Leap" }
                "Pause"  { "title" "#Act_Pause, key_press ESCAPE" }
            }
        }
    }
    "localization"
    {
        "english"
        {
            "Set_Play"   "Playing"
            "Act_Leap"   "Leap"
            "Act_Pause"  "Pause menu"
        }
    }
    "group"
    {
        "id"    "1"
        "mode"  "four_buttons"
        "inputs"
        {
            "button_a"
            {
                "activators"
                {
                    "Full_Press"
                    {
                        "bindings" { "binding" "game_action Play Leap, , " }
                    }
                }
            }
        }
    }
    "group"
    {
        "id"    "2"
        "mode"  "switches"
        "inputs"
        {
            "button_menu"
            {
                "activators"
                {
                    "Full_Press"
                    {
                        "bindings" { "binding" "game_action Play Pause, , " }
                    }
                }
            }
        }
    }
    "preset"
    {
        "id"    "0"
        "name"  "Play"
        "group_source_bindings"
        {
            "1"  "button_diamond active"
            "2"  "switch active"
        }
    }
}
'''


class Recovery(unittest.TestCase):
    def kind(self, text, wake=True, quality=None):
        return recovery.classify(text, wake, quality or {}).kind

    def test_empty_is_silence(self):
        self.assertEqual(self.kind(""), "silence")
        self.assertEqual(self.kind("   "), "silence")

    def test_wake_only(self):
        self.assertEqual(self.kind("Hey Rory. Hey Rory."), "wake_only")

    def test_loop_is_folded_to_the_command(self):
        v = recovery.classify(" ".join(["paint the fence."] * 12), True, {})
        self.assertEqual(v.kind, "ok")
        self.assertEqual(v.text.lower().count("paint"), 1)

    def test_single_word_loop_is_unclear(self):
        self.assertEqual(self.kind(" ".join(["banana"] * 15)), "unclear")

    def test_low_confidence_is_unclear(self):
        self.assertEqual(self.kind("purple seven over there", quality={"avg_logprob": -2.0}), "unclear")

    def test_no_speech_short_is_silence(self):
        self.assertEqual(self.kind("you", quality={"no_speech_prob": 0.9}), "silence")

    def test_messages_change_on_retry(self):
        self.assertNotEqual(recovery.message("silence", 0), recovery.message("silence", 1))

    def test_stop_words(self):
        for t in ("Stop.", "never mind", "cancel that", "enough, stop"):
            self.assertTrue(recovery.is_stop(t), t)
        for t in ("stop the music", "cancel my alarm for tomorrow", "close the kettle game"):
            self.assertFalse(recovery.is_stop(t), t)


class Resolve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "t.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_exact(self):
        r = games.resolve("tide caller", LIBRARY)
        self.assertEqual(r["status"], "exact")
        self.assertEqual(r["game"]["appid"], 9002)

    def test_sound_alike_is_likely(self):
        r = games.resolve("brim stone harper", LIBRARY)
        self.assertEqual(r["status"], "likely")
        self.assertEqual(r["game"]["appid"], 9001)

    def test_ambiguous(self):
        r = games.resolve("starfall", LIBRARY)
        self.assertEqual(r["status"], "ambiguous")
        self.assertEqual({g["appid"] for g in r["options"]}, {9003, 9004})

    def test_absent(self):
        self.assertEqual(games.resolve("Orbital Lumberjack Simulator", LIBRARY)["status"], "none")

    def test_alias_learned_then_exact(self):
        said = "quite kennel"
        self.assertNotEqual(games.resolve(said, LIBRARY)["status"], "exact")
        games.learn_alias(said, LIBRARY[4])
        r = games.resolve(said, LIBRARY)
        self.assertEqual(r["status"], "exact")
        self.assertEqual(r["game"]["appid"], 9005)


class RewriteGuard(unittest.TestCase):
    def test_new_name_rejected(self):
        self.assertTrue(conversation.rewrite_problem("open quiet kettle", "Open Brimstone Harbor", ""))

    def test_dropped_word_rejected(self):
        self.assertTrue(conversation.rewrite_problem("launch the kettle", "Launch Tidecaller", "user: open Tidecaller"))

    def test_pronoun_from_thread_ok(self):
        self.assertEqual(conversation.rewrite_problem("close it", "Close Tidecaller", "user: open Tidecaller"), "")


class Layout(unittest.TestCase):
    def test_parse_and_summarize(self):
        tree = controller_layout.parse(LAYOUT)
        self.assertTrue(tree)
        with tempfile.NamedTemporaryFile("w", suffix=".vdf", delete=False) as f:
            f.write(LAYOUT)
        try:
            text = "\n".join(line for lines in controller_layout.summarize(f.name).values() for line in lines)
        finally:
            os.unlink(f.name)
        self.assertIn("Leap", text)
        self.assertIn("Pause menu", text)
        self.assertIn("Esc", text)


class Honest(unittest.TestCase):
    def test_claims_removed_when_not_success(self):
        for outcome in ("not finished", "unverified"):
            out = engine._honest("Done, the popup is closed. The page shows a form.", outcome)
            self.assertNotIn("closed", out.lower(), outcome)
            self.assertIn("form", out)

    def test_success_untouched(self):
        text = "Done, the popup is closed."
        self.assertEqual(engine._honest(text, "success"), text)


if __name__ == "__main__":
    unittest.main()
