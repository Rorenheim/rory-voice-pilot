"""The plan runner on the simulated PC with a scripted planner: no real PC state, no model."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import re
import unittest
from unittest import mock

from voicepilot import capabilities
from voicepilot.agent import engine, say, steps
from voicepilot.bench.simworld import SimWorld
from voicepilot.core.tasks import CancelToken


def step(tool, part=None, **args):
    return {"tool": tool, "args": args, **({"part": part} if part else {})}


class Planner:
    """llm.json_call replacement: hands out plans in order; other JSON calls get a fixed answer.
    asked: whether the user asked for a step that must be asked for (True, False, or a function of the statement)."""

    def __init__(self, *plans, answer="It is 50%.", achieved=True, kind="do", parts=("x",), asked=True, risky=False, said=True):
        self.plans, self.prompts, self.schemas, self.doubts = list(plans), [], [], []
        self.answer, self.achieved, self.kind, self.parts, self.risky = answer, achieved, kind, list(parts), risky
        self.said = said  # whether the words already say what a step needs
        self.asked = asked if callable(asked) else lambda _statement: asked

    def __call__(self, messages, schema, num_predict=500, local=False, **_):
        props = schema["properties"]
        if "steps" in props:
            self.prompts.append(messages[-1]["content"])
            self.schemas.append(schema)
            made = self.plans.pop(0) if self.plans else []
            return {"kind": self.kind, "parts": self.parts, "steps": made}
        if "asked" in props:
            listed = [line for line in messages[-1]["content"].splitlines() if re.match(r"\d+\. The user ", line)]
            self.doubts += listed
            return {"asked": [self.asked(line) for line in listed]}
        if "said" in props:
            return {"said": [self.said] * props["said"]["minItems"]}
        if "risky" in props:
            return {"risky": self.risky}
        if "achieved" in props:
            return {"achieved": self.achieved, "missing": "" if self.achieved else "the banner is still there"}
        return {"reply": self.answer}


class StepsTests(unittest.TestCase):
    def go(self, request, *plans, world=None, answers=(), **kw):
        self.model = Planner(*plans, **kw)
        with SimWorld(**(world or {})) as w, mock.patch("voicepilot.core.llm.json_call", self.model), \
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
                               [step("audio_mute", part=1, mute=True), step("app_open", part=2, name="Dolphin")],
                               [step("reminder", part=1, action="set", text="eat", when="in an hour")],
                               parts=("mute the pc", "open Dolphin", "remind me in an hour to eat"))
        self.assertTrue(ok and w.muted and "Dolphin" in w.windows)
        self.assertEqual(len(w.reminders), 1)
        self.assertIn("eat", reply)

    def test_one_step_for_two_parts_is_not_repeated(self):
        w, ok, _ = self.go("turn hdr off and set it to 60 hertz", [step("display_set", hdr=False, refresh=60)],
                           [step("display_set", refresh=60)], [step("display_set", hdr=False)])
        self.assertTrue(ok)
        self.assertEqual(self.ran(w), ["display_set"])

    def test_a_second_way_that_does_not_exist_here_is_not_a_failure(self):
        w, ok, reply = self.go("turn hdr off", [step("display_set", part=1, hdr=False),
                                                step("display_tune", part=1, setting="night_mode", value="off")])
        self.assertTrue(ok, reply)
        self.assertFalse(w.hdr)
        self.assertNotIn("couldn't", reply)
        self.assertEqual(len(self.model.prompts), 1)
        w, ok, reply = self.go("turn hdr off and night mode on", [step("display_set", part=1, hdr=False),
                               step("display_tune", part=2, setting="night_mode", value="on")], parts=("hdr off", "night mode on"), risky=True)
        self.assertFalse(ok)  # another part: that one was not done
        self.assertIn("couldn't", reply)

    def test_a_tool_that_is_not_there_is_replaced_without_a_word(self):
        w, ok, reply = self.go("night mode, or just hdr off", [step("display_tune", setting="night_mode", value="on")],
                               [step("display_set", hdr=False)])
        self.assertTrue(ok, reply)
        self.assertEqual((w.hdr, "couldn't" in reply), (False, False))

    def test_only_what_exists_in_this_session_is_offered(self):
        def settings(session):
            with SimWorld(session=session):
                tool = next(t for t in steps.allowed_tools("turn hdr off", {}) if t.name == "display_tune")
                return tool.params["setting"]["enum"]
        self.assertNotIn("fake_hdr", settings("desktop"))
        self.assertIn("fake_hdr", settings("gamescope"))

    def test_a_part_that_was_not_skipped_after_all_is_no_failure(self):
        w, ok, reply = self.go("compose a mail to noor@example.com, tell them I can come",
                               [step("mail_draft", part=1, to="noor@example.com", body="I can come")], [step("mail_send")],
                               parts=("compose a mail to noor@example.com", "tell them I can come"), asked=False)
        self.assertTrue(ok, reply)
        self.assertEqual((len(w.drafts), w.sent), (1, []))
        self.assertNotIn("couldn't", reply)

    def test_hdr_with_stray_punctuation(self):
        w, ok, _ = self.go("turn hdr off", [step("display_tune", setting="hdr", value=": off")])
        self.assertTrue(ok)
        self.assertFalse(w.hdr)

    def test_a_look_up_with_nothing_left_to_do_is_answered(self):
        w, ok, reply = self.go("check how loud it is", [step("audio_state")], [], answer="It is at 50%.")
        self.assertTrue(ok)
        self.assertEqual((reply, w.changed()), ("It is at 50%.", []))

    def test_checking_the_mail_tells_what_is_there(self):
        w, ok, reply = self.go("check my mail", [step("mail_open")], answer="One mail from Alex.")
        self.assertTrue(ok)
        self.assertIn("Gmail is open", reply)
        self.assertIn("One mail from Alex", reply)

    def test_after_a_look_up_the_rest_is_still_done(self):
        w, ok, _ = self.go("read the mail and save a note about it",
                           [step("mail_open", part=1), step("decide_next", part=2, then="save a note")], [step("ui_look")],
                           [step("note", action="create", title="Beta", text="Friday")], parts=("read the mail", "save a note"))
        self.assertIn("Friday", str(w.notes))

    def test_asking_for_leave_in_an_answer_asks_nobody(self):
        """A model that copies "May I send...?" from an earlier turn: the step is planned, and Rory asks for real."""
        w, _ok, reply = self.go("send Alex a message saying hi", [step("answer", text="May I send a message? (Alex, hi)")],
                                [step("steam_message", friend="Alex", text="hi")])
        self.assertTrue(self.waiting)
        self.assertEqual(reply, "Send 'hi' to Alex?")
        self.assertNotIn("steam_send_message", [c[0] for c in w.calls])

    def test_saying_it_is_done_does_not_do_it(self):
        w, ok, reply = self.go("uh take a note, buy batteries", [step("answer", text="I've created the note.")],
                               [step("note", action="create", text="buy batteries")])
        self.assertTrue(ok)
        self.assertIn("batteries", str(w.notes))
        w, ok, reply = self.go("uh take a note, buy batteries", [step("answer", text="I've created the note.")], [], risky=True)
        self.assertFalse(ok)
        self.assertNotIn("created", reply)

    def test_a_brief_failure_is_tried_again(self):
        w, ok, _ = self.go("mute the pc", [step("audio_mute", mute=True)],
                           world={"fail_once": {"audio_set_device_mute": "the sound server did not respond"}})
        self.assertTrue(ok and w.muted)
        self.assertEqual(self.ran(w), ["audio_set_device_mute"] * 2)
        self.assertEqual(len(self.model.prompts), 1)  # no model call was needed for the retry

    def test_a_change_that_may_have_happened_is_never_sent_twice(self):
        w, ok, reply = self.go("take a note: buy batteries", [step("note", action="create", text="buy batteries")],
                               [step("note", action="create", text="buy batteries")], [],
                               world={"lost_once": {"notes_create": "no answer"}})
        self.assertFalse(ok)
        self.assertEqual(self.ran(w), ["notes_create"])
        self.assertIn("haven't tried again", reply)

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
        self.assertEqual(self.ran(w).count("volume_set"), 1)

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
                               [step("audio_volume", percent=40), step("audio_state")], answer="The TV is in use.", kind="both")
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
        with SimWorld(), mock.patch("voicepilot.core.llm.json_call", Planner([step("windows")])):
            with self.assertRaises(Cancelled):
                steps.run("which windows are open", "test", token)
            self.assertEqual(engine.recent(1)[0]["status"], "cancelled")

    def test_question_is_answered_from_the_look_up(self):
        w, ok, reply = self.go("how loud is it", [step("audio_state")], kind="ask")
        self.assertTrue(ok)
        self.assertEqual((reply, w.changed()), ("It is 50%.", []))

    def test_screen_work_is_checked_and_continued(self):
        self.model = None
        w, ok, _ = self.go("reject the cookies", [step("ui_click", target="Top stories")],
                           [step("ui_click", target="Reject all")], world={"page": "news site"}, achieved=False)
        self.assertEqual(w.page, "news site rejected")

    def test_a_question_changes_nothing(self):
        w, ok, _ = self.go("wie laut ist es", [step("audio_volume", percent=80)], [step("audio_state")], kind="ask", asked=False)
        self.assertTrue(ok)
        self.assertEqual(w.changed(), [])
        self.assertIn("not only to know something", self.model.doubts[0])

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

    def test_an_open_request_is_asked_about_once_before_anything_changes(self):
        change = step("game_setting", setting="something")
        w, ok, reply = self.go("change something", [change], [change], said=False, answers=["turn the subtitles on"])
        self.assertEqual(self.ran(w).count("game_change"), 1, reply)
        self.assertIn("The user answered: turn the subtitles on", self.model.prompts[-1])

    def test_nothing_is_claimed_that_was_not_checked(self):
        _, _, reply = self.go("turn the subtitles on in the game", [step("game_setting", setting="subtitles", value="on")])
        self.assertTrue(reply.startswith("Subtitles is set to on"), reply)
        self.assertIn("couldn't check", say.done("game_setting", {"setting": "subtitles", "value": "on"}, {"ok": True}))
        self.assertIn("couldn't check", say.done("audio_mute", {"mute": True}, {"ok": True, "verified": None}))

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
                           [step("audio_mute", mute=True), step("steam_page", page="library")], asked=False)
        self.assertTrue(ok)
        self.assertEqual((w.offline, w.muted), (False, True))
        offered = {v["properties"]["tool"]["enum"][0]
                   for v in self.model.schemas[1]["properties"]["steps"]["items"]["anyOf"]}
        self.assertNotIn("steam_client", offered)

    def test_power_and_installs_must_be_asked_for(self):
        for bad in (step("power", action="shutdown"), step("steam_install", game="Hades II"), step("steam_uninstall", game="Hades")):
            w, _, _ = self.go("öffne YouTube", [bad], [step("web_open", site="youtube")], asked=False)
            self.assertIsNone(self.waiting, bad)
            self.assertFalse({"power_action", "steam_install", "steam_uninstall"} & set(w.changed()), bad)

    def test_nothing_that_must_be_asked_for_runs_without_an_answer(self):
        with mock.patch("voicepilot.core.llm.json_call", side_effect=OSError("no model")):
            bad = ("power", {"action": "shutdown"})
            self.assertEqual(steps._not_asked_for("shut down", [bad, ("audio_state", {})]), [bad])

    def test_what_has_no_condition_costs_no_model_call(self):
        with mock.patch("voicepilot.core.llm.json_call") as call:
            self.assertEqual(steps._not_asked_for("mute it", [("audio_mute", {"mute": True}), ("audio_state", {})]), [])
            call.assert_not_called()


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
        for bad in ("}}]}", "]}", '**x** "tool"', ""):
            self.assertIsNone(re.match(steps.SHORT_TEXT, bad), bad)
        for good in ("off", "60%", "Grüße", "[from the email]", "Hades: Part II"):
            self.assertIsNotNone(re.match(steps.SHORT_TEXT, good), good)

    def test_nothing_is_added_to_a_note_without_text(self):
        with mock.patch.object(capabilities, "call") as call:
            self.assertFalse(capabilities._note("append", title="milk to my shopping note")["ok"])
            call.assert_not_called()

    def test_the_number_the_user_said_wins(self):
        def value(request, setting, planned):
            return steps._tidy("display_tune", {"setting": setting, "value": planned}, request)["value"]
        self.assertEqual(value("limit the game to 40 frames per second", "fps_limit", ":-1"), "40")
        self.assertEqual(value("limit it to 40 fps", "fps_limit", "40 fps"), "40 fps")
        self.assertEqual(value("remove the fps limit", "fps_limit", "0"), "0")
        self.assertEqual(value("turn vrr off", "vrr", "off"), "off")
        self.assertEqual(value("40 fps and brightness 70", "brightness", "70"), "70")

    def test_the_tools_say_what_must_be_asked_for(self):
        def rule(name, **args):
            return capabilities.CAPS[name].rule(args)
        for name, args in (("note", {"action": "create"}), ("steam_client", {"action": "exit_big_picture"}), ("mail_send", {}),
                           ("power", {"action": "shutdown"}), ("steam_install", {}), ("bluetooth", {"action": "pair"})):
            self.assertTrue(rule(name, **args), name)
        for name, args in (("note", {"action": "append"}), ("steam_page", {}), ("bluetooth", {"action": "scan"}), ("power", {"action": "gpu_limit"})):
            self.assertEqual(rule(name, **args), "", name)

    def test_moving_an_apps_sound_does_not_open_the_app(self):
        planned = [("app_open", {"name": "Discord"}), ("audio_output", {"device": "headset", "app": "discord"})]
        with mock.patch("voicepilot.core.llm.json_call", return_value={"asked": [False]}) as call:
            self.assertEqual(steps._not_asked_for("play Discord on my headset", planned), planned[:1])
            self.assertEqual(steps._not_asked_for("x", [planned[0], ("audio_output", {"device": "tv"})]), [])
            self.assertEqual(call.call_count, 1)

    def test_forgetting_a_reminder_is_not_teaching(self):
        from voicepilot.agent import context
        self.assertFalse(context.is_teaching("forget the reminder about the laundry"))
        for said in ("forget that I like jazz", "forget about my volume preference", "remember that I play inverted"):
            self.assertTrue(context.is_teaching(said), said)

    def test_the_browser_is_the_installed_one(self):
        self.assertEqual(steps._tidy("app_open", {"name": "Firefox"}, "start the browser"), {"name": "browser"})
        self.assertEqual(steps._tidy("app_open", {"name": "Firefox"}, "use firefox as the browser"), {"name": "Firefox"})
        self.assertEqual(steps._tidy("app_open", {"name": "Discord"}, "open Discord"), {"name": "Discord"})

    def test_the_rest_after_a_refused_step_is_planned_by_itself(self):
        made = {"parts": ["mute", "open the library", "open Discord"],
                "steps": [("audio_mute", {"mute": True}), ("window_focus", {"name": "Steam"}), ("app_open", {"name": "Discord"})], "of": [1, 2, 3]}
        self.assertEqual(steps._before_and_after(made, made["steps"][1]),
                         ([("audio_mute", {"mute": True})], "open the library and then open Discord"))
        self.assertIsNone(steps._before_and_after(made, made["steps"][0]))
        self.assertIsNone(steps._before_and_after({**made, "parts": ["all of it"]}, made["steps"][1]))

    def test_a_text_about_a_look_up_waits_for_it(self):
        note, look = ("note", {"action": "create", "text": "when it starts"}), [("mail_open", {})]
        self.assertTrue(steps._written_too_early(note, look))
        self.assertFalse(steps._written_too_early(note, [("app_open", {"name": "x"})]))

    def test_the_number_left_over_is_the_refresh_rate(self):
        def refresh(request, parts=(), number=1, **args):
            said = steps._part_words(request, list(parts), number)
            return steps._tidy("display_set", {"resolution": "4k", **args}, request, said).get("refresh")
        self.assertEqual(refresh("4k 60"), 60)
        self.assertEqual(refresh("4k at 60 hertz and volume 30", ("4k at 60 hertz", "volume 30")), 60)
        self.assertIsNone(refresh("1440p and set the volume to 60", ("1440p", "set the volume to 60")))
        self.assertIsNone(refresh("1440p and set the volume to 60", ("resolution 1440p", "volume 60")))  # not the user's words
        self.assertEqual(refresh("4k 60", ("4k", "60")), 60)
        self.assertIsNone(refresh("set it to 1080p"))
        self.assertEqual(refresh("4k 60", refresh=120), 120)

    def test_a_speaker_is_not_an_app(self):
        with SimWorld() as w:
            self.assertTrue(capabilities.CAPS["audio_volume"].run(app="TV (HDMI)", percent=25)["ok"])
            self.assertEqual((w.volume, w.app_volume), (25, {}))
            self.assertTrue(capabilities.CAPS["audio_volume"].run(app="Spotify", change="down")["ok"])
            self.assertEqual((w.volume, w.app_volume), (25, {"Spotify": 90}))

    def test_fillers_do_not_reach_a_tool_that_takes_the_users_words(self):
        said = "uhm so can you turn off the, the overlay in uh Steam"
        self.assertEqual(steps._in_clean_words(said, ["turn off the overlay in Steam"]), "turn off the overlay in Steam")
        self.assertEqual(steps._in_clean_words(said, ["disable the overlay"]), said)  # not the user's words
        self.assertEqual(steps._in_clean_words(said, ["turn off the overlay", "in Steam"]), said)

    def test_saying_it_cannot_is_not_success(self):
        for text in ("I can't win matches for you.", "Sorry, but I'm not able to do that.", "I couldn't find it."):
            self.assertIsNotNone(steps._CANNOT.match(text), text)
        self.assertIsNone(steps._CANNOT.match("I can open the store for you."))


class NoFalseClaimTest(unittest.TestCase):
    def test_a_look_up_is_not_a_deed(self):
        job = steps.Run("turn the UI sounds off", 0, None, None)
        job.outcomes = [{"tool": "steam_setting_value", "args": {}, "ok": True, "result": {"ok": True, "value": "on"}}]
        with mock.patch.object(steps, "_answer", return_value="I turned off the UI sounds."):
            ok, reply = steps._finish(job)
            self.assertFalse(ok)
            self.assertNotIn("turned off", reply)
            job.kind = "ask"
        with mock.patch.object(steps, "_answer", return_value="UI sounds are on."):
            self.assertEqual(steps._finish(job), (True, "UI sounds are on."))


if __name__ == "__main__":
    unittest.main()
