"""The plan runner on the simulated PC with a scripted planner: no real PC state, no model."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import engine, say, steps
from voicepilot.bench.simworld import SimWorld
from voicepilot.core.tasks import CancelToken


def step(tool, **args):
    return {"tool": tool, "args": args}


class Planner:
    """model.json_call replacement: hands out plans in order; other JSON calls get a fixed answer."""

    def __init__(self, *plans, answer="It is 50%.", achieved=True):
        self.plans, self.prompts, self.schemas = list(plans), [], []
        self.answer, self.achieved = answer, achieved

    def __call__(self, messages, schema, num_predict=500, local=False):
        props = schema["properties"]
        if "steps" in props:
            self.prompts.append(messages[-1]["content"])
            self.schemas.append(schema)
            made = self.plans.pop(0) if self.plans else []
            return {"parts": ["x"], "steps": made}
        if "achieved" in props:
            return {"achieved": self.achieved, "missing": "" if self.achieved else "the banner is still there"}
        return {"reply": self.answer}


class StepsTests(unittest.TestCase):
    def go(self, request, *plans, world=None, answers=(), **kw):
        self.model = Planner(*plans, **kw)
        with SimWorld(**(world or {})) as w, mock.patch("voicepilot.agent.model.json_call", self.model), \
                mock.patch.object(steps, "RETRY_WAIT_S", 0), mock.patch.object(engine.time, "sleep"):
            ok, reply = steps.run(request, "test", CancelToken())
            for said in answers:
                waiting = engine.pending_approval()
                engine.answer(waiting["task_id"], said.startswith("yes"), said)
                ok, reply = steps.run(request, "test", CancelToken(), task_id=waiting["task_id"])
            self.waiting = engine.pending_approval()
        return w, ok, reply

    def ran(self, w, *skip):
        return [c[0] for c in w.calls if c[0] not in skip]

    def test_a_chain_takes_one_planning_call(self):
        w, ok, reply = self.go("set the volume to 20, mute Discord and open Dolphin",
                               [step("audio_volume", percent=20), step("audio_mute", app="Discord", mute=True),
                                step("app_open", name="Dolphin")])
        self.assertTrue(ok)
        self.assertEqual((w.volume, w.app_muted, len(self.model.prompts)), (20, {"Discord": True}, 1))
        self.assertIn("20%", reply)
        self.assertIn("Dolphin", reply)

    def test_a_skipped_part_is_noticed(self):
        w, ok, reply = self.go("mute the pc, open Dolphin and remind me in an hour to eat",
                               [step("audio_mute", mute=True), step("app_open", name="Dolphin")],
                               [step("reminder", action="set", text="eat", when="in an hour")])
        self.assertTrue(ok and w.muted and "Dolphin" in w.windows)
        self.assertEqual(len(w.reminders), 1)
        self.assertIn("eat", reply)

    def test_one_step_for_two_parts_is_not_repeated(self):
        w, ok, _ = self.go("turn hdr off and set it to 60 hertz", [step("display_set", hdr=False, refresh=60)],
                           [step("display_set", refresh=60)], [step("display_set", hdr=False)])
        self.assertTrue(ok)
        self.assertEqual(self.ran(w), ["display_set"])

    def test_a_brief_failure_is_tried_again(self):
        w, ok, _ = self.go("mute the pc", [step("audio_mute", mute=True)],
                           world={"fail_once": {"audio_set_device_mute": "the sound server did not respond"}})
        self.assertTrue(ok and w.muted)
        self.assertEqual(self.ran(w), ["audio_set_device_mute"] * 2)
        self.assertEqual(len(self.model.prompts), 1)  # no model call was needed for the retry

    def test_a_lasting_failure_is_told_and_the_rest_is_done(self):
        w, ok, reply = self.go("turn hdr off and set the volume to 20",
                               [step("display_set", hdr=False), step("audio_volume", percent=20)],
                               world={"fail": {"display_set": "this screen has no HDR switch"}})
        self.assertFalse(ok)
        self.assertEqual(w.volume, 20)
        self.assertIn("this screen has no HDR switch", reply)
        self.assertNotIn("HDR off", reply)

    def test_look_up_then_act(self):
        w, ok, _ = self.go("start the game Alex is playing",
                           [step("steam_friends"), step("decide_next", then="start it")],
                           [step("game_launch", game="Deadlock")])
        self.assertTrue(ok)
        self.assertEqual(w.running, "Deadlock")
        self.assertIn("ok: steam_friends", self.model.prompts[1])

    def test_only_looking_up_is_not_doing(self):
        w, ok, _ = self.go("start the game Alex is playing", [step("steam_friends")],
                           [step("game_launch", game="Deadlock")])
        self.assertTrue(ok)
        self.assertEqual(w.running, "Deadlock")

    def test_repeated_plan_does_not_run_twice(self):
        w, _, _ = self.go("start the game Alex is playing",
                          [step("audio_volume", percent=30), step("steam_friends"), step("decide_next", then="x")],
                          [step("audio_volume", percent=30), step("game_launch", game="Deadlock")])
        self.assertEqual(self.ran(w).count("do_set_volume"), 1)

    def test_absent_game_is_said_and_nothing_replaces_it(self):
        w, ok, reply = self.go("launch Cyberpunk 2077", [step("game_launch", game="Cyberpunk 2077")],
                               [step("game_launch", game="Hades")])
        self.assertFalse(ok)
        self.assertEqual(w.running, "")
        self.assertIn("isn't in your library", reply)

    def test_misheard_game_is_confirmed(self):
        w, ok, reply = self.go("open that lock", [step("game_launch", game="that lock")], answers=("yes",))
        self.assertTrue(ok)
        self.assertEqual(w.running, "Deadlock")
        self.assertIn("Deadlock", reply)

    def test_approval_yes_runs_once_and_the_rest_follows(self):
        w, ok, _ = self.go("tell Sam I'm late and set the volume to 10",
                           [step("steam_message", friend="Sam", text="I'm late"), step("audio_volume", percent=10)],
                           answers=("yes",))
        self.assertTrue(ok)
        self.assertEqual((len(w.sent), w.volume), (1, 10))

    def test_approval_no_sends_nothing(self):
        w, ok, reply = self.go("send Alex a message saying hi", [step("steam_message", friend="Alex", text="hi")],
                               answers=("no",))
        self.assertEqual(w.sent, [])
        self.assertNotIn("Sent", reply)

    def test_a_question_after_an_action_is_answered_too(self):
        w, ok, reply = self.go("set the volume to 40 percent and then tell me which sound output is in use",
                               [step("audio_volume", percent=40), step("audio_state")], answer="The TV is in use.")
        self.assertTrue(ok)
        self.assertIn("40%", reply)
        self.assertIn("The TV is in use.", reply)

    def test_a_remembered_never_rule_removes_the_tool(self):
        rule = {"procedures": [{"name": "quiet", "scope": "steam", "steps": [], "constraints": ["never send a message"]}],
                "preferences": [], "episodes": []}
        with mock.patch("voicepilot.memory.retrieve", lambda *a, **k: rule):
            w, _, _ = self.go("tell Alex hi on Steam", [step("steam_message", friend="Alex", text="hi")])
        self.assertFalse(w.messages if hasattr(w, "messages") else [c for c in w.calls if "message" in c[0]])

    def test_a_stopped_task_is_marked(self):
        from voicepilot.core.tasks import Cancelled

        token = CancelToken()
        token.set("test")
        with SimWorld(), mock.patch("voicepilot.agent.model.json_call", Planner([step("windows")])):
            with self.assertRaises(Cancelled):
                steps.run("which windows are open", "test", token)
            self.assertEqual(engine.recent(1)[0]["status"], "cancelled")

    def test_question_is_answered_from_the_look_up(self):
        w, ok, reply = self.go("how loud is it", [step("audio_state")])
        self.assertTrue(ok)
        self.assertEqual((reply, w.changed()), ("It is 50%.", []))

    def test_screen_work_is_checked_and_continued(self):
        self.model = None
        w, ok, _ = self.go("reject the cookies", [step("ui_click", target="Top stories")],
                           [step("ui_click", target="Reject all")], world={"page": "news site"}, achieved=False)
        self.assertEqual(w.page, "news site rejected")

    def test_a_disallowed_tool_is_not_in_the_schema(self):
        self.go("how loud is it", [step("audio_state")])
        offered = {v["properties"]["tool"]["enum"][0]
                   for v in self.model.schemas[0]["properties"]["steps"]["items"]["anyOf"]}
        self.assertIn("audio_state", offered)
        self.assertFalse(offered & {"audio_volume", "game_launch", "steam_uninstall", "power"})

    def test_planner_garbage_is_an_honest_failure(self):
        w, ok, reply = self.go("mute the pc", [{"tool": "rm_rf", "args": {}}])
        self.assertFalse(ok)
        self.assertEqual(w.changed(), [])
        self.assertIn("couldn't", reply)

    def test_spending_never_reaches_the_planner(self):
        w, ok, _ = self.go("buy Hades II on Steam", [step("steam_page", page="store")])
        self.assertFalse(ok)
        self.assertEqual(self.model.prompts, [])


    def test_pause_without_a_game_pauses_everything(self):
        w, ok, reply = self.go("pause my downloads", [step("steam_download", action="pause")])
        self.assertTrue(ok)
        self.assertEqual(set(w.downloads.values()), {"paused"})

    def test_values_are_never_guessed(self):
        w, ok, _ = self.go("limit the fps", [step("display_tune", setting="fps_limit", value="something")],
                           world={"session": "gamescope", "running": "Hades"})
        self.assertFalse(ok)
        self.assertIsNone(w.tune.get("fps_limit"))

    def test_garbled_value_is_planned_again(self):
        w, ok, _ = self.go("limit the fps to 60",
                           [step("display_tune", setting="fps_limit", value='}}]}**Note**: the user')],
                           [step("display_tune", setting="fps_limit", value="60")],
                           world={"session": "gamescope", "running": "Hades"})
        self.assertTrue(ok)
        self.assertEqual(w.tune["fps_limit"], 60)

    def test_a_value_it_cannot_know_yet_waits_for_the_look_up(self):
        w, _, _ = self.go("read the mail from Alex and save a note with when it starts",
                          [step("mail_open"), step("note", action="create", title="Beta", text="[from the email]")],
                          [step("note", action="create", title="Beta", text="Friday 6 pm")])
        self.assertIn("Friday", str(w.notes))
        self.assertNotIn("[", str(w.notes))

    def test_unusual_words_still_get_the_right_tool(self):
        w, ok, _ = self.go("ditch Cuphead, I'm bored", [step("game_close", game="Cuphead")],
                           world={"running": "Cuphead"})
        self.assertTrue(ok)
        self.assertEqual(w.running, "")

    def test_a_game_nobody_named_is_not_started(self):
        w, _, _ = self.go("I'm bored", [step("game_launch", game="Stardew Valley")])
        self.assertEqual(w.launched, [])

    def test_a_choice_nobody_asked_for_is_planned_again(self):
        w, ok, _ = self.go("mute the sound and open the steam library",
                           [step("audio_mute", mute=True), step("steam_client", action="go_offline")],
                           [step("audio_mute", mute=True), step("steam_page", page="library")])
        self.assertTrue(ok)
        self.assertEqual((w.offline, w.muted), (False, True))
        offered = {v["properties"]["tool"]["enum"][0]
                   for v in self.model.schemas[1]["properties"]["steps"]["items"]["anyOf"]}
        self.assertNotIn("steam_client", offered)

    def test_power_and_installs_must_be_asked_for(self):
        tools = {t.name for t in steps.allowed_tools("open youtube", {}, 0)}
        self.assertIn("web_open", tools)
        self.assertFalse(tools & {"power", "steam_install", "steam_uninstall"})
        self.assertIn("power", {t.name for t in steps.allowed_tools("shut down the pc", {}, 0)})


class SayTests(unittest.TestCase):
    def test_every_change_has_words_for_done_and_failed(self):
        sample = {"string": "thing", "integer": 5, "number": 1.5, "boolean": True}
        for t in capabilities.CAPS.values():
            if t.permission == "read" or t.domain == "services":
                continue
            args = {k: (v.get("enum") or [sample.get(v.get("type"), "thing")])[-1] for k, v in t.params.items()}
            done, failed = say.done(t.name, args, {"ok": True}), say.failed(t.name, args, {"ok": False, "error": "x"})
            for text in (done, failed):
                self.assertNotRegex(text, r"[{}]|None", t.name)
                self.assertTrue(text.endswith((".", "!", "?")), f"{t.name}: {text}")

    def test_signature_is_one_line(self):
        for t in capabilities.CAPS.values():
            self.assertNotIn("\n", steps.signature(t))

    def test_schema_is_plain_json(self):
        json.dumps(steps.schema(list(capabilities.CAPS.values())))


class AfterTheFirstTestRun(unittest.TestCase):
    """General rules added for what the held-back tasks showed."""

    def test_json_cannot_run_into_a_short_value(self):
        import re

        for bad in ("}}]}", "]}", '**x** "tool"', ""):
            self.assertIsNone(re.match(steps.SHORT_TEXT, bad), bad)
        for good in ("off", "60%", "Grüße", "[from the email]", "Hades: Part II"):
            self.assertIsNotNone(re.match(steps.SHORT_TEXT, good), good)

    def test_the_parts_of_a_request_are_counted(self):
        self.assertEqual(len(steps._parts_of("close the game, set the volume to 25 and remind me in an hour")), 3)
        self.assertEqual(len(steps._parts_of("send Mika a message saying hi and open the door")), 1)
        self.assertEqual(len(steps._parts_of("1440p and 120 hertz please")), 1)
        self.assertEqual(steps._parts_of("make a note that says bring potions and put it on the screen"),
                         ["make a note", "put it on the screen"])

    def test_nothing_is_added_to_a_note_without_text(self):
        with mock.patch.object(capabilities, "call") as call:
            self.assertFalse(capabilities._note("append", title="milk to my shopping note")["ok"])
            call.assert_not_called()

    def test_adding_to_a_note_is_not_a_new_note(self):
        create = {"action": "create"}
        for said in ("add milk to my shopping note", "put charge the pad on the chores note"):
            self.assertTrue(steps._unasked_choice("note", create, said), said)
        for said in ("take a note to add milk", "add a note saying call home", "write this in a new note", "note that I park on level 2"):
            self.assertFalse(steps._unasked_choice("note", create, said), said)

    def test_a_steam_menu_opens_only_when_a_menu_was_asked_for(self):
        for action in ("quick_access_menu", "steam_menu"):
            self.assertTrue(steps._unasked_choice("steam_client", {"action": action}, "mute it and open the Steam library"))
            self.assertFalse(steps._unasked_choice("steam_client", {"action": action}, "open the steam menu"))
        self.assertFalse(steps._unasked_choice("steam_client", {"action": "quick_access_menu"}, "show quick access"))

    def test_steam_client_is_offered_only_for_what_was_asked(self):
        from voicepilot import capabilities
        from voicepilot.agent import tools as registry
        registry.load()
        every = capabilities.for_groups(["steam"])

        def offered(request):
            return {t.name: t for t in steps._only_asked_choices(request, every)}
        self.assertNotIn("steam_client", offered("mute the sound and then open the Steam library"))
        self.assertIn("steam_page", offered("mute the sound and then open the Steam library"))
        for said, action in (("open the quick access menu", "quick_access_menu"), ("go offline", "go_offline"),
                             ("restart steam", "restart_steam"), ("is steam up to date", "check_updates"),
                             ("switch to big picture", "open_big_picture"), ("take steam back online", "go_online")):
            self.assertIn(action, offered(said)["steam_client"].params["action"]["enum"], said)

    def test_the_number_the_user_said_wins(self):
        def value(request, setting, planned):
            return steps._as_said("display_tune", {"setting": setting, "value": planned}, request)["value"]
        self.assertEqual(value("limit the game to 40 frames per second", "fps_limit", ":-1"), "40")
        self.assertEqual(value("limit it to 40 fps", "fps_limit", "40 fps"), "40 fps")
        self.assertEqual(value("remove the fps limit", "fps_limit", "0"), "0")
        self.assertEqual(value("turn vrr off", "vrr", "off"), "off")
        self.assertEqual(value("40 fps and brightness 70", "brightness", "70"), "70")

    def test_forgetting_a_reminder_is_not_teaching(self):
        from voicepilot.agent import context
        self.assertFalse(context.is_teaching("forget the reminder about the laundry"))
        for said in ("forget that I like jazz", "forget about my volume preference", "remember that I play inverted"):
            self.assertTrue(context.is_teaching(said), said)

    def test_the_browser_is_the_installed_one(self):
        self.assertEqual(steps._as_said("app_open", {"name": "Firefox"}, "start the browser"), {"name": "browser"})
        self.assertEqual(steps._as_said("app_open", {"name": "Firefox"}, "use firefox as the browser"), {"name": "Firefox"})
        self.assertEqual(steps._as_said("app_open", {"name": "Discord"}, "open Discord"), {"name": "Discord"})

    def test_look_alike_tools_are_turned_down(self):
        odd = steps._unasked_choice
        self.assertTrue(odd("steam_setting", {"change": "x"}, "open steam settings"))
        self.assertFalse(odd("steam_setting", {"change": "x"}, "turn off the overlay in the steam settings"))
        self.assertTrue(odd("steam_store", {"game": "Hades"}, "look up good Hades builds online"))
        self.assertFalse(odd("steam_store", {"game": "Hades"}, "how much is Hades on steam"))
        self.assertTrue(odd("note", {"action": "create"}, "write good game where my cursor is"))
        self.assertFalse(odd("note", {"action": "create"}, "write down that I parked on level 2"))

    def test_moving_an_apps_sound_does_not_open_the_app(self):
        plan = [("app_open", {"name": "Discord"}), ("audio_output", {"device": "headset", "app": "discord"})]
        self.assertEqual(steps._opened_for_sound(plan, "play Discord on my headset"), plan[:1])
        self.assertEqual(steps._opened_for_sound(plan, "open Discord and play it on my headset"), [])
        self.assertEqual(steps._opened_for_sound([plan[0], ("audio_output", {"device": "tv"})], "discord, sound on tv"), [])

    def test_writing_a_mail_is_not_sending_it(self):
        asked = steps._ONLY_IF_ASKED["mail_send"]
        self.assertFalse(asked.search("write an email to Sam saying hello"))
        self.assertTrue(asked.search("send it"))

    def test_the_rest_after_a_refused_step_is_planned_by_itself(self):
        made = {"parts": ["mute", "open the library", "open Discord"],
                "steps": [("audio_mute", {"mute": True}), ("window_focus", {"name": "Steam"}), ("app_open", {"name": "Discord"})]}
        self.assertEqual(steps._before_and_after(made, made["steps"][1]),
                         ([("audio_mute", {"mute": True})], "open the library and then open Discord"))
        self.assertIsNone(steps._before_and_after(made, made["steps"][0]))
        self.assertIsNone(steps._before_and_after({**made, "parts": ["all of it"]}, made["steps"][1]))

    def test_a_text_about_a_look_up_waits_for_it(self):
        note, look = ("note", {"action": "create", "text": "when it starts"}), [("mail_open", {})]
        self.assertTrue(steps._written_too_early(note, look, "read the mail and note when it starts"))
        self.assertFalse(steps._written_too_early(note, look, "open my mail and take a note saying call home"))
        self.assertFalse(steps._written_too_early(note, [("app_open", {"name": "x"})], "open x and note when it starts"))

    def test_a_level_is_not_a_nudge(self):
        self.assertEqual(steps._LEVEL.search("open Spotify and turn it down to 30").group(1), "30")
        self.assertIsNone(steps._LEVEL.search("turn it down a bit"))
        self.assertIsNone(steps._LEVEL.search("turn the sound down and go to 120 hz"))

    def test_saying_it_cannot_is_not_success(self):
        for text in ("I can't win matches for you.", "Sorry, but I'm not able to do that.", "I couldn't find it."):
            self.assertIsNotNone(steps._CANNOT.match(text), text)
        self.assertIsNone(steps._CANNOT.match("I can open the store for you."))


if __name__ == "__main__":
    unittest.main()
