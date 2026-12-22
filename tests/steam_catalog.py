"""A small copy of Steam's settings list. The real one is read from the user's own Steam and never shipped."""
import json
import os
from unittest import mock

from voicepilot.skills import steamdom


def use(case, full: bool = False) -> None:
    """Call from setUp: this test sees the small list (or the whole anonymous one), on every PC."""
    here = os.path.dirname(__file__)
    path = os.path.join(here, "..", "voicepilot", "bench") if full else os.path.join(here, "fixtures")
    with open(os.path.join(path, "steam_settings.json"), encoding="utf-8") as handle:
        data = json.load(handle)
    patch = mock.patch.object(steamdom, "load_catalog", lambda: data)
    patch.start()
    case.addCleanup(patch.stop)
