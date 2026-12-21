"""A small copy of Steam's settings list. The real one is read from the user's own Steam and never shipped."""
import json
import os
from unittest import mock

from voicepilot.skills import steamdom


def use(case) -> None:
    """Call from setUp: this test sees the small list, on every PC."""
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "steam_settings.json"), encoding="utf-8") as handle:
        data = json.load(handle)
    patch = mock.patch.object(steamdom, "load_catalog", lambda: data)
    patch.start()
    case.addCleanup(patch.stop)
