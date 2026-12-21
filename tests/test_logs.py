"""Progress coalesces to one event per task; the request log keeps whole threads."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot.core import events, requests
from voicepilot.core.progress import Progress


class ProgressTest(unittest.TestCase):
    def test_updates_replace_the_tasks_single_event(self):
        before = events.status()["last_id"]
        progress = Progress(9001, "text", "open cuphead")
        progress.stage("thinking")
        progress.stage("acting", "Starting Cuphead")
        progress.finish(True, "Starting Cuphead.")
        mine = [e for e in events.since(before, 0) if e.get("task") == 9001]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["finished"])
        self.assertEqual([h["stage"] for h in progress.history], ["thinking", "acting", "done"])


class RequestLogTest(unittest.TestCase):
    def test_record_list_and_get(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(requests, "DIR", tmp), \
             mock.patch.object(requests, "LOG", os.path.join(tmp, "requests.jsonl")), \
             mock.patch.object(requests, "LEGACY_LOG", os.path.join(tmp, "none.jsonl")):
            trace = requests.new_trace("text")
            trace.update(text="open cuphead", skill="open_game", route="rule", ok=True, result="Starting Cuphead.",
                         thread=[{"t": 0.0, "stage": "thinking"}])
            requests.record(trace)
            listed = requests.recent(10)
            self.assertEqual(listed["total"], 1)
            self.assertEqual(listed["items"][0]["skill"], "open_game")
            full = requests.get(trace["id"])
            self.assertEqual(full["thread"][0]["stage"], "thinking")
            self.assertIn("total_s", full)


if __name__ == "__main__":
    unittest.main()
