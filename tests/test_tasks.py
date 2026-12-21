"""Cancellation: a new task replaces the running one quickly, and cleanup runs."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import subprocess
import time
import unittest

from voicepilot.core.tasks import Cancelled, CancelToken, TaskManager, current_token


class CancelTokenTest(unittest.TestCase):
    def test_check_and_sleep_raise_after_cancel(self):
        token = CancelToken()
        token.check()
        token.set("stopped")
        with self.assertRaises(Cancelled):
            token.check()
        with self.assertRaises(Cancelled):
            token.sleep(5)

    def test_callbacks_run_once_and_late_registration_runs_now(self):
        token = CancelToken()
        calls = []
        token.on_cancel(lambda: calls.append("a"))
        remove = token.on_cancel(lambda: calls.append("removed"))
        remove()
        token.set()
        token.set()
        token.on_cancel(lambda: calls.append("late"))
        self.assertEqual(calls, ["a", "late"])

    def test_is_a_threading_event_for_old_code(self):
        token = CancelToken()
        self.assertFalse(token.is_set())
        token.set()
        self.assertTrue(token.wait(0))


class TaskManagerTest(unittest.TestCase):
    def test_new_task_replaces_running_one_within_300ms(self):
        finished = {}

        def on_finish(task, ok, message, error):
            finished[task.id] = (ok, message, time.monotonic())

        manager = TaskManager(on_finish=on_finish)

        def slow(task):
            while True:
                task.token.sleep(0.05)

        first = manager.submit(slow, "slow")
        time.sleep(0.1)
        started = time.monotonic()
        second = manager.submit(lambda task: (True, "second"), "fast")
        second.done.wait(2)
        first.done.wait(2)
        self.assertLess(finished[first.id][2] - started, 0.3)
        self.assertEqual(finished[first.id][:2], (False, "Replaced by a new command."))
        self.assertEqual(finished[second.id][:2], (True, "second"))

    def test_cancel_kills_a_subprocess(self):
        manager = TaskManager()
        procs = []

        def run(task):
            proc = subprocess.Popen(["sleep", "30"])
            procs.append(proc)
            current_token().on_cancel(proc.kill)
            proc.wait()
            task.token.check()
            return True, "not reached"

        task = manager.submit(run, "sleeper")
        time.sleep(0.2)
        self.assertTrue(manager.cancel("stopped"))
        task.done.wait(1)
        self.assertEqual(task.result, (False, "Stopped."))
        self.assertIsNotNone(procs[0].poll())

    def test_failure_is_reported_not_raised(self):
        manager = TaskManager()
        task = manager.submit(lambda task: 1 / 0, "boom")
        task.done.wait(1)
        ok, message = task.result
        self.assertFalse(ok)
        self.assertIn("division", message)


if __name__ == "__main__":
    unittest.main()


class AbandonableTest(unittest.TestCase):
    def test_cancel_returns_while_io_blocks(self):
        import time
        from voicepilot.core.tasks import TaskManager, abandonable
        manager = TaskManager()
        task = manager.submit(lambda t: (True, abandonable(time.sleep, 5)), title="slow io")
        time.sleep(0.1)
        self.assertFalse(task.done.is_set())
        start = time.monotonic()
        manager.cancel("test")
        self.assertTrue(task.done.wait(1.0))
        self.assertLess(time.monotonic() - start, 0.3)
        self.assertEqual(task.result, (False, "Stopped."))

    def test_outside_task_passes_through(self):
        from voicepilot.core.tasks import abandonable
        self.assertEqual(abandonable(lambda x: x + 1, 1), 2)
