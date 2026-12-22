import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from test_honest import PAGE, job
from voicepilot.agent import proof, steps
from voicepilot.core import llm

MUTED = ("audio_mute", {"mute": True}, {"ok": True, "before": False, "after": True})


def of(result, ok=True, **how):
    return proof.of({"tool": "x", "args": {}, "result": {"ok": ok, **result}, "ok": ok}, **how)


class ProofTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        steps.registry.load()

    def test_each_kind(self):
        self.assertEqual(of({"before": 1, "after": 2}), "changed")
        self.assertEqual(of({"verified": True}), "changed")
        self.assertEqual(of({"before": 2, "after": 2, "verified": True}), "already")
        self.assertEqual(of({"already": True}), "already")
        self.assertEqual(of({}, opens=True), "shown")
        self.assertEqual(of({"value": 3}, reads=True), "answered")
        self.assertEqual(of({}), "told")
        self.assertEqual(of({"verified": None}), "unseen")
        self.assertEqual(of({"verified": None}, silent=True), "told")
        self.assertEqual(of({"verified": True}, ok=False), "")

    def test_one_part_without_proof_is_named(self):
        run = job(MUTED, PAGE)
        run.parts = ["mute the sound", "make the picture warmer"]
        run.outcomes[0]["part"], run.outcomes[1]["part"] = (1, 1), (1, 2)
        self.assertEqual(run.unproven(), ["make the picture warmer"])
        self.assertIn('for "make the picture warmer"', steps._no_proof(run))
        ok, said = steps._finish(run)
        self.assertFalse(ok)
        self.assertIn("muted", said)
        self.assertIn('I haven\'t changed anything for "make the picture warmer".', said)

    def test_it_was_like_that_already(self):
        same = ("audio_mute", {"mute": True}, {"ok": True, "before": True, "after": True})
        run = job(same)
        self.assertTrue(run.nothing_new())
        self.assertIn("already like that", steps._no_proof(run))
        self.assertEqual(steps._finish(run), (True, "The sound was already muted."))
        run.request = "mute the sound"
        self.assertFalse(run.nothing_new())  # that is exactly what was asked for

    def test_what_could_not_be_checked_is_not_done(self):
        unseen = ("game_setting", {"setting": "shadows", "value": "low"}, {"ok": True, "verified": None})
        ok, said = steps._finish(job(unseen))
        self.assertFalse(ok)
        self.assertIn("couldn't check", said)
        self.assertTrue(steps._finish(job(MUTED, unseen))[0])

    def test_tools_that_nothing_reports_on_keep_their_word(self):
        for name, args in (("media", {"action": "next"}), ("session_mode", {"to": "desktop"}), ("controller", {"action": "identify"})):
            self.assertTrue(steps._finish(job((name, args, {"ok": True, "verified": None})))[0], name)


class CloudPartsTest(unittest.TestCase):
    def plan(self, *calls):
        out = {"content": "", "tool_calls": [{"name": n, "arguments": a} for n, a in calls]}
        with mock.patch.object(llm, "in_cloud", return_value=out) as asked:
            made = steps._plan_in_cloud([steps.registry.get("audio_mute")], (), "x")
        self.specs = asked.call_args[0][1]
        return made

    @classmethod
    def setUpClass(cls):
        steps.registry.load()

    def test_each_call_says_what_it_is_for(self):
        made = self.plan(("audio_mute", {"mute": True, "for_words": "mute it"}), ("app_open", {"name": "Dolphin", "for_words": "open the files"}))
        self.assertEqual(made["parts"], ["mute it", "open the files"])
        self.assertEqual([(s["args"], s["part"]) for s in made["steps"]], [({"mute": True}, 1), ({"name": "Dolphin"}, 2)])
        self.assertIn("for_words", self.specs[0]["parameters"]["required"])
        self.assertNotIn("for_words", steps.registry.get("audio_mute").params)

    def test_one_part_is_the_whole_request(self):
        made = self.plan(("audio_mute", {"mute": True, "for_words": "mute it"}))
        self.assertEqual((made["parts"], made["steps"]), ([], [{"tool": "audio_mute", "args": {"mute": True}}]))
