"""Undo, the active text field, and media players."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import engine, store, undo
from voicepilot.bench.simworld import SimWorld
from voicepilot.core.tasks import CancelToken
from voicepilot.integrations import media, text_focus


def run_step(task_id, name, /, **args):
    store.execute("INSERT INTO steps (task_id, idx, goal, status) VALUES (?,?,?,?)", task_id, 0, name, "running")
    step = store.row("SELECT * FROM steps WHERE task_id=? ORDER BY id DESC LIMIT 1", task_id)
    return engine._run_tool(task_id, step, capabilities.CAPS[name], args, CancelToken(), None, {})


class UndoTests(unittest.TestCase):
    def undo(self):
        return run_step(engine.create("undo that", "test"), "undo")

    def test_the_last_request_goes_back_as_a_whole(self):
        with SimWorld() as w:
            run_step(engine.create("a", "test"), "audio_volume", percent=80)
            both = engine.create("b", "test")
            run_step(both, "audio_volume", percent=10)
            run_step(both, "audio_output", device="USB Headset")
            self.assertTrue(self.undo()["ok"])
            self.assertEqual((w.volume, w.sink), (80, "TV (HDMI)"))
            self.assertTrue(self.undo()["ok"])
            self.assertEqual(w.volume, 50)
            self.assertIn("nothing recent", self.undo()["reason"])

    def test_every_covered_setting(self):
        for name, args in (("audio_mute", {"mute": True}), ("display_set", {"hdr": False}),
                           ("display_set", {"resolution": "1080p"}), ("audio_volume", {"app": "Spotify", "percent": 20}),
                           ("type_text", {"mode": "clear"}), ("type_text", {"text": "new", "mode": "replace"})):
            with self.subTest(name + str(args)), SimWorld(field="old words", app_volume={"Spotify": 70}) as w:
                before = w._state()
                self.assertTrue(run_step(engine.create("x", "test"), name, **args)["ok"])
                self.assertNotEqual(w._state(), before)
                self.assertTrue(self.undo()["ok"])
                after = w._state()
                for key in ("muted", "hdr", "resolution", "refresh", "app_volume", "field"):
                    self.assertEqual(after[key], before[key], key)

    def test_what_cannot_be_undone_is_said_and_nothing_older_is_touched(self):
        with SimWorld() as w:
            run_step(engine.create("a", "test"), "audio_volume", percent=80)
            run_step(engine.create("b", "test"), "app_open", name="Discord")
            out = self.undo()
            self.assertFalse(out["ok"])
            self.assertIn("can't undo that", out["reason"])
            self.assertEqual(w.volume, 80)

    def test_a_change_that_failed_is_not_undone(self):
        with SimWorld(fail={"do_set_volume": "no"}):
            run_step(engine.create("a", "test"), "audio_volume", percent=80)
            self.assertIn("nothing recent", self.undo()["reason"])

    def test_typed_text_is_not_written_to_the_undo_log(self):
        with SimWorld(field="my private words"):
            run_step(engine.create("a", "test"), "type_text", text="other", mode="replace")
            self.assertNotIn("private", json.dumps(store.rows("SELECT * FROM undo_log")))


class TextTests(unittest.TestCase):
    def edit(self, field, after=None, **args):
        """text_edit with scripted looks at the field; returns (result, keys and text sent)."""
        sent = []
        looks = [field] + [after or field] * 9
        with mock.patch.object(text_focus, "focused", side_effect=looks), \
                mock.patch.object(text_focus.time, "sleep", lambda s: None), \
                mock.patch("voicepilot.integrations.input_tools.keyboard_press", lambda k: sent.append(k)), \
                mock.patch("voicepilot.integrations.input_tools.keyboard_type", lambda t, submit=False: sent.append("text:" + t)):
            return text_focus.text_edit(**args), sent

    FIELD = {"known": True, "text_field": True, "password": False}

    def test_a_password_field_is_left_alone(self):
        for mode in text_focus.MODES:
            out, sent = self.edit({"known": True, "text_field": True, "password": True}, text="hunter2", mode=mode)
            self.assertFalse(out["ok"])
            self.assertTrue(out["secret"])
            self.assertNotIn("hunter2", json.dumps(out))
            self.assertEqual(sent, [])

    def test_words_for_a_password_field_are_forgotten(self):
        with SimWorld() as w:
            task = engine.create("type hunter2", "test")
            with mock.patch.object(w, "text_edit", lambda **a: {"ok": False, "secret": True, "reason": "password field"}):
                run_step(task, "type_text", text="hunter2", mode="type")
            engine.forget_words(task)
            for table in ("tasks", "steps", "events", "undo_log"):
                self.assertNotIn("hunter2", json.dumps(store.rows(f"SELECT * FROM {table}")), table)

    def test_nothing_is_deleted_when_the_field_is_unknown(self):
        for mode in ("replace", "clear", "delete_word"):
            out, sent = self.edit({"known": False}, text="x", mode=mode)
            self.assertFalse(out["ok"])
            self.assertEqual(sent, [])
        out, sent = self.edit({"known": False}, text="gg", mode="type")
        self.assertTrue(out["ok"])
        self.assertIsNone(out["verified"])
        self.assertIn("couldn't check", out["note"])

    def test_no_text_field_no_typing(self):
        out, sent = self.edit({"known": True, "text_field": False}, text="hello", mode="type")
        self.assertFalse(out["ok"])
        self.assertEqual(sent, [])

    def test_the_result_is_read_back(self):
        old = {**self.FIELD, "text": "one two"}
        out, sent = self.edit(old, {**self.FIELD, "text": "three"}, text="three", mode="replace")
        self.assertTrue(out["verified"])
        self.assertEqual(sent, ["ctrl+a", "backspace", "text:three"])
        self.assertEqual(text_focus.take_before(), "one two")
        out, _sent = self.edit(old, old, text="three", mode="replace")
        self.assertFalse(out["ok"])
        out, _sent = self.edit(old, {**self.FIELD, "text": "one "}, mode="delete_word")
        self.assertTrue(out["ok"])


class MediaTests(unittest.TestCase):
    def test_without_busctl_it_says_no_player(self):
        with mock.patch("subprocess.run", side_effect=OSError):
            self.assertTrue(media.media_control("pause")["no_player"])

    def test_the_playing_player_comes_first_and_a_named_one_wins(self):
        rows = [{"bus": "a", "player": "VLC", "status": "paused", "title": "", "artist": ""},
                {"bus": "b", "player": "Spotify", "status": "playing", "title": "Song", "artist": "Band"}]
        views = {r["bus"]: r for r in rows}
        with mock.patch.object(media, "_bus", lambda *a: [{"name": media.PREFIX + b} for b in ("a", "b")]), \
                mock.patch.object(media, "_view", lambda n: views[n[len(media.PREFIX):]]):
            self.assertEqual(media.players()[0]["player"], "Spotify")
            self.assertIn("Song by Band is playing in Spotify", media.media_control("playing")["message"])
            self.assertIn("paused in VLC", media.media_control("playing", player="vlc")["message"])
            self.assertIn("open: Spotify, VLC", media.media_control("pause", player="mpv")["reason"])

    def test_steam_music_is_the_fallback(self):
        with SimWorld() as w:
            self.assertTrue(capabilities.CAPS["media"].run(action="next")["ok"])
            self.assertEqual([c[0] for c in w.calls], ["media_control", "steam_music_next"])


if __name__ == "__main__":
    unittest.main()
