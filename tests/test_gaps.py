"""What the user left open is asked, from this PC's real lists; what they said is not."""

import isolate  # noqa: F401
import unittest
from unittest import mock

from voicepilot.agent import engine as E
from voicepilot.agent import gaps, steps
from voicepilot.agent import tools as registry
from voicepilot.bench.simworld import SimWorld
from voicepilot.core import llm
from voicepilot.core.tasks import CancelToken

GAMES = [{"appid": 1, "name": "The Witcher 2"}, {"appid": 2, "name": "The Witcher 3"}, {"appid": 3, "name": "Gris"}]


def find(name, args, words, said=False, **lists):
    """One step's check, with the PC's lists and the model's yes/no given."""
    registry.load()
    with mock.patch("voicepilot.capabilities.needs._call", lambda n, **k: lists.get(n, {})), \
            mock.patch("voicepilot.skills.games.installed", lambda: GAMES), mock.patch("voicepilot.skills.games.running", lambda: []), \
            mock.patch.object(gaps, "_said", lambda pairs: [said for _ in pairs]):
        return gaps.find([(name, args)], [words])[0]


class Names(unittest.TestCase):
    def test_one_fits_several_or_none(self):
        names = ["Alex K", "Alex M", "Kim", "Kimberly"]
        self.assertEqual(gaps.named(names, "tell alex I'm late"), ["Alex K", "Alex M"])
        self.assertEqual(gaps.named(names, "write kim"), ["Kim"])
        self.assertEqual(gaps.named(names, "write someone"), [])
        self.assertEqual(gaps.named(["The Witcher 2", "The Witcher 3"], "start witcher three"), ["The Witcher 3"])


class Open(unittest.TestCase):
    def test_two_games_fit(self):
        found = find("game_launch", {"game": "The Witcher 3"}, "start the witcher")
        self.assertEqual(found.question, "Which one: The Witcher 2 or The Witcher 3?")
        for args, words in (({"game": "The Witcher 3"}, "start the witcher 3"), ({"game": "Gris"}, "start gris")):
            self.assertEqual(find("game_launch", args, words), ("game_launch", args))

    def test_a_game_nobody_named_starts_only_when_a_start_was_asked_for(self):
        self.assertEqual(find("game_launch", {"game": "Gris"}, "start it", said=True), ("game_launch", {"game": "Gris"}))
        found = find("game_launch", {"game": "Gris"}, "what should I play", said=False)
        self.assertEqual((found.question, found.choices), ("Start Gris?", {"yes": "Gris"}))

    def test_two_friends_and_a_message_without_words(self):
        friends = {"steam_list_friends": {"friends": [{"name": "Alex K"}, {"name": "Alex M"}, {"name": "Tess"}]}}
        self.assertEqual(find("steam_message", {"friend": "alex", "text": "I'm late"}, "tell alex I'm late", **friends).arg, "friend")
        self.assertEqual(find("steam_message", {"friend": "Tess", "text": ""}, "message Tess", **friends).question, "What should I write to Tess?")
        step = ("steam_message", {"friend": "Tess", "text": "on my way"})
        self.assertEqual(find(*step, "tell Tess I'm on my way", **friends), step)

    def test_the_sound_output(self):
        def sinks(*names):
            return {"audio_get_devices": {"sinks": [{"description": n, "default": i == 0} for i, n in enumerate(names)]}}
        step = ("audio_output", {"device": "Desk Speakers"})
        self.assertIn("Desk Speakers or USB Headset", find(*step, "switch the sound output", **sinks("TV (HDMI)", "Desk Speakers", "USB Headset")).question)
        self.assertEqual(find(*step, "switch the sound output", **sinks("TV (HDMI)", "Desk Speakers")), step)  # only one other
        self.assertEqual(find(*step, "put it on the boxes", said=True, **sinks("TV (HDMI)", "Desk Speakers", "USB Headset")), step)

    def test_pairing_with_one_device_near_needs_no_question(self):
        near = {"bluetooth_scan": {"devices": ["Stadia Controller", "GuliKit King Kong"]}}
        self.assertEqual(find("bluetooth", {"action": "pair"}, "pair my new controller", **near).question, "Which one: Stadia Controller or GuliKit King Kong?")
        near["bluetooth_scan"]["devices"].pop()
        self.assertEqual(find("bluetooth", {"action": "pair"}, "pair my new controller", **near), ("", {"device": "Stadia Controller"}))

    def test_a_reminder_needs_a_time(self):
        self.assertEqual(find("reminder", {"action": "set", "text": "call mum", "when": "in 1 hour"}, "remind me to call mum").arg, "when")
        step = ("reminder", {"action": "set", "text": "call mum", "when": "in 20 minutes"})
        self.assertEqual(find(*step, "remind me to call mum in 20 minutes"), step)

    def test_a_list_that_cannot_be_read_asks_nothing(self):
        step = ("audio_output", {"device": "TV"})
        with mock.patch("voicepilot.capabilities.needs._call", side_effect=RuntimeError("gone")):
            self.assertEqual(gaps.find([step], ["switch the sound"]), [step])


class UnknownApp(unittest.TestCase):
    def test_the_app_in_front_comes_before_the_pc(self):
        registry.load()
        seen, step = {"app": "Shelfie", "elements": ["Theme", "Black"]}, ("display_tune", {"setting": "night_mode", "value": "on"})
        for chances, want in (([0.1, 0.8, 0.1], ("screen_task", {"goal": "make it dark"})), ([0.8, 0.1, 0.1], step), ([0, 0, 0], step)):
            with mock.patch.object(llm, "pick", return_value=chances):
                self.assertEqual(gaps.in_app(step, "make it dark", seen), want)


    def test_a_click_nobody_asked_for_is_left_to_the_screen_agent(self):
        registry.load()
        seen = {"app": "Shelfie", "elements": ["Settings"]}
        click = ("ui_click", {"target": "Settings"})
        self.assertEqual(gaps.in_app(click, "open the settings", seen), click)
        self.assertEqual(gaps.in_app(click, "use the black theme", seen), ("screen_task", {"goal": "use the black theme"}))


class Answers(unittest.TestCase):
    def test_a_no_with_a_new_wish_is_not_only_a_no(self):
        for text, only in (("no", True), ("never mind", True), ("forget it", True), ("no, just hide it", False), ("in 30 minutes", False)):
            self.assertIs(E.is_no(text), only, text)

    def ask(self, planned, request, answer):
        plans = [{"kind": "do", "parts": [request], "steps": [{"part": 1, "tool": n, "args": a} for n, a in planned]}]

        def model(_messages, schema, *_a, **_k):
            props = schema["properties"]
            return plans.pop(0) if "steps" in props and plans else {"asked": [True] * props["asked"]["minItems"]} if "asked" in props else {}
        with SimWorld() as w, mock.patch.object(llm, "json_call", model), \
                mock.patch.object(gaps, "_said", lambda pairs: [False for _ in pairs]):
            E.run(request, "test", CancelToken())
            waiting = E.pending_approval()
            self.assertTrue(waiting)
            E.answer(waiting["task_id"], False, answer)
            ok, reply = E.run(request, "test", CancelToken(), task_id=waiting["task_id"])
        return w, ok, reply

    def test_the_answer_goes_into_the_waiting_step_and_the_rest_follows(self):
        w, ok, _ = self.ask([("reminder", {"action": "set", "text": "call mum"}), ("app_open", {"name": "Dolphin"})], "remind me to call mum and open dolphin", "in 30 minutes")
        self.assertTrue(ok)
        self.assertEqual([c for c in w.calls if c[0] in ("reminder_set", "app_start")],
                         [("reminder_set", {"text": "call mum", "when": "in 30 minutes"}), ("app_start", {"name": "Dolphin"})])

    def test_never_mind_changes_nothing(self):
        w, ok, reply = self.ask([("reminder", {"action": "set", "text": "call mum"})], "remind me to call mum", "never mind")
        self.assertEqual((w.reminders, ok, reply), ([], False, "Okay, I left it."))


if __name__ == "__main__":
    unittest.main()
