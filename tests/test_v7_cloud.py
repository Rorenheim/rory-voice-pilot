"""Cloud support added in v7: any OpenAI-format server, planning with tool calls, spending limit, private screenshots."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import types
import unittest
import urllib.error
from unittest import mock

from test_cloud import MSGS, SCHEMA, TOOLS, Isolated

from voicepilot import cloud
from voicepilot.agent import steps
from voicepilot.cloud import anthropic_api, compatible, keys, spend
from voicepilot.core import config


class Compatible(Isolated):
    def test_request_and_answer(self):
        body = compatible.request("m", MSGS, TOOLS, SCHEMA, 900, "")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "Be brief."})
        self.assertEqual(body["messages"][1]["content"][1]["type"], "image_url")
        self.assertEqual(body["tools"][0]["function"]["name"], "open_app")
        out = compatible.parse({"choices": [{"message": {"content": None, "tool_calls": [
            {"function": {"name": "open_app", "arguments": "{\"app\": \"steam\"}"}}]}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 7, "prompt_tokens_details": {"cached_tokens": 40}}})
        self.assertEqual(out["tool_calls"], [{"name": "open_app", "arguments": {"app": "steam"}}])
        self.assertEqual(out["usage"], {"input": 60, "cache_read": 40, "output": 7})

    def test_addresses(self):
        for good in ("https://openrouter.ai/api/v1", "http://192.168.1.20:1234/v1", "http://localhost:8080/v1"):
            self.assertEqual(compatible.check_url(good), good)
        for bad in ("http://example.com/v1", "ftp://x", "https://me:secret@example.com/v1", "nonsense"):
            with self.assertRaises(ValueError, msg=bad):
                compatible.check_url(bad)

    def test_ready_without_a_key(self):
        cloud.configure(base_url="http://localhost:1234/v1")
        cloud.use("compatible", "qwen")
        self.assertEqual(cloud.active(), "compatible")

    def test_server_without_reasoning_effort(self):
        cloud.configure(base_url="http://localhost:1234/v1")
        bodies = []

        def answer(req, timeout):
            bodies.append(json.loads(req.data))
            if len(bodies) == 1:
                raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, None)
            return mock.MagicMock(__enter__=lambda s: types.SimpleNamespace(
                read=lambda *a: b'{"choices": [{"message": {"content": "hi"}}]}'))
        with mock.patch.object(compatible._opener, "open", answer):
            self.assertEqual(compatible.chat("m", MSGS, None, None, 100, 5, "low")["content"], "hi")
        self.assertIn("reasoning_effort", bodies[0])
        self.assertNotIn("reasoning_effort", bodies[1])


class Money(Isolated):
    def test_limit_stops_before_the_call(self):
        keys.set("anthropic", "k")
        cloud.use("anthropic")
        cloud.configure(monthly_limit_usd=0.01)
        reply = {"content": "ok", "tool_calls": [], "usage": {"input": 1000, "output": 1000}}
        with mock.patch.object(anthropic_api, "chat", side_effect=lambda *a: dict(reply)) as call:
            cloud.chat(MSGS)  # 1000 in and out on Sonnet: $0.012
            with self.assertRaisesRegex(cloud.CloudError, "limit"):
                cloud.chat(MSGS)
        self.assertEqual(call.call_count, 1)
        self.assertAlmostEqual(cloud.status()["this_month"]["usd"], 0.012)

    def test_unknown_price_with_a_limit_is_refused(self):
        cloud.configure(monthly_limit_usd=5)
        with self.assertRaisesRegex(cloud.CloudError, "price"):
            spend.check("openai", "some-model")
        cloud.configure(price={"input": 1, "output": 2})
        spend.check("openai", "some-model")

    def test_longest_prefix_wins(self):
        self.assertEqual(spend.price("anthropic", "claude-opus-5-6")[0], 4.0)
        self.assertEqual(spend.price("anthropic", "claude-opus-5")[0], 5.0)
        self.assertIsNone(spend.price("anthropic", "claude-unknown"))

    def test_both_attempts_of_a_fallback_are_counted(self):
        part = lambda i, o: types.SimpleNamespace(input_tokens=i, output_tokens=o)  # noqa: E731
        response = types.SimpleNamespace(usage=types.SimpleNamespace(iterations=[part(500, 0), part(400, 200)]))
        self.assertEqual(anthropic_api.usage(response), {"input": 900, "output": 200, "cache_read": 0, "cache_write": 0})


class Privacy(Isolated):
    def test_screenshots_can_stay_home(self):
        keys.set("anthropic", "k")
        cloud.use("anthropic")
        self.assertTrue(cloud.takes(images=True))
        self.assertFalse(cloud.takes())           # small text calls stay local by default
        cloud.configure(send_screenshots="off", scope="all")
        self.assertFalse(cloud.takes(images=True))
        self.assertTrue(cloud.takes())
        with mock.patch.object(anthropic_api, "chat") as call, self.assertRaisesRegex(cloud.CloudError, "stay on this PC"):
            cloud.chat(MSGS)
        call.assert_not_called()

    def test_off_by_default(self):
        self.assertEqual(config.DEFAULTS["cloud"]["provider"], "")
        self.assertEqual(cloud.active(), "")


class Planning(Isolated):
    def test_tool_calls_become_steps(self):
        keys.set("anthropic", "k")
        cloud.use("anthropic")
        tool = types.SimpleNamespace(name="audio_mute", description="Mute.", params={"mute": {"type": "boolean"}},
                                     required=["mute"], reads=(), asks=())
        calls = [{"name": "audio_mute", "arguments": {"mute": True}}, {"name": "decide_next", "arguments": {"then": "x"}}]
        seen = {}

        def answer(model, msgs, specs, schema, *rest):
            seen.update(names=[s["name"] for s in specs], schema=schema)
            return {"content": "", "tool_calls": calls}
        with mock.patch.object(anthropic_api, "chat", answer):
            made = steps.plan("mute it", [tool], "", [])
        self.assertEqual(made["steps"], [("audio_mute", {"mute": True}), ("decide_next", {"then": "x"})])
        self.assertEqual(seen["names"], ["audio_mute", "decide_next", "answer", "ask_user"])
        self.assertIsNone(seen["schema"])

    def test_format_failure_is_an_error_not_an_answer(self):
        with self.assertRaises(cloud.CloudError):
            anthropic_api.parse(types.SimpleNamespace(stop_reason="schema_enforcement_failed", content=[]))


if __name__ == "__main__":
    unittest.main()
