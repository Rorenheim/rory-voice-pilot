"""Finding notes and putting them on the screen, and knowing what time it is."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from datetime import datetime
from unittest import mock

import steam_catalog
from voicepilot import notes
from voicepilot.agent import gaps, state, tools
from voicepilot.capabilities import needs
from voicepilot.notes import tools as note_tools
from voicepilot.notes import voice

tools.load()


class Notes(unittest.TestCase):
    def setUp(self):
        for n in notes.all_notes():
            notes.delete(n["id"])
        self.card = mock.Mock(**{"note_visible.return_value": True})
        patch = mock.patch.multiple("voicepilot.hud.client", show_note=self.card.show, hide_note=self.card.hide, note_visible=self.card.note_visible)
        patch.start()
        self.addCleanup(patch.stop)
        notes.create("Boss order", "first the hydra, then the twins")
        notes.create("", "buy milk, coffee and batteries on Friday")

    def test_found_by_title_by_text_and_the_newest(self):
        self.assertEqual(notes.find("the boss one")["title"], "Boss order")
        self.assertIn("coffee", notes.find("coffee and batteries")["body"])
        self.assertIn("milk", notes.find("the last note")["body"])
        self.assertIsNone(notes.find("dentist"))

    def test_shown_on_the_screen_with_its_text(self):
        out = note_tools.notes_show("hydra")
        self.assertTrue(out["ok"] and "twins" in out["body"], out)
        self.card.show.assert_called_once_with("Boss order", "first the hydra, then the twins")

    def test_all_of_them_as_a_card(self):
        for ask in (lambda: note_tools.notes_show("all"), lambda: voice.handle("show me my notes")):
            self.card.show.reset_mock()
            ask()
            title, body = self.card.show.call_args.args
            self.assertEqual((title, body.count("•"), "Boss order" in body), ("Your notes", 2, True))

    def test_taking_it_off_the_screen(self):
        for said in ("hide the note", "take that note off the screen", "close my note"):
            self.assertTrue(voice._HIDE.search(said), said)
        self.assertFalse(voice._HIDE.search("take a note: call Robin"))

    def test_an_unknown_note_names_the_ones_there_are(self):
        self.assertIn("Boss order", note_tools.notes_show("dentist")["error"])

    def test_ways_to_ask_for_the_list(self):
        for said in ("check my existing notes", "what notes do I have", "show my notes", "do I have any notes", "open my notes on the screen"):
            self.assertTrue(voice._LIST.search(said), said)
        self.assertFalse(voice._LIST.search("show my shopping note"))

    def test_with_an_app_in_front_it_is_still_rorys_note(self):
        with mock.patch("voicepilot.core.llm.pick", side_effect=AssertionError("asked the model")):
            step = ("note", {"action": "show", "title": "Boss order"})
            self.assertEqual(gaps.in_app(step, "show me the boss order", {"app": "Some Editor", "elements": []}), step)


class Clock(unittest.TestCase):
    def test_every_request_knows_the_local_time(self):
        with mock.patch.object(state, "_cached", lambda *_a: None):
            told = state.snapshot()["local_time"]
        self.assertLess(abs((datetime.now() - datetime.strptime(told, "%A, %d %B %Y, %H:%M")).total_seconds()), 120)


class Meant(unittest.TestCase):
    def test_a_friend_is_opened_by_name(self):
        rows = {"friends": [{"name": "Robin"}, {"name": "Casey"}]}
        for session, target, want in (("gamescope", "Robin", ("steam_friend", {"friend": "Robin"})), ("gamescope", "Play", None), ("desktop", "Robin", None)):
            with mock.patch.object(needs, "_call", return_value=rows), mock.patch("voicepilot.capabilities._session", lambda s=session: s):
                self.assertEqual(needs.clicked({"target": target}, "click on it"), want)

    def test_a_settings_page_is_opened_not_clicked_for(self):
        steam_catalog.use(self, full=True)
        with mock.patch("voicepilot.capabilities._session", return_value="gamescope"), \
                mock.patch.object(needs, "_call", return_value={"friends": []}):
            found = needs.clicked({"target": "Show Advanced Settings"}, "show the advanced controller settings")
            self.assertEqual(found, ("steam_page", {"page": "settings", "tab": "controller", "submenu": "Show Advanced Settings"}))
            self.assertIsNone(needs.clicked({"target": "Show Advanced Settings"}, "click on show advanced settings"))

    def test_a_game_is_no_part_of_the_library(self):
        with mock.patch("voicepilot.skills.games.installed", lambda: [{"name": "Hades"}]):
            self.assertEqual(needs.library_part({"show": "Hades"}, "find Hades in my library"), ("steam_page", {"page": "game", "game": "Hades"}))
            self.assertIsNone(needs.library_part({"show": "installed"}, "show my installed games"))
            self.assertEqual(needs.library_part({"show": "screenshots"}, "my screenshots"), ("steam_page", {"page": "media"}))

    def test_downloads_are_shown_or_told(self):
        self.assertEqual(needs.pause({"action": "list"}, "show me my downloads"), ("steam_page", {"page": "downloads"}))
        self.assertIsNone(needs.pause({"action": "list"}, "what is downloading"))

    def test_an_installed_games_page_is_not_the_store(self):
        with mock.patch("voicepilot.skills.games.installed", lambda: [{"name": "Hades"}]):
            self.assertEqual(needs.store({"game": "Hades"}, "open the page of Hades"), ("steam_page", {"page": "game", "game": "Hades"}))
            self.assertIsNone(needs.store({"game": "Hades"}, "how much is Hades"))
            self.assertIsNone(needs.store({"game": "Celeste"}, "open the page of Celeste"))


if __name__ == "__main__":
    unittest.main()
