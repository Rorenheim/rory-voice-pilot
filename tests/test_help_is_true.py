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
        # names in quotes, and names built like f"steam_{action}_download"
        used = [re.sub(r"\\{[^}]*\\}", r"\\w+", re.escape(n)) for n in re.findall(r'call\(f?"([^"]+)"', source)]
        used += [re.escape(n) for n in re.findall(r'"([a-z]+_[a-z_]+)"', source)]
        reached = re.compile("|".join(used))
        empty = [what for _title, _words, items in rory_help.FEATURES for what, _say, names in items
                 if names and not [n for n in names if n in capabilities.CAPS or reached.fullmatch(n)]]
        self.assertEqual(empty, [])


if __name__ == "__main__":
    unittest.main()
