"""Game and app tools: lookup, packs, and the agent call_tool step."""

import isolate  # noqa: F401 - first: no personal settings, no cloud
import unittest
from types import SimpleNamespace
from unittest import mock

from voicepilot.skills import agent
from voicepilot.tools import call_tool, list_tools, tools_for
from voicepilot.tools.registry import identify_game
from voicepilot.tools.store import ensure_packs, load_app, load_game


INSTALLED = [
    {"appid": "1422450", "name": "Deadlock"},
    {"appid": "268910", "name": "Cuphead"},
    {"appid": "1086940", "name": "Baldur's Gate 3"},
    {"appid": "2868840", "name": "Slay the Spire 2"},
    {"appid": "228980", "name": "Steamworks Common Redistributables"},
    {"appid": "1493710", "name": "Proton Experimental"},
]


class ToolLookupTest(unittest.TestCase):
    def setUp(self):
        self.installed = mock.patch("voicepilot.skills.games.installed", return_value=[
            g for g in INSTALLED if "Proton" not in g["name"] and "Redistributable" not in g["name"]
        ])
        self.candidates = mock.patch("voicepilot.skills.games.candidates", side_effect=self._candidates)
        self.running = mock.patch("voicepilot.skills.games.running", return_value=[])
        self.installed.start()
        self.candidates.start()
        self.running.start()
        ensure_packs()

    def tearDown(self):
        mock.patch.stopall()

    def _candidates(self, query, limit=8):
        q = (query or "").lower()
        hits = []
        for game in INSTALLED:
            if "Proton" in game["name"] or "Redistributable" in game["name"]:
                continue
            name = game["name"].lower()
            if q in name or name in q or any(word in name for word in q.split() if len(word) > 3):
                hits.append({**game, "score": 1.0})
        return hits[:limit]

    def test_list_tools_includes_game_and_app_lookups(self):
        names = {item["name"] for item in list_tools()}
        self.assertEqual(names, {
            "list_installed_games", "identify_game", "game_guide", "find_game_action", "app_guide",
        })

    def test_installed_listing_skips_proton_and_runtimes(self):
        text = call_tool("list_installed_games")
        self.assertIn("Deadlock", text)
        self.assertIn("Cuphead", text)
        self.assertNotIn("Proton", text)
        self.assertNotIn("Redistributable", text)

    def test_identify_game_matches_the_four_test_titles(self):
        for name in ("Deadlock", "Cuphead", "Baldur's Gate 3", "Slay the Spire 2"):
            found = identify_game(name)
            self.assertIsNotNone(found, name)
            self.assertEqual(found["name"], name)

    def test_find_game_action_returns_a_menu_path(self):
        cases = [
            ("Deadlock", "open settings", "Settings"),
            ("Cuphead", "open settings", "Options"),
            ("Baldur's Gate 3", "continue", "Continue"),
            ("Slay the Spire 2", "open settings", "Settings"),
        ]
        for game, goal, control in cases:
            text = call_tool("find_game_action", f"game={game} goal={goal}")
            self.assertIn(game, text)
            self.assertIn(control, text)
            self.assertIn("Steps:", text)

    def test_discord_mute_and_telegram_draft(self):
        mute = call_tool("app_guide", "app=discord goal=mute")
        self.assertIn("Mute", mute)
        self.assertIn("Discord", mute)
        draft = call_tool("app_guide", "app=telegram goal=draft message")
        self.assertIn("Telegram", draft)
        self.assertIn("contact", draft.lower())
        self.assertTrue(load_app("discord"))
        self.assertTrue(load_game("268910").get("actions"))

    def test_tools_for_offers_game_or_app_guides(self):
        game_names = {item["name"] for item in tools_for("open settings", {"name": "Cuphead", "appid": "268910"})}
        self.assertIn("find_game_action", game_names)
        app_names = {item["name"] for item in tools_for("mute discord")}
        self.assertIn("app_guide", app_names)


class AgentToolCallTest(unittest.TestCase):
    def test_call_tool_is_a_note_not_a_click(self):
        obs = SimpleNamespace(
            digest="abc",
            words=[SimpleNamespace(text="Options", cx=0.5, cy=0.5)],
            windows="",
            steam_page="",
            steam={},
            controls={},
            usable=[],
            differs=lambda *_a: False,
        )
        decisions = [
            {"action": "call_tool", "note": "need Cuphead guide", "id": -1, "x": -1, "y": -1,
             "key": "Cuphead", "text": "game_guide"},
            {"action": "done", "note": "guide loaded", "id": -1, "x": -1, "y": -1, "key": "", "text": ""},
        ]

        class Token:
            def check(self):
                return None

            def sleep(self, _seconds):
                return None

        with mock.patch.object(agent, "Observation", return_value=obs), \
             mock.patch.object(agent, "_decide", side_effect=decisions), \
             mock.patch.object(agent, "current_token", return_value=Token()), \
             mock.patch.object(agent, "current_progress", return_value=None), \
             mock.patch.object(agent.devices, "hold_pad"), \
             mock.patch.object(agent.devices, "release_pad"), \
             mock.patch.object(agent.devices, "click") as click, \
             mock.patch.object(agent.llm, "unload"), \
             mock.patch.object(agent.screen, "session", return_value="desktop"), \
             mock.patch.object(agent.ocr, "listing", return_value='[0] Options @ (0.50, 0.50)'), \
             mock.patch("voicepilot.skills.steamdom.available", return_value=False), \
             mock.patch.object(agent, "_lookup_hints", return_value=("", True)), \
             mock.patch.object(agent, "_hint_text", return_value=""), \
             mock.patch.object(agent, "_save_hint"), \
             mock.patch("voicepilot.tools.registry.prompt_lines", return_value="Tools: game_guide"), \
             mock.patch("voicepilot.tools.registry.tools_for", return_value=[{"name": "find_game_action"}]), \
             mock.patch("voicepilot.tools.call_tool", return_value="Cuphead Options menu") as tool:
            ok, message = agent.run("open settings", {"appid": "268910", "name": "Cuphead"}, False,
                                    researched=True)
        self.assertTrue(ok, message)
        tool.assert_called()
        click.assert_not_called()
        self.assertIn("call_tool", agent.ACTIONS)


if __name__ == "__main__":
    unittest.main()
