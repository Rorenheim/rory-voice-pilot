"""A question to the user: it stays open on the pill, opens the microphone, and a new request doesn't count as its answer."""

import isolate  # noqa: F401
import threading
import types
import unittest
from unittest import mock

from voicepilot import daemon
from voicepilot.agent import engine, entry, steps
from voicepilot.core import events, tasks
from voicepilot.skills import desktop


CFG = dict(daemon.config.load())


def setUpModule():
    p = mock.patch.object(daemon.config, "load", lambda: dict(CFG))
    p.start()
    unittest.addModuleCleanup(p.stop)


class Window(unittest.TestCase):
    """What is heard in the seconds after a command."""
    def heard(self, text, meant, left=8.0, active=False, newer=False):
        pilot = object.__new__(daemon.Pilot)
        task = types.SimpleNamespace(trace={})
        pilot._chat_after, pilot._chat_until = task, daemon.time.monotonic() + left
        pilot.capture = types.SimpleNamespace(active=active)
        pilot.tasks = types.SimpleNamespace(current=object() if newer else task, busy=False)
        pilot._listen, pilot.submit = mock.Mock(), mock.Mock()
        early = types.SimpleNamespace(ready=threading.Event(), text=text, quality={})
        early.ready.set()
        with mock.patch("voicepilot.voice.recovery.meant_for_rory", return_value=meant), mock.patch.object(daemon.sounds, "play"), \
                mock.patch.object(events, "set_state"), mock.patch.object(daemon.Pilot, "busy", False):
            pilot._chat_heard("x.wav", early, "silence")
        return pilot

    def test_the_next_command_runs(self):
        pilot = self.heard("a little more", True)
        self.assertEqual(pilot.submit.call_args.args[1], "followup")
        pilot._listen.assert_not_called()

    def test_the_tv_is_ignored_and_the_window_stays_open(self):
        pilot = self.heard("welcome back to the channel", False)
        pilot.submit.assert_not_called()
        self.assertTrue(pilot._listen.call_args.kwargs["chat"])
        self.assertLessEqual(pilot._listen.call_args.kwargs["wait_s"], 8.0)

    def test_the_window_ends(self):
        pilot = self.heard("welcome back to the channel", False, left=0.5)
        pilot.submit.assert_not_called()
        pilot._listen.assert_not_called()

    def test_the_wake_word_or_a_newer_request_was_quicker(self):
        for more in ({"active": True}, {"newer": True}):
            pilot = self.heard("a little more", True, **more)
            pilot.submit.assert_not_called()
            pilot._listen.assert_not_called()

    def test_who_is_meant(self):
        from voicepilot.voice import recovery

        with mock.patch("voicepilot.core.llm.json_call", return_value={"kind": "talk"}) as ask:
            self.assertTrue(recovery.meant_for_rory("Hey Rory, open Steam"))
            self.assertTrue(recovery.meant_for_rory("stop"))
            self.assertFalse(recovery.meant_for_rory("Thank you."))
            self.assertFalse(ask.called)
            self.assertFalse(recovery.meant_for_rory("mom, where are my shoes"))
        with mock.patch("voicepilot.core.llm.json_call", side_effect=OSError("no model")):
            self.assertFalse(recovery.meant_for_rory("open Steam"))


class SpokenYes(unittest.TestCase):
    """From the words the microphone heard to the action that waits for the user's OK."""
    WAITING = {"task_id": 7, "kind": "approval", "request": "message Kim", "question": "Send 'hi' to Kim?"}

    def said(self, words, answers=False, waiting=WAITING):
        pilot = object.__new__(daemon.Pilot)
        pilot._help, pilot._help_listen, pilot._retries = None, False, 0
        trace = {"source": "followup"}
        with mock.patch.object(engine, "pending_approval", lambda: waiting), mock.patch.object(engine, "drop_waiting") as drop, \
                mock.patch.object(engine, "run", return_value=(True, "new request")) as run, mock.patch.object(engine, "recent", return_value=[]), \
                mock.patch.object(entry, "warm"), mock.patch.object(entry, "speak") as speak, \
                mock.patch.object(entry, "resume", return_value=(True, "Sent.")) as resume, \
                mock.patch.object(daemon.stt, "hear", return_value=(words, {})), mock.patch.object(daemon.stt, "second_opinion", return_value=None), \
                mock.patch.object(daemon.request_log, "keep_audio"), mock.patch("voicepilot.notes.voice.handle", lambda t: None), \
                mock.patch("voicepilot.skills.watch.match", lambda t: None), \
                mock.patch("voicepilot.core.llm.json_call", return_value={"answers": answers}):
            pilot._from_audio(types.SimpleNamespace(token=mock.Mock()), trace, mock.Mock(), "/nonexistent.wav", False, False)
        return resume, drop, run, speak, trace

    def test_every_yes_does_it(self):
        for words in ("Yes.", "Yeah.", "Okay.", "Yes, you can do that.", "You can send it.", "Sure, go ahead.", "Yes please.", "That's fine."):
            resume, drop, _run, _speak, _trace = self.said(words)
            self.assertEqual(resume.call_args.args[:2], (7, True), words)
            drop.assert_not_called()

    def test_every_no_leaves_it(self):
        for words in ("No.", "Nope.", "No, don't."):
            resume, *_rest = self.said(words)
            self.assertEqual(resume.call_args.args[:2], (7, False), words)

    def test_a_new_wish_never_approves(self):
        for words in ("Okay, open the browser.", "Right click the icon."):
            resume, drop, run, _speak, _trace = self.said(words)
            resume.assert_not_called()
            drop.assert_called_once_with(7)
            run.assert_called_once()

    def test_what_was_not_understood_is_asked_again(self):
        resume, drop, _run, speak, trace = self.said("Thank you.")
        resume.assert_not_called()
        drop.assert_not_called()
        self.assertEqual(speak.call_args.args[0], "Sorry, was that a yes or a no?")
        self.assertTrue(trace["listen_again"])

    def test_a_yes_to_nothing_is_still_filler(self):
        resume, *_rest, trace = self.said("Yes.", waiting=None)
        resume.assert_not_called()
        self.assertTrue(trace["quiet"])

    def test_words_for_a_friend_are_no_question_to_rory(self):
        from voicepilot.agent import conversation

        self.assertFalse(conversation.about_rory('Send a message to Kim, say "How are you doing?"'))
        self.assertTrue(conversation.about_rory("why did you do that?"))


class Asking(unittest.TestCase):
    def finish(self, waiting, source="wake", result="Which one?", ok=True, text="tell me"):
        """One task that ends like this, run through the real task manager and the daemon's real finish hook."""
        pilot = object.__new__(daemon.Pilot)
        pilot._help, pilot._following, done = None, False, threading.Event()
        pilot.capture = types.SimpleNamespace(active=False)
        pilot.barge = mock.Mock()
        pilot.enabled = lambda: True
        pilot._listen = mock.Mock()
        progress = mock.Mock(history=[])

        def hook(task, *a):
            try:
                pilot._finished(task, *a)
            finally:
                done.set()
        pilot.tasks = tasks.TaskManager(on_finish=hook)

        def body(task):
            task.progress, task.trace = progress, {"source": source, "task_id": 7, "spoke": True, "text": text}
            return ok, result
        with mock.patch.object(engine, "pending_approval", lambda: waiting), mock.patch.object(events, "set_state"), \
                mock.patch.object(daemon.request_log, "record"), mock.patch("voicepilot.agent.conversation.record"), \
                mock.patch.object(daemon, "WAITING_SHOWN_S", 60):
            pilot.tasks.submit(body)
            self.assertTrue(done.wait(5))
        return pilot, progress

    def test_a_question_is_not_done_and_opens_the_microphone(self):
        pilot, progress = self.finish({"task_id": 7})
        progress.wait.assert_called_once_with("Which one?")
        progress.finish.assert_not_called()
        self.assertTrue(pilot._listen.call_args.kwargs["followup"])

    def test_a_plain_reply_is_done_and_leaves_the_microphone_closed(self):
        with mock.patch.dict(CFG, chat_s=0):
            pilot, progress = self.finish(None, result="It is 50%.")
        progress.finish.assert_called_once_with(True, "It is 50%.")
        pilot._listen.assert_not_called()

    def test_after_a_yes_or_no_it_closes(self):
        with mock.patch.dict(CFG, chat_s=10):
            for said in ("Yes.", "Yes, you can do that.", "No, don't."):
                pilot, _progress = self.finish(None, result="Sent.", text=said)
                pilot._listen.assert_not_called()

    def test_after_a_plain_reply_the_next_command_needs_no_wake_word(self):
        with mock.patch.dict(CFG, chat_s=10):
            pilot, progress = self.finish(None, result="It is 50%.")
            typed, _progress = self.finish(None, result="It is 50%.", source="text")
        progress.finish.assert_called_once_with(True, "It is 50%.")
        said = pilot._listen.call_args.kwargs
        self.assertTrue(said["chat"] and said["followup"])
        self.assertEqual(said["wait_s"], 10)
        typed._listen.assert_not_called()

    def test_a_typed_request_waits_without_the_microphone(self):
        pilot, progress = self.finish({"task_id": 7}, source="text")
        progress.wait.assert_called_once()
        pilot._listen.assert_not_called()

    def test_a_new_request_is_no_answer(self):
        waiting = {"task_id": 7, "kind": "question", "request": "open it", "question": "Which app?"}
        for answers, resumed in ((True, 1), (False, 0)):
            with mock.patch.object(engine, "pending_approval", lambda: waiting), mock.patch.object(engine, "drop_waiting") as drop, \
                    mock.patch.object(entry, "resume", return_value=(True, "ok")) as resume, \
                    mock.patch("voicepilot.notes.voice.handle", lambda t: None), mock.patch("voicepilot.skills.watch.match", lambda t: None), \
                    mock.patch("voicepilot.core.llm.json_call", return_value={"answers": answers}):
                entry._answered("show me my friends list", None, None, {})
            self.assertEqual((resume.call_count, drop.call_count), (resumed, 1 - resumed))

    def test_a_question_is_one_whole_sentence(self):
        long = ("You mentioned 'Browser-Browser'. Could you clarify what you would like to do? For example, do you want to open a "
                "specific website, search for something, or is '")
        self.assertEqual(steps._one_question(long), "Could you clarify what you would like to do?")
        self.assertEqual(steps._one_question("Which one?"), "Which one?")
        self.assertTrue(steps._one_question("Tell me more about").endswith("?"))


class DefaultApps(unittest.TestCase):
    APPS = [{"id": "org.kde.kjournaldbrowser", "name": "KJournald Browser", "kinds": ["browser"]},
            {"id": "helium", "name": "Helium", "kinds": ["web", "browser", "webbrowser"]},
            {"id": "google-chrome", "name": "Google Chrome", "kinds": ["web", "browser", "webbrowser"]}]

    def test_the_browser_is_the_one_the_user_chose(self):
        out = types.SimpleNamespace(stdout="helium.desktop\n")
        with mock.patch.object(desktop, "installed_apps", lambda: self.APPS), mock.patch.object(desktop, "_run", return_value=out):
            for said in ("browser", "the browser", "Web Browser", "my browser"):
                self.assertEqual(desktop.resolve_app(said)["id"], "helium", said)
            self.assertEqual(desktop.resolve_app("KJournald Browser")["id"], "org.kde.kjournaldbrowser")
            self.assertEqual(desktop.resolve_app("chrome")["id"], "google-chrome")


if __name__ == "__main__":
    unittest.main()
