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
from voicepilot.agent import say, schemas, steps
from voicepilot.core import llm as model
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
        gone = {"ok": False, "outcome": "unavailable", "reason": "app_open is not available on this PC"}
        with mock.patch.object(capabilities.CAPS["app_open"], "run", lambda **_a: gone):
            w, ok, _ = self.go("open the calculator", [test_v7_steps.step("app_open", name="calculator")], [])
        self.assertIn("screen_tasks", w.changed())

    def test_a_failed_look_does_not_send_finished_work_to_the_screen(self):
        broken = {"ok": False, "outcome": "failed", "reason": "no answer"}
        with mock.patch.object(capabilities.CAPS["steam_state"], "run", lambda **_a: broken):
            w, _, reply = self.go("mute the pc", [test_v7_steps.step("audio_mute", mute=True), test_v7_steps.step("steam_state")], [])
        self.assertTrue(w.muted)
        self.assertNotIn("screen_tasks", w.changed())
        self.assertIn("no answer", reply)
        self.assertEqual(say.failed("ui_look", {}, broken), "I couldn't look at the screen: no answer.")

    def test_what_the_screen_agent_was_told_is_not_said(self):
        goal = "mute it and turn on the blue theme" + say.DONE_BEFORE + "Muted.)"
        self.assertEqual(say.failed("screen_task", {"goal": goal}, {"ok": False, "reason": "not found"}),
                         "I couldn't do the rest on the screen: not found.")

    def test_never_while_playing(self):
        w, ok, _ = self.go("turn around and shoot", [], world={"running": "Hades"}, risky=True)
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

    def test_steams_controls_are_only_offered_when_steam_is_in_front(self):
        from voicepilot.skills import agent, steamdom

        page = {"items": [{"id": "c1", "role": "checkbox", "label": "Reduce Motion", "on": False}]}
        with mock.patch.object(steamdom, "available", lambda: True), mock.patch.object(steamdom, "snapshot", lambda: page):
            for session, window, game, offered in (("desktop", "systemsettings", [], False), ("desktop", "steam", [], True),
                                                   ("gamescope", "", [], True), ("gamescope", "", [{"name": "Hades"}], False)):
                with mock.patch.object(agent.screen, "session", lambda s=session: s), \
                        mock.patch.object(steamdom, "in_front", lambda g=game: not g), \
                        mock.patch.object(steamdom, "side_menu", lambda: ("", -1)), \
                        mock.patch("voicepilot.integrations.input_tools.focused_window", lambda w=window: {"cls": w}), \
                        mock.patch.object(agent.games, "running", lambda g=game: g):
                    self.assertEqual(bool(agent._steam_controls()), offered, (session, window, game))

    def test_a_steam_control_is_pressed_by_its_id(self):
        from types import SimpleNamespace

        from voicepilot.skills import agent, steamdom

        control = {"id": "c1", "role": "checkbox", "label": "Reduce Motion", "on": False}
        danger = {"id": "c2", "role": "button", "label": "Factory Reset"}
        obs = SimpleNamespace(digest="a", words=[], windows="", steam_page="/settings/accessibility",
                              steam={"items": [control, danger]}, controls={"c1": control, "c2": danger}, usable=[], differs=lambda *_a: False)
        reply = {"note": "", "id": -1, "x": 500, "y": 500, "key": "", "text": ""}
        replies = [{**reply, "action": "click", "control": "c2"}, {**reply, "action": "click", "control": "c1"},
                   {**reply, "action": "done", "note": "Reduce Motion is on"}]
        with mock.patch.object(agent, "Observation", lambda: obs), mock.patch.object(agent, "_decide", side_effect=replies), \
                mock.patch.object(agent, "devices") as devices, mock.patch.object(agent, "_hint_text", lambda a: ""), \
                mock.patch.object(agent, "_save_hint"), mock.patch.object(agent, "_vision_ok", lambda: True), \
                mock.patch.object(agent, "SETTLE_S", 0), mock.patch.object(agent.games, "game_running", lambda: False), \
                mock.patch.object(steamdom, "load_catalog", lambda: {}), \
                mock.patch.object(steamdom, "act", return_value="ok") as act:
            self.assertEqual(agent.run("turn on reduce motion", researched=True), (True, "Reduce Motion is on"))
        act.assert_called_once_with("c1", "click", "")  # the reset button was refused
        devices.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
