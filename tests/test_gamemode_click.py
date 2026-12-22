"""Game Mode: press what was named in Steam's own panels, believe only what can be seen, never press a button blindly."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import asyncio
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from types import SimpleNamespace
from unittest import mock

from voicepilot.agent import conversation
from voicepilot.skills import agent, steamdom, steamui

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pages", "quickaccess.html")
CHROME = next((p for p in map(shutil.which, ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser")) if p), None)
THREAD = "User: Open Friends List and click on Robin. Rory: Clicked Robin. steam friends"


def state(**changes):
    return {"side": "quick", "tab": 3, "route": "/library/home", "mode": "page", "rows": [("button", "Robin", None, None)], "app": 769, **changes}


class Rules(unittest.TestCase):
    def test_a_menu_that_only_closed_is_no_answer(self):
        self.assertFalse(steamdom.answered(state(), state(side="", tab=-1, rows=[("button", "Home", None, None)])))
        self.assertFalse(steamdom.answered(state(), state()))
        self.assertTrue(steamdom.answered(state(), state(side="", route="/downloads")))
        self.assertTrue(steamdom.answered(state(), state(rows=[("textarea", "Message", None, "")])))

    def test_names(self):
        rows = [{"label": n} for n in ("Robin", "Robin Hood", "Quick Settings")] + [{"label": "Robin", "guessed": True}]
        self.assertEqual([i["label"] for i in steamdom.matches("robin", rows)], ["Robin"])
        self.assertEqual([i["label"] for i in steamdom.matches("settings", rows)], ["Quick Settings"])
        self.assertEqual(steamdom.matches("Casey", rows), [])

    def test_a_is_pressed_only_on_what_was_named(self):
        ok = agent.pad_problem
        self.assertEqual(ok("a", "click on Robin", "", "Robin"), "")
        self.assertIn("Some App", ok("a", "click on Robin", "", "Some App"))
        self.assertIn("nothing is highlighted", ok("A button", "click on Robin", "", ""))
        self.assertEqual(ok("dpad down", "click on Robin", "", "Some App"), "")
        for button in ("start", "select", "x", "guide"):
            self.assertTrue(ok(button, "click on Robin", "", "Robin"), button)

    def test_the_agent_never_opens_another_app_with_a(self):
        control = {"id": "c1", "role": "button", "label": "Some App"}
        obs = SimpleNamespace(digest="a", words=[], windows="", steam_page="/library/home", steam={"items": [control]},
                              controls={"c1": control}, usable=[], differs=lambda *_a: False)
        reply = {"note": "", "id": -1, "x": 500, "y": 500, "key": "a", "text": "", "control": "", "action": "pad", "button": "a"}
        pad = mock.Mock()
        with mock.patch.object(agent, "Observation", lambda: obs), mock.patch.object(agent, "_decide", return_value=reply), \
                mock.patch.object(agent, "_steam_controls", lambda: obs.steam), mock.patch.object(steamdom, "highlighted", lambda: "Some App"), \
                mock.patch("voicepilot.control.uinput.devices", pad), mock.patch.object(agent.time, "sleep", lambda _s: None):
            ok, said = agent.run("click on Robin", None)[:2]
        self.assertFalse(ok, said)
        pad.pad_button.assert_not_called()

    def test_a_complaint_repeats_the_task(self):
        for said, meant in (("No, you failed. Open Friends List again and click on Robin.", "Open Friends List again and click on Robin"),
                            ("No, you still didn't click on it. You need to use Gamepad for that.", "Click on Robin in my Steam friends list using the gamepad")):
            self.assertTrue(conversation.is_complaint(said))
            self.assertEqual(conversation.rewrite_problem(said, meant, THREAD), "", said)
        self.assertTrue(conversation.rewrite_problem("No, you didn't open Casey", "Open the friends list", THREAD))
        self.assertTrue(conversation.rewrite_problem("No, not Casey", "Open something", THREAD))

    def test_a_complaint_is_never_searched_on_the_web(self):
        with mock.patch("voicepilot.skills.research.how_to", side_effect=AssertionError("searched")):
            self.assertEqual(agent._lookup_hints("You still didn't do that"), ("", True))

    def test_steams_own_screenshot_in_game_mode_only(self):
        from voicepilot import capabilities
        from voicepilot.integrations.steam_mcp import server

        for session, tool in (("gamescope", "steam_take_screenshot"), ("desktop", "display_screenshot")):
            with mock.patch.object(capabilities, "_session", lambda s=session: s), mock.patch.object(capabilities, "call", side_effect=lambda n, **k: n):
                self.assertEqual(capabilities._screenshot(), tool)
        old, new = {"app": 1, "id": 3, "time": 10, "file": "a"}, {"app": 1, "id": 4, "time": 20, "file": "b"}
        for shots, good in (([old, old, new], True), ([old] * 40, False)):  # a success is a new picture in Steam's list
            pad = mock.Mock(**{"pad_held.return_value": False})
            with mock.patch.object(server, "js", mock.AsyncMock(side_effect=shots)), mock.patch("voicepilot.control.uinput.devices", pad), \
                    mock.patch("voicepilot.control.session.session", lambda: "gamescope"):
                out = asyncio.run(getattr(server.take_screenshot, "fn", server.take_screenshot)())
            self.assertEqual((out["ok"], out["verified"]), (good, good), out)
            pad.steam_screenshot.assert_called_once()
            pad.drop_idle_pad.assert_called_once()
        with mock.patch("voicepilot.control.session.session", lambda: "desktop"):
            self.assertFalse(asyncio.run(server.take_screenshot())["ok"])

    def test_steam_pages_stay_in_steam(self):
        from voicepilot.agent import gaps

        seen = {"app": "Some Editor", "elements": ["File", "Library"]}
        with mock.patch("voicepilot.core.llm.decide", side_effect=AssertionError("asked the model")):
            for step, said in ((("steam_page", {"page": "library"}), "Open my Steam library."), (("steam_friend", {"friend": "Robin"}), "open my friend Robin"),
                               (("window_minimize", {"name": "Some Editor"}), "Minimize some editor"), (("undo", {}), "undo that"),
                               (("screenshot", {}), "take a screenshot")):
                self.assertEqual(gaps.in_app(step, said, seen), step)


@unittest.skipUnless(CHROME, "needs Chrome or Chromium")
class Panel(unittest.TestCase):
    """The real code on a copy of Steam's Quick Access menu, in a headless Chrome."""

    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={cls.port}", f"--user-data-dir={cls.tmp.name}", "--no-first-run",
                                       "--window-size=900,900", *(["--no-sandbox"] if os.environ.get("CI") else []), "file://" + PAGE],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.addClassCleanup(cls.chrome.wait)
        cls.addClassCleanup(cls.chrome.kill)
        for _ in range(80):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/json", timeout=2) as r:
                    cls.tab = next(t for t in json.loads(r.read()) if t["type"] == "page")
                return
            except (OSError, StopIteration):
                time.sleep(0.1)
        raise unittest.SkipTest("Chrome did not start")

    def js(self, code):
        return asyncio.run(steamui._eval(self.tab["webSocketDebuggerUrl"], code))

    def setUp(self):
        self.js("location.reload(); 1")
        for _ in range(50):
            time.sleep(0.05)
            try:
                if self.js("!!(window.presses && !presses.length && document.readyState === 'complete')"):
                    break
            except Exception:  # noqa: BLE001 - still loading
                pass
        pages = [{**self.tab, "title": t} for t in ("SharedJSContext", "QuickAccess_uid2", "Steam Big Picture Mode")]
        self.pad = mock.Mock()
        for target, value in (("voicepilot.skills.steamui._pages", lambda *a, **k: pages), ("voicepilot.skills.steamui.current_route", lambda *a, **k: "/library/home"),
                              ("voicepilot.integrations.gamescope_mcp.server.get_focus", lambda: {"appid": 769}), ("voicepilot.control.uinput.devices", self.pad)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_friend_opens_by_name(self):
        out = steamdom.press("Robin")  # listed twice, still one friend
        self.assertTrue(out["ok"] and out["by"] == "steam", out)
        self.assertEqual(self.js("presses"), ["Robin"])
        self.assertTrue(steamdom.chat_open("Robin"))
        self.assertFalse(steamdom.chat_open("Zoe"))
        self.assertFalse(steamdom.chat_open("Casey"))  # in the list beside it, but not the one that is open

    def test_a_friend_that_is_open_already(self):
        steamdom.press("Robin")
        out = steamdom.press("Robin")
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.js("presses"), ["Robin", "Robin"])  # once each: no mouse and no gamepad on top

    def test_a_row_that_wants_a_real_click(self):
        out = steamdom.press("Casey")
        self.assertTrue(out["ok"] and out["by"] == "mouse", out)
        self.assertEqual(self.js("presses"), ["Casey"])

    def test_nothing_happened_is_said(self):
        out = steamdom.press("Morgan")
        self.assertFalse(out["ok"], out)
        self.assertIn("nothing opened", out["reason"])
        self.pad.pad_button.assert_not_called()  # the highlight never got there

    def test_a_closed_menu_is_no_success_and_ends_it(self):
        out = steamdom.press("Quinn")
        self.assertFalse(out["ok"], out)
        self.assertEqual((self.js("presses"), out["tried"]), (["Quinn"], ["steam"]))

    def test_two_that_fit_are_asked_about(self):
        self.assertEqual(steamdom.press("Jamie")["ambiguous"], ["Jamie North", "Jamie South"])
        self.assertEqual(self.js("presses"), [])

    def test_buying_is_declined_and_unknown_names_are_not_guessed(self):
        self.assertEqual(steamdom.press("Buy now")["outcome"], "declined")
        self.assertTrue(steamdom.press("Zoe")["missing"])
        self.assertEqual(self.js("presses"), [])

    def test_the_icon_tabs_have_names(self):
        self.assertIn("Friends", [i["label"] for i in steamdom.front_snapshot()["items"]])


if __name__ == "__main__":
    unittest.main()
