"""The public tool SDK, and the contract every built-in tool keeps."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import inspect
import os
import re
import tempfile
import unittest
from unittest import mock

from voicepilot import capabilities, sdk
from voicepilot.agent import say, steps
from voicepilot.agent import tools as registry


class SdkTests(unittest.TestCase):
    def setUp(self):
        for d in (registry.TOOLS, capabilities.CAPS, capabilities.GROUPS, say.DONE, say.TRY, sdk.loaded, sdk.owners):
            p = mock.patch.dict(d)
            p.start()
            self.addCleanup(p.stop)

    def test_example_file_is_offered_and_speaks(self):
        example = os.path.join(os.path.dirname(__file__), "..", "examples", "rory-example-plugin")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sdk, "FOLDER", tmp):
            with open(os.path.join(example, "rory_example.py")) as src, open(os.path.join(tmp, "lamp.py"), "w") as dst:
                dst.write(src.read())
            with open(os.path.join(tmp, "broken.py"), "w") as dst:
                dst.write("raise RuntimeError('boom')")
            sdk.load()
        self.assertEqual(sorted("ok" if v == "ok" else "error" for v in sdk.loaded.values()), ["error", "ok"])
        names = {t.name for t in steps.allowed_tools("turn on the desk lamp", {})}
        self.assertIn("desk_lamp", names)
        t = capabilities.CAPS["desk_lamp"]
        self.assertEqual(say.done("desk_lamp", {"state": "on"}, t.run(state="on")), "The lamp is on.")

    def test_a_file_others_can_change_is_not_run(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(sdk, "FOLDER", tmp):
            path = os.path.join(tmp, "x.py")
            open(path, "w").close()
            os.chmod(path, 0o666)
            sdk.load()
        self.assertIn("PermissionError", str(sdk.loaded))

    def test_a_plugin_cannot_replace_a_built_in_tool(self):
        with self.assertRaises(ValueError):
            sdk.tool("power", "Something else.")(lambda: None)


class ContractTests(unittest.TestCase):
    def test_every_tool_a_capability_calls_exists(self):
        registry.load()
        source = inspect.getsource(capabilities)
        names = set(re.findall(r"call\(\s*\"(\w+)\"", source)) | {v[0] for v in capabilities._TUNE.values()} \
            | {v[0] for v in capabilities._CLIENT.values()}
        missing = {n for n in names if n not in registry.TOOLS and n not in registry.SHADOWED}
        self.assertEqual(missing, set())

    def test_every_capability_is_well_formed(self):
        for t in capabilities.CAPS.values():
            self.assertIn(t.permission, ("read", "reversible", "sensitive"), t.name)
            self.assertLessEqual(set(t.required), set(t.params), t.name)
            actions = set((t.params.get("action") or {}).get("enum") or [])
            self.assertLessEqual(set(t.reads) | set(t.asks), actions, t.name)
            self.assertFalse(set(t.reads) & set(t.asks), t.name)

    def test_what_must_always_ask(self):
        asks = [("power", {"action": "restart"}), ("steam_uninstall", {}), ("steam_message", {}), ("mail_send", {}),
                ("session_mode", {}), ("steam_invite", {}), ("network", {"action": "wifi_off"}),
                ("network", {"action": "connect"}), ("note", {"action": "delete"}), ("calendar_create", {})]
        for name, args in asks:
            self.assertTrue(capabilities.CAPS[name].needs_approval(args), name)
        self.assertFalse(capabilities.CAPS["network"].needs_approval({"action": "status"}))

    def test_a_question_may_use_the_reading_half_of_a_tool(self):
        with mock.patch("voicepilot.core.llm.json_call", return_value={"asked": [False]}):
            self.assertEqual(steps._not_asked_for("what reminders do I have", [("reminder", {"action": "list"})], "ask"), [])
            clear = ("reminder", {"action": "cancel"})
            self.assertEqual(steps._not_asked_for("what reminders do I have", [clear], "ask"), [clear])


if __name__ == "__main__":
    unittest.main()
