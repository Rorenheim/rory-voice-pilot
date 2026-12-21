"""The panel outside Decky: one interface, the same calls, and nothing given to a page that isn't Steam's."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import asyncio
import json
import re
import unittest
from unittest import mock

from voicepilot import panel
from voicepilot.panel import app, steam


class Interface(unittest.TestCase):
    def test_bundle_holds_the_decky_interface(self):
        code = panel.bundle()
        self.assertIn("function SettingsPage", code)
        self.assertNotIn("export default", code)
        self.assertNotIn("/*INTERFACE*/", code)

    def test_every_call_of_the_interface_exists_in_the_backend(self):
        with open(f"{panel.PLUGIN}/dist/index.js", encoding="utf-8") as handle:
            names = set(re.findall(r'callable\("(\w+)"\)', handle.read()))
        self.assertGreater(len(names), 30)
        self.assertEqual(names - panel.allowed(), set())

    def test_every_component_it_uses_has_a_stand_in(self):
        with open(f"{panel.PLUGIN}/dist/index.js", encoding="utf-8") as handle:
            used = re.search(r"const \{ (.+?) \} = DFL;", handle.read()).group(1).split(", ")
        with open(f"{panel.STATIC}/host.js", encoding="utf-8") as handle:
            host = handle.read()
        self.assertEqual([c for c in used if f"  {c}:" not in host], [])


class Calls(unittest.TestCase):
    def ask(self, message):
        return asyncio.run(panel.answer(message if isinstance(message, str) else json.dumps(message)))

    def test_a_call_and_its_answer(self):
        async def status():
            return {"ok": True, "data": "</script>"}
        with mock.patch.object(panel.plugin(), "status", status):
            script = self.ask({"id": 7, "name": "status", "args": []})
        self.assertTrue(script.startswith("window.__rory && window.__rory.resolve(7, {"))

    def test_private_and_unknown_names_are_refused(self):
        for name in ("_main", "_uninstall", "__class__", "nope"):
            self.assertIn("Unknown request.", self.ask({"id": 1, "name": name, "args": []}))

    def test_garbage_is_ignored(self):
        for text in ("", "[]", "{}", '{"id": "x", "name": "status"}'):
            self.assertIsNone(self.ask(text))

    def test_wrong_arguments_do_not_raise(self):
        self.assertIn("Bad request.", self.ask({"id": 1, "name": "status", "args": [1, 2, 3]}))


class Page:
    """A debugger connection that answers from a table and keeps what was evaluated."""

    def __init__(self, origin, left_over=False):
        self.origin, self.sent, self.there, self.queue = origin, [], left_over, asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def send(self, raw):
        message = json.loads(raw)
        script = message["params"].get("expression", message["method"])
        self.sent.append(script)
        value = None
        if script == "self.origin":
            value = self.origin
        elif script.startswith("!!document"):
            value = self.there
        elif script == steam.BUTTON:
            self.there = True
        elif script == steam.REMOVE:
            self.there = False
        await self.queue.put(json.dumps({"id": message["id"], "result": {"result": {"value": value}}}))

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()


class InSteam(unittest.TestCase):
    def attach(self, origin, answers, left_over=False):
        async def run():
            page, left = Page(origin, left_over), list(answers)

            async def wanted():
                return left.pop(0)
            with mock.patch("websockets.connect", lambda *a, **k: page), mock.patch.object(steam, "EVERY_S", 0.01):
                try:
                    await steam.attach({"webSocketDebuggerUrl": "ws://x"}, wanted)
                except RuntimeError:
                    pass
            return page
        return asyncio.run(run())

    def test_added_once_and_removed(self):
        page = self.attach(steam.STEAMS_ORIGIN, [True, True, True, False])
        self.assertEqual(page.sent.count(steam.BUTTON), 1)
        self.assertEqual(page.sent[-1], steam.REMOVE)

    def test_a_restart_replaces_the_panel_that_is_still_there(self):
        page = self.attach(steam.STEAMS_ORIGIN, [True, False], left_over=True)
        self.assertLess(page.sent.index(steam.REMOVE), page.sent.index(steam.BUTTON))

    def test_nothing_is_placed_by_the_right_edge(self):
        """Steam's menu page is wider than the screen shows: what sits at its right edge can't be seen."""
        self.assertNotIn("right: \"", steam.BUTTON)
        self.assertNotIn("inset", steam.BUTTON)

    def test_the_tab_goes_above_deckys_and_is_not_taken_for_one_of_steams(self):
        self.assertIn('DECKY = "quickaccess_tab_999"', steam.BUTTON)
        self.assertIn("list.insertBefore(button, document.getElementById(DECKY))", steam.BUTTON)
        self.assertIn('button.setAttribute("role", "tab")', steam.BUTTON)
        self.assertIn('button.id = "rory-panel-button"', steam.BUTTON)

    def test_steams_own_tabs_are_left_alone(self):
        """Changed sizes or classes once broke Steam's menu: only Rory's two elements and `dim` may be touched."""
        changed = re.findall(r"([\w.()]+?)\.(?:style\.\w+ = |classList\.(?:add|remove|toggle)|className = |setAttribute)", steam.BUTTON)
        self.assertEqual(set(changed) - {"button", "box", "el"}, set())
        self.assertNotIn("height:", steam.BUTTON.split("dim.textContent", 1)[1].split("\n", 1)[0])

    def test_a_web_page_with_the_same_title_gets_nothing(self):
        page = self.attach("https://example.com", [True])
        self.assertEqual(page.sent, ["self.origin"])

    def test_auto_leaves_it_to_decky(self):
        async def yes(_pages):
            return True
        with mock.patch.object(steam, "_decky_shows_rory", yes), mock.patch.object(steam, "_pages", lambda: []):
            for mode, want in (("auto", False), ("on", True), ("off", False)):
                with mock.patch.object(steam, "mode", lambda m=mode: m):
                    self.assertEqual(asyncio.run(steam._wanted()), want)


class App(unittest.TestCase):
    def test_app_entry(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(app, "desktop_file", lambda: f"{folder}/a/rory-panel.desktop"):
            with open(app.install(), encoding="utf-8") as handle:
                text = handle.read()
            self.assertIn("-m voicepilot.panel\n", text)
            with mock.patch.object(app.config, "ROOT", '/tmp/a"b'), self.assertRaises(ValueError):
                app.install()


if __name__ == "__main__":
    unittest.main()
