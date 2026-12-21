"""Rory's own "what can you do?" may only name what the model is really offered."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import re
import unittest

from voicepilot import capabilities
from voicepilot.agent import help as rory_help
from voicepilot.agent import tools as registry


class Help(unittest.TestCase):
    def test_every_feature_leads_to_a_tool(self):
        registry.load()
        with open(capabilities.__file__, encoding="utf-8") as f:
            source = f.read()
        for _title, _words, items in rory_help.FEATURES:
            for what, _say, names in items:
                if names:
                    self.assertTrue([n for n in names if n in capabilities.CAPS or re.search(rf'"{n}"', source)], what)


if __name__ == "__main__":
    unittest.main()
