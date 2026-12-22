"""Scenes and "what should I play"."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import time
import unittest
from unittest import mock

from voicepilot.core import llm
from voicepilot.agent import engine, scenes, steps, store
from voicepilot.bench.simworld import SimWorld
from voicepilot.core.tasks import CancelToken
from voicepilot.skills import pick
from test_undo_text_media import run_step


def did(*calls):
    """A finished request that made these calls."""
    task = engine.create("set it up", "test")
    for i, (name, args) in enumerate(calls):
        store.execute("INSERT INTO steps (task_id, idx, goal, status, tool, args) VALUES (?,?,?,?,?,?)", task, i, name, "done",
                      name, store.dumps(args))
    store.execute("UPDATE tasks SET status='done', finished=? WHERE id=?", store.now(), task)


def says(*planned):
    """The model plans these steps, whatever it is asked."""
    return mock.patch.object(llm, "json_call", lambda *a, **k: {
        "parts": ["x"], "steps": [{"tool": n, "args": a} for n, a in planned], "reply": "ok"})


class Scenes(unittest.TestCase):
    def go(self, request):
        return steps.run(request, "test", CancelToken())

    def test_save_the_last_request_and_run_it(self):
        with SimWorld() as w:
            did(("audio_volume", {"percent": 30}), ("audio_state", {}), ("display_set", {"hdr": False}))
            out = run_step(engine.create("save this as movie night", "test"), "scene", action="save", name="Movie night")
            self.assertEqual(len(out["steps"]), 2)  # looking something up is not part of it
            with says(("scene", {"action": "run", "name": "movie night"})):
                ok, reply = self.go("movie night")
            self.assertTrue(ok, reply)
            self.assertEqual((w.volume, w.hdr), (30, False))
            self.assertIn("30", reply)
            run_step(engine.create("undo that", "test"), "undo")
            self.assertEqual((w.volume, w.hdr), (50, True))

    def test_steps_from_words_are_planned_not_run(self):
        with SimWorld() as w, says(("audio_volume", {"percent": 20}), ("display_set", {"hdr": False})):
            out = scenes.save("reading", "volume 20 and HDR off")
            self.assertTrue(out["ok"], out)
            self.assertEqual((w.volume, w.hdr), (50, True))
            self.assertEqual([s[0] for s in scenes.every()[0]["steps"]], ["audio_volume", "display_set"])

    def test_what_asks_still_asks(self):
        with SimWorld() as w:
            did(("audio_mute", {"mute": True}), ("power", {"action": "sleep"}))
            scenes.save("good night")
            for yes in (False, True):
                with says(("scene", {"action": "run", "name": "good night"})), \
                        mock.patch.object(engine, "_wait_for_user", return_value={"yes": yes}) as asked:
                    self.go("run good night")
                    self.assertEqual(asked.call_count, 1)
                    self.assertEqual(w.power, ["sleep"] if yes else [])

    def test_private_things_and_scenes_are_never_stored(self):
        with SimWorld():
            did(("type_text", {"text": "hunter2", "mode": "type"}), ("steam_message", {"friend": "Alex", "text": "hi"}),
                ("scene", {"action": "run", "name": "x"}), ("audio_volume", {"percent": 30}))
            out = scenes.save("mix")
            self.assertIn("left out", out["message"])
            self.assertEqual([s[0] for s in scenes.every()[0]["steps"]], ["audio_volume"])
            did(("type_text", {"text": "hunter2", "mode": "type"}))
            self.assertFalse(scenes.save("secret")["ok"])
            self.assertNotIn("hunter2", store.dumps(store.rows("SELECT * FROM scenes")))
            store.execute("INSERT INTO scenes (name, steps) VALUES ('old', ?)", store.dumps([["type_text", {"text": "a"}]]))
            self.assertEqual(scenes.expand([("scene", {"action": "run", "name": "old"})])[0], [])

    def test_names(self):
        with SimWorld():
            did(("audio_volume", {"percent": 30}))
            scenes.save("Movie night")
            scenes.save("movie night")
            self.assertEqual(len(scenes.every()), 1)
            self.assertEqual(scenes.find("the movie night scene")["name"], "movie night")
            self.assertIn("there is movie night", run_step(engine.create("x", "test"), "scene", action="run", name="party")["error"])
            self.assertFalse(scenes.save("")["ok"])
            self.assertTrue(scenes.delete("movie night")["ok"])


GAMES = [{"name": "New One", "hours": 0, "last": 0}, {"name": "Tried", "hours": 1, "last": 1700000000},
         {"name": "Old Love", "hours": 40, "last": 1600000000}, {"name": "Current", "hours": 90, "last": time.time()}]


class Picker(unittest.TestCase):
    def test_at_most_three_with_reasons(self):
        out = pick.suggest(GAMES, length={"New One": 8}.get)
        self.assertEqual([g["name"] for g in out["games"]], ["New One", "Tried", "Old Love"])
        self.assertIn("haven't played it yet, about 8 hours", out["message"])
        self.assertIn("I don't know how long it takes", out["message"])
        self.assertIn("September 2020", out["message"])

    def test_length(self):
        out = pick.suggest(GAMES, 10, {"New One": 30, "Tried": 6}.get)
        self.assertEqual([g["name"] for g in out["games"]], ["Tried"])
        self.assertIn("all take longer", pick.suggest(GAMES, 2, lambda n: 30)["message"])

    def test_hours_only_for_exactly_this_game(self):
        def hit(title, snippet):
            return [{"title": title, "snippet": snippet, "url": ""}]
        self.assertEqual(pick._from_hits("Hades", hit("How long is Hades? - HowLongToBeat.com", "Main Story. 23½ Hours. Main")), 23.5)
        self.assertEqual(pick._from_hits("Gravity Circuit", hit("How long is Gravity Circuit? - HLTB", "When focusing on the main "
                                         "objectives, Gravity Circuit is about 5 Hours in length.")), 5)
        self.assertIsNone(pick._from_hits("Hades", hit("How long is Hades II?", "Main Story. 32 Hours")))

    def test_looked_up_once(self):
        found = [{"title": "How long is Hades?", "snippet": "Main Story. 23 Hours", "url": ""}]
        with SimWorld(), mock.patch("voicepilot.skills.websearch.search", return_value=found) as search:
            self.assertEqual((pick.hours("Hades"), pick.hours("Hades"), search.call_count), (23, 23, 1))
            search.return_value = []
            pick.hours("Cuphead")
            pick.hours("Cuphead")
            self.assertEqual(search.call_count, 3)  # a failed search is tried again

    def test_through_the_tool(self):
        with SimWorld():
            out = run_step(engine.create("what should I play", "test"), "games_list", which="suggest", max_hours=12)
            self.assertTrue(out["ok"], out)
            self.assertLessEqual(len(out["games"]), 3)


if __name__ == "__main__":
    unittest.main()
