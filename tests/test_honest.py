import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from unittest import mock

from voicepilot import cloud
from voicepilot.agent import gaps, steps
from voicepilot.core import llm


def job(*outcomes, kind="do", wants=True, **more):
    run = steps.Run("why is there no sound", 1, mock.Mock(), None)
    run.kind = kind
    run._wants_change = lambda _words: wants
    run.outcomes = [{"tool": t, "args": a, "result": r, "ok": r.get("ok", True)} for t, a, r in outcomes]
    for k, v in more.items():
        setattr(run, k, v)
    return run


def sound(muted=False, volume=40):
    return {"ok": True, "devices": {"sinks": [{"name": "TV", "default": True, "muted": muted, "volume": volume}]}, "apps": {}}


PAGE = ("steam_page", {"page": "settings", "tab": "display"}, {"ok": True})


class HonestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        steps.registry.load()

    def test_an_opened_page_is_no_change(self):
        ok, said = steps._finish(job(PAGE))
        self.assertFalse(ok)
        self.assertIn("I haven't changed anything.", said)

    def test_an_opened_page_is_enough_when_that_was_asked(self):
        ok, said = steps._finish(job(PAGE, wants=False))
        self.assertTrue(ok)
        self.assertNotIn("changed", said)

    def test_a_real_change_is_not_doubted(self):
        run = job(PAGE, ("audio_mute", {"mute": False}, {"ok": True, "verified": True}))
        self.assertEqual(run.unproven(), [])
        self.assertTrue(steps._finish(run)[0])

    def test_a_found_fault_is_offered_to_be_fixed(self):
        self.assertEqual(gaps.offer("audio_state", sound(muted=True))[1], ("audio_mute", {"mute": False}))
        self.assertEqual(gaps.offer("audio_state", sound(volume=2))[1], ("audio_volume", {"percent": 30}))
        self.assertIsNone(gaps.offer("audio_state", sound()))
        self.assertIsNone(gaps.offer("network", {"ok": True}))
        run = job(("audio_state", {}, sound(muted=True)), kind="ask", reply="Everything is muted.")
        with mock.patch.object(run, "add") as add:
            self.assertTrue(steps._offer(run))
        name, args = add.call_args[0][0][0]
        self.assertEqual((name, args["then"]["tool"]), ("ask_user", "audio_mute"))

    def test_a_bare_done_is_no_answer(self):
        run = job(("audio_state", {}, sound()), ("steam_library_view", {"tab": "all games"}, {"ok": True}), wants=False)
        with mock.patch.object(steps.say, "done", return_value="Done."), mock.patch.object(steps, "_answer", return_value="Try Hades.") as told:
            self.assertEqual(steps._finish(run)[1], "Try Hades.")
        told.assert_called_once()

    def test_only_a_yes_takes_the_offer(self):
        then = {"tool": "audio_mute", "args": {"mute": False}, "how": "offer"}
        fill = lambda said: steps._fill(job(), then, "Turn it back on?", said, [], "")  # noqa: E731
        self.assertEqual(fill({"yes": True, "text": "yes"}), [("audio_mute", {"mute": False})])
        self.assertEqual(fill({"yes": False, "text": "no"}), [])
        self.assertIsNone(fill({"yes": None, "text": "what time is it"}))

    def test_a_click_that_is_only_the_way_there(self):
        seen = {"app": "Brickfall", "elements": ["Back"]}
        self.assertEqual(gaps.in_app(("ui_click", {"target": "Back"}), "back to the main menu", seen)[0], "screen_task")
        self.assertEqual(gaps.in_app(("ui_click", {"target": "Back"}), "press back", seen)[0], "ui_click")


class CloudSplitTest(unittest.TestCase):
    def ask(self, role, here):
        with mock.patch.object(cloud, "active", return_value="codex"), mock.patch.object(cloud, "takes", return_value=True), \
                mock.patch.object(cloud, "fallback_local", return_value=False), mock.patch.object(llm, "_here", return_value=here), \
                mock.patch.object(cloud, "chat", return_value={"content": "{}", "tool_calls": []}) as chat:
            out = llm.in_cloud([{"role": "user", "content": "x"}], role=role)
        return out is not None and chat.called

    def test_small_choices_stay_here_and_planning_does_not(self):
        self.assertFalse(self.ask("small", here=True))
        self.assertTrue(self.ask("agent", here=True))

    def test_without_a_local_model_the_cloud_chooses_too(self):
        self.assertTrue(self.ask("small", here=False))


if __name__ == "__main__":
    unittest.main()
