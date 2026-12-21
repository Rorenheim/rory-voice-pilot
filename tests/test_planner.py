import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest

import steam_catalog
from unittest import mock

from voicepilot.router import planner


class SplitTest(unittest.TestCase):
    def check(self, text, expected):
        self.assertEqual(planner.split(text), expected, text)

    def test_and_between_commands(self):
        self.check("open browser and open linkedin", ["open browser", "open linkedin"])
        self.check("increase volume by 10 and take a screenshot", ["increase volume by 10", "take a screenshot"])

    def test_then_and_after_that(self):
        self.check("Open the browser, then go to LinkedIn.", ["Open the browser", "go to LinkedIn"])
        self.check("open cuphead and after that set volume to 40", ["open cuphead", "set volume to 40"])
        self.check("close cuphead, open deadlock and then join the deadlock room",
                   ["close cuphead", "open deadlock", "join the deadlock room"])

    def test_names_and_typed_text_stay_whole(self):
        self.check("open Hellblade and Senua", ["open Hellblade and Senua"])
        self.check("type salt and pepper", ["type salt and pepper"])
        self.check("type hello world then press enter", ["type hello world", "press enter"])

    def test_single_command(self):
        self.check("turn up the volume", ["turn up the volume"])
        self.assertFalse(planner.is_compound("open steam settings"))

    def test_settings_chain_is_one_step(self):
        with mock.patch.object(planner, "_tab_names", return_value=["customization", "audio"]):
            self.check("Go to Settings -> Customization -> Change my boot screen to something different",
                       ["Go to Settings, Customization, Change my boot screen to something different"])
            self.check("Go to Settings, open Customization and change my boot screen to something different.",
                       ["Go to Settings, open Customization, change my boot screen to something different"])
            self.check("Open Settings and go to Customization menu.",
                       ["Open Settings, go to Customization menu"])
            self.check("Open Settings and then go to Customization Options.",
                       ["Open Settings, go to Customization Options"])

    def test_wake_crumbs_are_dropped(self):
        self.check("Air Rory, Open Settings.", ["Open Settings"])
        self.check("Errory Go to Settings and open Customization menu.",
                   ["Go to Settings, open Customization menu"])


class RunPlanTest(unittest.TestCase):
    def test_runs_steps_in_order_and_stops_on_failure(self):
        from voicepilot.core.tasks import CancelToken
        from voicepilot.router import registry, router
        from voicepilot.router.registry import Context, Skill

        ran = []

        def ok_skill(ctx):
            ran.append(ctx.text)
            return True, f"did {ctx.text}"

        def bad_skill(ctx):
            ran.append(ctx.text)
            return False, "nope"

        fake = {"good": Skill("good", "", ok_skill), "bad": Skill("bad", "", bad_skill)}

        def fake_route(text, running, gpu, allow_plan=True):
            return router.Route("rule", "bad" if "fail" in text else "good", {"action": "x"})

        progress = mock.Mock()
        trace = {}
        ctx = Context("a then fail then c", {"steps": ["a", "fail", "c"]}, CancelToken(), progress, trace)
        explored = []

        def fake_explore(goal, request, finished):
            explored.append((goal, request, list(finished)))
            return False, "explorer could not either"

        with mock.patch.object(router, "route", fake_route), mock.patch.object(registry, "get", fake.get), \
                mock.patch.object(planner, "explore", fake_explore), \
                mock.patch("voicepilot.skills.games.running", return_value=[]), \
                mock.patch("voicepilot.skills.common.use_gpu", return_value=False), \
                mock.patch("voicepilot.control.uinput.devices.hold_pad"), \
                mock.patch("voicepilot.control.uinput.devices.release_pad"):
            ok, message = planner.run_plan(ctx)
        self.assertFalse(ok)
        self.assertEqual(ran, ["a", "fail"])
        self.assertIn("Step 2", message)
        self.assertEqual(explored, [("fail", "a then fail then c", ["a -> did a"])])  # failed step was explored
        self.assertEqual([e["status"] for e in trace["plan"]], ["done", "failed", "pending"])
        progress.step.assert_any_call(2, 3, "fail")


class RouterPlanTest(unittest.TestCase):
    def setUp(self):
        steam_catalog.use(self)

    def test_compound_goes_to_plan(self):
        from voicepilot.router import router

        with mock.patch("voicepilot.skills.watch.match", return_value=None):
            found = router.route("open browser and open linkedin", "", False)
        self.assertEqual(found.skill, "plan")
        self.assertEqual(found.intent["steps"], ["open browser", "open linkedin"])

    def test_website_rule(self):
        from voicepilot.router import rules

        self.assertEqual(rules.match("open linkedin")["action"], "open_website")
        self.assertEqual(rules.match("go to reddit.com")["action"], "open_website")

    def test_settings_change_rule(self):
        from voicepilot.router import rules

        found = rules.match("in settings change my boot screen to something different")
        self.assertEqual(found["action"], "steam_setting")
        found = rules.match("In Customization menu select Special Delivery as my wake up movie.")
        self.assertEqual(found["action"], "steam_setting")
        found = rules.match("go to Customization menu")
        self.assertEqual(found["action"], "steam_settings")
        self.assertEqual(found["target"], "customization")
        found = rules.match("Close settings")
        self.assertEqual(found["target"], "close")
        found = rules.match("open library")
        self.assertEqual(found["action"], "open_steam")
        found = rules.match("I asked you to change it to Hades, not to Default.")
        self.assertEqual(found["action"], "steam_setting")


class WebTest(unittest.TestCase):
    def test_urls(self):
        from voicepilot.skills import web

        self.assertEqual(web.url_for("open LinkedIn"), "https://www.linkedin.com/")
        self.assertEqual(web.url_for("go to youtube.com"), "https://youtube.com")
        self.assertIsNone(web.url_for("open zorblax"))
        self.assertTrue(web.BROWSER_WORDS.match(web.site_name("open the browser")))

    def test_search_is_not_always_the_web(self):
        from voicepilot.router import rules
        from voicepilot.skills import web

        library = rules.match("search for isaac game in my library")
        self.assertEqual(library["action"], "steam_search")
        self.assertEqual(library["target"], "library")
        self.assertIn("isaac", library["text"])
        store = rules.match("search the store for hades")
        self.assertEqual(store["action"], "steam_search")
        self.assertEqual(store["target"], "store")
        web_search = rules.match("search the web for weather")
        self.assertEqual(web_search["action"], "open_website")
        self.assertEqual(web_search["text"], "weather")
        self.assertEqual(rules.match("google cuphead")["action"], "open_website")
        self.assertIsNone(rules.match("search for isaac"))
        self.assertIsNone(web.SEARCH.match("search for isaac game in my library"))
        self.assertEqual(planner.split("Go to search and search for isaac"),
                         ["Go to search, search for isaac"])


if __name__ == "__main__":
    unittest.main()


class RepairTest(unittest.TestCase):
    def test_misheard_name_is_fixed_and_rerouted(self):
        from voicepilot.router import repair

        with mock.patch.object(repair, "_names", return_value="Games: Deadlock"), \
                mock.patch("voicepilot.core.llm.chat", return_value={"meant": "open Deadlock", "changed": True}):
            self.assertEqual(repair.fix("open the lock", False), "open Deadlock")
        with mock.patch.object(repair, "_names", return_value="Games: Deadlock"), \
                mock.patch("voicepilot.core.llm.chat", return_value={"meant": "open cuphead", "changed": False}):
            self.assertIsNone(repair.fix("open cuphead", False))

    def test_dead_end_messages(self):
        from voicepilot.router import repair

        self.assertTrue(repair.DEAD_END.search('No installed game matches "the lock".'))
        self.assertFalse(repair.DEAD_END.search("Started Cuphead."))

    def test_agent_model_setting(self):
        from voicepilot.core import llm

        with mock.patch("voicepilot.core.config.load", return_value={"agent_model": "x-vl", "llm_model": "small"}):
            self.assertEqual(llm.agent_model(), "x-vl")
            self.assertEqual(llm.action_model(), "small")
