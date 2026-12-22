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


class Asking(unittest.TestCase):
    def finish(self, waiting, source="wake", result="Which one?", ok=True):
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
            task.progress, task.trace = progress, {"source": source, "task_id": 7, "spoke": True}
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
        pilot, progress = self.finish(None, result="It is 50%.")
        progress.finish.assert_called_once_with(True, "It is 50%.")
        pilot._listen.assert_not_called()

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
