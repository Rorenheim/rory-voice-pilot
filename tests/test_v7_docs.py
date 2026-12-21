"""The generated tool list matches the code."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import unittest

from voicepilot import tooldoc
from voicepilot.core import config


class ToolList(unittest.TestCase):
    def test_docs_match_the_registry(self):
        with open(os.path.join(config.ROOT, "docs", "tools.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), tooldoc.page(), "run: python3 -m voicepilot.cli tools > docs/tools.md")


if __name__ == "__main__":
    unittest.main()
