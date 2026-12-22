"""Everything Game Mode offers has a tool and a simulated request."""
import os
import unittest

from voicepilot.bench import coverage


class CoverageTest(unittest.TestCase):
    def test_every_row_has_a_simulated_request(self):
        tested = coverage.requests()
        self.assertEqual([tag for tag, *_ in coverage.rows() if not tested.get(tag)], [])

    def test_every_steam_and_gamescope_tool_can_be_reached(self):
        missing = [name for name, used in coverage.tools().items() if not used and name not in coverage.INDIRECT]
        self.assertEqual(missing, [])

    def test_the_document_is_up_to_date(self):
        path = os.path.join(os.path.dirname(__file__), "..", "docs", "game-mode-coverage.md")
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read().strip(), coverage.markdown().strip())


if __name__ == "__main__":
    unittest.main()
