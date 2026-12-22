"""One broken, missing or refused tool never takes a request, a server or the service down with it."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import io
import json
import types
import unittest
import urllib.error
from unittest import mock

import test_v7_steps
from voicepilot import capabilities
from voicepilot.agent import model, schemas, steps
from voicepilot.agent.tools import Tool

NOTION = {"$defs": {"Block": {"type": "object", "properties": {"text": {"type": "string"}, "kids": {
    "type": "array", "items": {"$ref": "#/$defs/Block"}, "maxItems": 2000}}, "required": ["text"]}},
    "properties": {"pages": {"type": "array", "items": {"$ref": "#/$defs/Block"}}, "kind": {"type": "string", "enum": []}}}


def tool(name, params=None, **more):
    return Tool(name, "services", "Does it.", lambda **a: {"ok": True}, params or {}, **more)


class Schemas(unittest.TestCase):
    def test_references_are_resolved_and_recursion_ends(self):
        props = schemas.inline(NOTION["properties"], NOTION)
        self.assertNotIn("$ref", json.dumps(props))
        self.assertEqual(props["pages"]["items"]["required"], ["text"])

    def test_what_ollama_refuses_is_gone(self):
        text = json.dumps(steps.schema([tool("odd", NOTION["properties"])]))
        self.assertNotIn("$ref", text)
        self.assertNotIn('"enum": []', text)
        self.assertNotIn("2000", text)

    def test_a_malformed_tool_is_left_out(self):
        made = steps.schema([tool("bad", {"x": {"type": "string"}}, required=5), tool("good")], ())
        self.assertEqual([v["properties"]["tool"]["enum"] for v in made["properties"]["steps"]["items"]["anyOf"]], [["good"]])


class Refused(unittest.TestCase):
    def post(self, *errors):
        """model._post against a server that gives these 400s in turn, then an answer. Returns the formats it was sent."""
        sent, left = [], list(errors)

        def urlopen(request, timeout=0):
            sent.append(json.loads(request.data)["format"])
            if left:
                raise urllib.error.HTTPError("u", 400, "Bad Request", {}, io.BytesIO(json.dumps({"error": left.pop(0)}).encode()))
            return io.BytesIO(b'{"message": {"content": "{}"}}')
        with mock.patch("urllib.request.urlopen", urlopen):
            model._post({"model": "m", "format": steps.schema([tool("bad"), tool("good")], ())}, 5)
        return sent

    def test_only_the_refused_tool_goes(self):
        sent = self.post("JSON schema error at #/properties/steps/items/anyOf/0/properties/args: cannot resolve $ref")
        self.assertEqual([v["properties"]["tool"]["enum"] for v in sent[1]["properties"]["steps"]["items"]["anyOf"]], [["good"]])

    def test_an_unnamed_reason_still_gets_an_answer(self):
        self.assertEqual(self.post("failed to parse grammar")[1], "json")


class Offered(unittest.TestCase):
    def test_a_service_that_is_gone_takes_only_its_own_tools(self):
        def broken():
            raise RuntimeError("no connection")
        off, bad = tool("notion_search", available=lambda: False), tool("notion_fetch", available=broken)
        with mock.patch.dict(capabilities.CAPS, {t.name: t for t in (off, bad)}):
            names = {t.name for t in capabilities.for_groups(["services", "audio"])}
        self.assertFalse(names & {"notion_search", "notion_fetch"})
        self.assertIn("audio_volume", names)

    def test_one_odd_tool_does_not_cost_a_server_its_others(self):
        from voicepilot.agent import tools
        from voicepilot.integrations import mcp_bridge

        listed = [types.SimpleNamespace(name="odd", input_schema=5, description=""),
                  types.SimpleNamespace(name="fine", input_schema={}, description="")]
        with mock.patch.dict(tools.TOOLS):
            mcp_bridge._register("srv", "services", listed, lambda t: "read", lambda n, p: None)
            self.assertIn("srv_fine", tools.TOOLS)


class OnScreen(unittest.TestCase):
    """What no tool can do is worked out on the screen, inside the limits."""
    go = test_v7_steps.StepsTests.go

    def test_no_plan_goes_to_the_screen(self):
        w, ok, _ = self.go("turn on the blue theme in Discord", [])
        self.assertIn("screen_tasks", w.changed())

    def test_a_missing_tool_is_not_the_end(self):
        gone = {"ok": False, "unsupported": True, "reason": "app_open is not available on this PC"}
        with mock.patch.object(capabilities.CAPS["app_open"], "run", lambda **_a: gone):
            w, ok, _ = self.go("open the calculator", [test_v7_steps.step("app_open", name="calculator")], [])
        self.assertIn("screen_tasks", w.changed())

    def test_never_while_playing(self):
        w, ok, _ = self.go("turn around and shoot", [], world={"running": "Hades"})
        self.assertEqual(w.changed(), [])

    def test_never_around_a_no(self):
        w, _, _ = self.go("uninstall Hades", [test_v7_steps.step("steam_uninstall", game="Hades")], answers=["no"])
        self.assertNotIn("screen_tasks", w.changed())


class OwnPill(unittest.TestCase):
    def test_the_pill_is_not_part_of_the_screen(self):
        import os
        import tempfile

        from PIL import Image
        from voicepilot.perceive import screen

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(screen.config, "RUNTIME_DIR", folder):
            shot = lambda: screen.without_pill(Image.new("RGB", (100, 100), "white"))  # noqa: E731
            self.assertEqual(shot().getpixel((50, 5)), (255, 255, 255))
            with open(os.path.join(folder, "rory-hud.sock.rect"), "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "rect": [0.3, 0.0, 0.7, 0.1]}, handle)
            self.assertEqual(shot().getpixel((50, 5)), (0, 0, 0))
            self.assertEqual(shot().getpixel((50, 50)), (255, 255, 255))


class Meant(unittest.TestCase):
    def resolve(self, said, *names):
        from voicepilot.skills import desktop

        apps = [{"name": n, "id": n.lower().replace(" ", ".")} for n in names]
        with mock.patch.object(desktop, "installed_apps", lambda: apps):
            return (desktop.resolve_app(said) or {}).get("name")

    def test_settings_is_the_systems_own(self):
        self.assertEqual(self.resolve("Settings", "KDebugSettings", "Print Settings", "System Settings"), "System Settings")
        self.assertEqual(self.resolve("Settings", "Print Settings", "Settings"), "Settings")

    def test_settings_on_the_desktop_are_not_steams(self):
        from voicepilot.skills import agent

        with mock.patch.object(agent.screen, "session", lambda: "desktop"), \
                mock.patch("voicepilot.integrations.input_tools.focused_window", lambda: {"cls": "systemsettings"}):
            self.assertFalse(agent._about_steam("open display settings"))
            self.assertTrue(agent._about_steam("open Steam's display settings"))


if __name__ == "__main__":
    unittest.main()
