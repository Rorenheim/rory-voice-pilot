"""Notes store, voice fast paths and the help answer (no HUD, no Steam, temp database)."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import os
import tempfile
import unittest
from unittest import mock

from voicepilot import notes
from voicepilot.agent import help as assistant_help
from voicepilot.agent import store
from voicepilot.agent import tools as registry
from voicepilot.hud import client
from voicepilot.notes import voice


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.use(os.path.join(self.tmp.name, "rory.db"))
        self.hud = []
        self.visible = {"on": False}

        def show(title, body):
            self.visible["on"] = True
            self.hud.append(("show", title, body))

        def hide():
            self.visible["on"] = False
            self.hud.append(("hide",))

        patches = [mock.patch.object(client, "show_note", show), mock.patch.object(client, "hide_note", hide),
                   mock.patch.object(client, "note_page", lambda d: self.hud.append(("page", d))),
                   mock.patch.object(client, "note_visible", lambda: self.visible["on"]),
                   mock.patch.object(voice, "_scope_now", lambda: "global")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        notes._shown["id"] = None

    def tearDown(self):
        self.tmp.cleanup()

    def test_dictation_is_kept_word_for_word(self):
        reply = voice.handle("Take a note: buy Bebop first, then Haze. Don't forget!")
        self.assertTrue(reply.startswith("Saved"))
        self.assertEqual(notes.all_notes()[0]["body"], "buy Bebop first, then Haze. Don't forget!")

    def test_game_note_collects_into_one_note(self):
        with mock.patch("voicepilot.integrations.steam.find_game", lambda name: {"name": "Deadlock"}):
            voice.handle("take a note for deadlock: go mid at 10 minutes")
            voice.handle("take a note for deadlock: buy Bebop")
        found = notes.all_notes()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["title"], "Deadlock note")
        self.assertEqual(found[0]["body"], "go mid at 10 minutes\nbuy Bebop")

    def test_show_finds_by_loose_title_and_hide_clears(self):
        notes.create("Wifi password", "hunter2")
        notes.create("Deadlock note", "go mid", "Deadlock")
        self.assertIn("Deadlock note", voice.handle("show my deadlock note"))
        self.assertEqual(self.hud[-1], ("show", "Deadlock note", "go mid"))
        self.assertEqual(notes.shown(), notes.find("deadlock")["id"])
        self.assertIn("next", voice.handle("next page").lower())
        self.assertEqual(voice.handle("hide note"), "Note hidden.")
        self.assertIsNone(notes.shown())
        self.assertEqual(voice.handle("hide note"), "No note is on screen.")

    def test_append_and_missing_note(self):
        notes.create("Shopping", "milk")
        self.assertEqual(voice.handle("add eggs to my shopping note"), "Added to Shopping.")
        self.assertEqual(notes.find("shopping")["body"], "milk\neggs")
        self.assertIn("couldn't find", voice.handle("show my banana note"))

    def test_edit_of_a_shown_note_updates_the_card(self):
        note = notes.create("Plan", "one")
        notes.show(note["id"])
        notes.update(note["id"], body="one\ntwo")
        self.assertEqual(self.hud[-1], ("show", "Plan", "one\ntwo"))

    def test_delete(self):
        note = notes.create("Old", "x")
        self.assertTrue(notes.delete(note["id"]))
        self.assertFalse(notes.delete(note["id"]))

    def test_routing_leaves_other_requests_alone(self):
        for text in ("remember that I prefer 120 fps", "show my downloads", "open notepad", "open Steam settings",
                     "Deadlock has no sound, fix it", "next page"):
            self.assertFalse(voice.matches(text), text)
        for text in ("take a note: x", "note: call mom", "write down the code is 1234", "show my note",
                     "close the note", "list my notes", "what can you do", "What can you do with Deadlock?"):
            self.assertTrue(voice.matches(text), text)


class HelpTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(registry.TOOLS)
        registry.TOOLS.clear()
        for name, domain, perm in (("steam_open_page", "steam", "read"), ("steam_uninstall", "steam", "blocked"),
                                   ("notes_create", "notes", "reversible"), ("notes_show", "notes", "read")):
            registry.add(registry.Tool(name, domain, name, lambda: {}, permission=perm))
        patches = [mock.patch.object(registry, "load", lambda: None),
                   mock.patch("voicepilot.discovery.scan.unsupported", lambda d, n: n == "notes_show")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        registry.TOOLS.clear()
        registry.TOOLS.update(self.saved)

    def test_lists_only_what_is_available(self):
        sections = {s["title"]: [i["what"] for i in s["items"]] for s in assistant_help.summary()["sections"]}
        self.assertIn("Open any Steam page or settings tab", sections["Steam"])
        self.assertFalse(any("uninstall" in w for w in sections["Steam"]), "blocked tools are not offered")
        self.assertFalse(any("on screen" in w for w in sections["Notes"]), "unsupported tools are not offered")
        self.assertNotIn("Sound", sections, "no sound tools registered")
        self.assertIn("Voice", sections)

    def test_topic_narrows_the_answer(self):
        data = assistant_help.summary("notes")
        self.assertEqual([s["title"] for s in data["sections"]], ["Notes"])
        self.assertTrue(data["spoken"].startswith("Notes:"))


if __name__ == "__main__":
    unittest.main()
