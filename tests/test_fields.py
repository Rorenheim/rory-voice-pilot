"""Finding a text field and typing into it: the rules, and the real tool on test pages in a headless Chrome."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

from voicepilot.integrations import fields
from voicepilot.integrations.fields import Field, choose

PAGES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pages")
CHROME = next((p for p in map(shutil.which, ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser")) if p), None)

BAR = Field(0, "Address and search bar", search=True, page=False, w=0.4)
SEARCH = Field(1, "Search", search=True, w=0.3)
COMMENT = Field(2, "Add a comment...", w=0.6)


class Choose(unittest.TestCase):
    def pick(self, *rows, **how):
        f, question = choose(list(rows), **how)
        return f.name if f else question

    def test_the_search_field_of_the_page_not_the_address_bar(self):
        self.assertEqual(self.pick(BAR, SEARCH, COMMENT, searching=True), "Search")
        self.assertEqual(self.pick(BAR, SEARCH, COMMENT), "Search")
        self.assertEqual(self.pick(BAR), "Address and search bar")
        self.assertEqual(self.pick(BAR, SEARCH, named="address bar"), "Address and search bar")

    def test_the_cursor_decides_unless_it_is_a_search(self):
        here = Field(2, "Add a comment...", focused=True, w=0.6)
        self.assertEqual(self.pick(BAR, SEARCH, here), "Add a comment...")
        self.assertEqual(self.pick(BAR, SEARCH, here, searching=True), "Search")

    def test_a_named_field_wins(self):
        self.assertEqual(self.pick(BAR, SEARCH, COMMENT, named="the comment box"), "Add a comment...")
        # a small model hands over the whole request as the name
        self.assertEqual(self.pick(BAR, SEARCH, COMMENT, named="Search for Legend of Zelda on YouTube"), "Search")

    def test_two_that_fit_are_asked_about(self):
        self.assertEqual(self.pick(Field(0, "First name", w=0.3), Field(1, "Last name", w=0.3)), "Which field: First name or Last name?")

    def test_a_password_field_is_never_chosen_over_another(self):
        secret = Field(0, "Password", password=True, focused=True)
        self.assertEqual(self.pick(secret, COMMENT), "Add a comment...")
        self.assertTrue(choose([secret])[0].password)
        self.assertTrue(choose([BAR, secret])[0].password)  # never into the address bar instead


@unittest.skipUnless(CHROME, "needs Chrome or Chromium")
class RealPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cls.port = s.getsockname()[1]
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.chrome = subprocess.Popen([CHROME, "--headless=new", f"--remote-debugging-port={cls.port}", f"--user-data-dir={cls.tmp.name}", "--no-first-run",
                                       "--remote-allow-origins=http://127.0.0.1", "--window-size=1280,800", *(["--no-sandbox"] if os.environ.get("CI") else []), "about:blank"],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.addClassCleanup(cls.chrome.wait)
        cls.addClassCleanup(cls.chrome.kill)
        for _ in range(80):
            try:
                cls.list()
                return
            except OSError:
                time.sleep(0.1)
        raise unittest.SkipTest("Chrome did not start")

    @classmethod
    def list(cls):
        with urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/json", timeout=2) as r:
            return [t for t in json.loads(r.read()) if t["type"] == "page"]

    def on(self, page, *calls):
        """Open the page and run the tool on it; returns the results and a reader for the page."""
        from voicepilot.integrations.browser_cdp import Page, _wait_loaded

        tab = Page(self.list()[0]["webSocketDebuggerUrl"])
        self.addCleanup(tab.close)
        tab.send("Page.navigate", {"url": "file://" + os.path.join(PAGES, page)})
        time.sleep(0.2)
        _wait_loaded(tab)
        tab.send("Page.bringToFront")
        with mock.patch.object(fields, "_sources", lambda: [lambda: fields.PageFields(self.port)]), \
                mock.patch.object(fields, "_by_picture", lambda *a: None), mock.patch.object(fields, "WAIT_S", 1.0), \
                mock.patch("voicepilot.skills.games.running", lambda: []):
            return [fields.write(**c) for c in calls], tab.eval

    def test_search_on_a_video_site(self):
        (out,), page = self.on("video.html", {"text": "Legend of Zelda", "submit": True})
        self.assertTrue(out["ok"] and out["verified"] and out["submitted"], out)
        self.assertEqual(page("document.getElementById('out').textContent"), "Results for Legend of Zelda")

    def test_only_typing_does_not_press_enter(self):
        (out,), page = self.on("video.html", {"text": "Legend of Zelda"})
        self.assertEqual((out["field"], out["submitted"]), ("Search", False))
        self.assertEqual(page("document.querySelector('input').value + '|' + document.getElementById('out').textContent"), "Legend of Zelda|nothing yet")

    def test_the_comment_box_by_name(self):
        (out,), page = self.on("video.html", {"text": "nice clip, ünïcode too", "field": "comment"})
        self.assertTrue(out["ok"], out)
        self.assertEqual(page("document.querySelector('[contenteditable]').innerText"), "nice clip, ünïcode too")

    def test_a_search_engine_new_words_replace_the_old(self):
        outs, page = self.on("engine.html", {"text": "zelda", "submit": True}, {"text": "isaac", "submit": True}, {"text": " rebirth"}, {"mode": "clear"})
        self.assertTrue(all(o["ok"] for o in outs), outs)
        self.assertEqual(page("document.title"), "Results for isaac")
        self.assertEqual(page("document.querySelector('textarea').value"), "")

    def test_more_words_go_to_the_end(self):
        _outs, page = self.on("engine.html", {"text": "binding of"}, {"text": " isaac"})
        self.assertEqual(page("document.querySelector('textarea').value"), "binding of isaac")

    def test_a_field_behind_a_search_button(self):
        (out,), page = self.on("hidden.html", {"text": "zelda", "submit": True})
        self.assertTrue(out["ok"], out)
        self.assertEqual(page("document.title"), "Results for zelda")

    def test_a_field_inside_a_component(self):
        (out,), page = self.on("shadow.html", {"text": "hades", "submit": True})
        self.assertTrue(out["ok"], out)
        self.assertEqual(page("document.title"), "Results for hades")

    def test_two_names_are_asked_about_and_one_is_found(self):
        outs, page = self.on("form.html", {"text": "Alex"}, {"text": "Alex", "field": "last name"})
        self.assertIn("Which field", outs[0]["reason"])
        self.assertEqual(page("document.querySelector('[name=first]').value + '|' + document.querySelector('[name=last]').value"), "|Alex")

    def test_a_password_field_is_left_alone(self):
        for page_name, how in (("login.html", {}), ("form.html", {"field": "password"})):
            (out,), page = self.on(page_name, {"text": "hunter2", **how})
            self.assertTrue(out["secret"])
            self.assertNotIn("hunter2", json.dumps(out))
            self.assertEqual(page("document.querySelector('[type=password]').value"), "")


class Waiting(unittest.TestCase):
    def test_words_never_go_to_the_page_that_was_open_before(self):
        looks = [{"fields": [Field(0, "Search the old site", search=True)], "url": "https://www.google.com/"},
                 {"fields": [Field(0, "Search", search=True)], "url": "https://www.youtube.com/"}]
        source = mock.Mock(buttons=[], look=lambda: looks.pop(0) if len(looks) > 1 else looks[0])
        fields.expect("https://youtube.com")
        with mock.patch("voicepilot.core.tasks.CancelToken.sleep", lambda *_a: None):
            self.assertEqual(fields._find(source, "", True)[0].name, "Search")
        self.assertFalse(fields._expect)


if __name__ == "__main__":
    unittest.main()
