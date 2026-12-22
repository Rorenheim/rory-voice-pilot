"""A benchmark never has two big models loaded."""

import isolate  # noqa: F401
import unittest
from unittest import mock

from voicepilot import bench

SIZES = {"huge:27b": 17.7, "nine:9b": 6.6, "eyes:8b": 6.2, "small:4b": 3.3, "tiny:4b": 2.5}


class OneBigModel(unittest.TestCase):
    def test_who_has_to_leave(self):
        for model, loaded, leave in (("nine:9b", ["huge:27b"], ["huge:27b"]), ("nine:9b", ["eyes:8b"], ["eyes:8b"]),
                                     ("huge:27b", ["small:4b"], ["small:4b"]), ("small:4b", ["huge:27b"], ["huge:27b"]),
                                     ("nine:9b", ["small:4b"], []), ("small:4b", ["tiny:4b", "small:4b"], []),
                                     ("nine:9b", ["small:4b", "tiny:4b"], ["small:4b"]), ("nine:9b", ["unknown:1"], ["unknown:1"])):
            self.assertEqual(bench._too_much(model, loaded, SIZES), leave, (model, loaded))

    def test_it_stops_when_a_model_does_not_leave(self):
        def ollama(path, body=None):
            return {"models": [{"name": "huge:27b", "size": 17.7e9}] + ([{"name": "nine:9b", "size": 6.6e9}] if path == "tags" else [])}
        with mock.patch.object(bench, "_ollama", ollama), self.assertRaises(SystemExit):
            bench.make_room("nine:9b", patience_s=0)

    def test_every_model_call_makes_room_first(self):
        with mock.patch.object(bench, "make_room") as room:
            bench.Pace(gap=0, rest=0).wrap(lambda body, timeout: "ok")({"model": "nine:9b"}, 5)
        room.assert_called_once_with("nine:9b")


if __name__ == "__main__":
    unittest.main()
