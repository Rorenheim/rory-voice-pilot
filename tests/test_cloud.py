"""Cloud agent: message/tool/schema conversion, routing between cloud and Ollama, key storage.
No network: backends and subprocesses are faked."""
import isolate  # noqa: F401 - first: no personal settings, no cloud
import json
import os
import stat
import tempfile
import types
import unittest
from unittest import mock

from voicepilot import cloud
from voicepilot.core import health
from voicepilot.core import llm as model
from voicepilot.cloud import anthropic_api, codex, convert, keys, openai_api
from voicepilot.core import config

TOOLS = [{"type": "function", "function": {
    "name": "open_app", "description": "Open an app",
    "parameters": {"type": "object", "properties": {"app": {"type": "string", "minLength": 1}}, "required": ["app"]}}}]
MSGS = [{"role": "system", "content": "Be brief."},
        {"role": "user", "content": "What is on screen?", "images": ["aGVsbG8="]}]
SCHEMA = {"type": "object", "properties": {"x": {"type": "integer", "minimum": 0}, "why": {"type": "string"}},
          "required": ["x"]}


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(config, "CONFIG_DIR", self.tmp.name),
            mock.patch.object(config, "CONFIG_FILE", os.path.join(self.tmp.name, "config.json")),
            mock.patch.object(config, "_cache", None),
            mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": ""}),
        ]
        for p in self.patches:
            p.start()
        health.reset()
        self.addCleanup(health.reset)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()


class Convert(unittest.TestCase):
    def test_strict_closes_objects_and_drops_unsupported(self):
        out = convert.strict(SCHEMA)
        self.assertFalse(out["additionalProperties"])
        self.assertNotIn("minimum", out["properties"]["x"])
        self.assertEqual(out["required"], ["x"])
        self.assertIn("minimum", SCHEMA["properties"]["x"])  # the original is untouched

    def test_strict_require_all_makes_optional_nullable(self):
        out = convert.strict(SCHEMA, require_all=True)
        self.assertEqual(sorted(out["required"]), ["why", "x"])
        self.assertEqual(out["properties"]["why"], {"anyOf": [{"type": "string"}, {"type": "null"}]})

    def test_turns_start_with_user_and_fold_tool_results(self):
        out = convert.turns([{"role": "assistant", "content": "hi"}, {"role": "tool", "content": "ok"}])
        self.assertEqual([t["role"] for t in out], ["user", "assistant", "user"])
        self.assertTrue(out[2]["text"].startswith("Tool result"))


class Anthropic(unittest.TestCase):
    def test_request_shape(self):
        kw = anthropic_api.request("claude-opus-5-5", MSGS, TOOLS, SCHEMA, 4096, "low")
        self.assertEqual(kw["system"], [{"type": "text", "text": "Be brief.",
                                         "cache_control": {"type": "ephemeral"}}])
        blocks = kw["messages"][0]["content"]
        self.assertEqual(blocks[0]["type"], "image")
        self.assertEqual(blocks[0]["source"]["data"], "aGVsbG8=")
        self.assertEqual(blocks[1], {"type": "text", "text": "What is on screen?"})
        self.assertEqual(kw["tools"][0]["name"], "open_app")
        self.assertIn("input_schema", kw["tools"][0])
        self.assertEqual(kw["output_config"]["effort"], "low")
        self.assertFalse(kw["output_config"]["format"]["schema"]["additionalProperties"])
        self.assertEqual(kw["fallbacks"], "default")
        self.assertNotIn("tool_choice", kw)
        self.assertNotIn("temperature", kw)

    def test_no_fallbacks_on_haiku(self):
        self.assertNotIn("fallbacks", anthropic_api.request("claude-haiku-5-5", MSGS, None, None, 100, ""))

    def test_parse_tool_use_and_refusal(self):
        resp = types.SimpleNamespace(stop_reason="tool_use", content=[
            types.SimpleNamespace(type="thinking", thinking=""),
            types.SimpleNamespace(type="text", text="Opening."),
            types.SimpleNamespace(type="tool_use", name="open_app", input={"app": "steam"})])
        out = anthropic_api.parse(resp)
        out.pop("usage")
        self.assertEqual(out,
                         {"content": "Opening.", "tool_calls": [{"name": "open_app", "arguments": {"app": "steam"}}]})
        with self.assertRaises(cloud.CloudError):
            anthropic_api.parse(types.SimpleNamespace(stop_reason="refusal", content=[]))


class OpenAI(unittest.TestCase):
    def test_request_shape(self):
        body = openai_api.request("gpt-6.3-astra", MSGS, TOOLS, SCHEMA, 4096, "low")
        self.assertEqual(body["instructions"], "Be brief.")
        parts = body["input"][0]["content"]
        self.assertEqual(parts[1], {"type": "input_image", "image_url": "data:image/png;base64,aGVsbG8="})
        self.assertEqual(body["tools"][0]["type"], "function")
        self.assertTrue(body["text"]["format"]["strict"])
        self.assertEqual(body["reasoning"], {"effort": "low"})
        self.assertFalse(body["store"])

    def test_parse_function_call(self):
        out = openai_api.parse({"output": [
            {"type": "reasoning"},
            {"type": "message", "content": [{"type": "output_text", "text": "ok"}]},
            {"type": "function_call", "name": "open_app", "arguments": "{\"app\": \"steam\"}"}]})
        out.pop("usage")
        self.assertEqual(out, {"content": "ok", "tool_calls": [{"name": "open_app", "arguments": {"app": "steam"}}]})


class Codex(unittest.TestCase):
    def test_tool_schema_and_parse(self):
        schema = codex.tool_schema(TOOLS)
        self.assertEqual(schema["properties"]["tool_calls"]["items"]["properties"]["name"]["enum"], ["open_app"])
        out = codex.parse(json.dumps({"content": "", "tool_calls": [
            {"name": "open_app", "arguments_json": "{\"app\": \"steam\"}"}]}), TOOLS, None)
        self.assertEqual(out["tool_calls"], [{"name": "open_app", "arguments": {"app": "steam"}}])

    def test_json_mode_drops_nulls(self):
        out = codex.parse(json.dumps({"x": 3, "why": None}), None, SCHEMA)
        self.assertEqual(json.loads(out["content"]), {"x": 3})

    def test_command_reads_prompt_from_stdin(self):
        cmd = codex.command("/bin/codex", "/tmp/f", "/tmp/f/s.json", "/tmp/f/o.txt", ["/tmp/f/image1.png"], "")
        self.assertEqual(cmd[:2], ["/bin/codex", "exec"])
        self.assertIn("read-only", cmd)
        self.assertEqual(cmd[-2:], ["-i", "/tmp/f/image1.png"])
        self.assertNotIn("-m", cmd)

    def test_prompt_mentions_tools_and_images(self):
        text = codex.prompt(MSGS, TOOLS)
        self.assertIn("open_app", text)
        self.assertIn("[attached image 1]", text)
        self.assertIn("Be brief.", text)

    def test_chat_runs_codex_and_reads_the_answer(self):
        seen = {}

        class FakeProc:
            returncode = 0

            def __init__(self, cmd, **kw):
                seen["cmd"] = cmd
                self.out = cmd[cmd.index("-o") + 1]

            def communicate(self, text=None, timeout=None):
                seen["prompt"] = text
                with open(self.out, "w") as f:
                    f.write(json.dumps({"x": 1, "why": None}))
                return "", ""

            def kill(self):
                pass

        with mock.patch.object(codex, "binary", return_value="/bin/codex"), \
                mock.patch.object(codex.subprocess, "Popen", FakeProc):
            out = codex.chat("", MSGS, None, SCHEMA, 4096, 30, "low")
        self.assertEqual(json.loads(out["content"]), {"x": 1})
        self.assertIn("-i", seen["cmd"])
        self.assertIn('model_reasoning_effort="low"', seen["cmd"])
        self.assertIn("What is on screen?", seen["prompt"])


class Keys(Isolated):
    def test_key_file_is_private_and_status_hides_the_key(self):
        keys.set("anthropic", "sk-ant-secret-1234")
        path = os.path.join(self.tmp.name, "cloud.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with mock.patch.object(codex, "installed", return_value=False):
            status = cloud.status()
        self.assertNotIn("secret", json.dumps(status))
        self.assertEqual(status["providers"]["anthropic"]["key"], "…1234")

    def test_env_wins(self):
        keys.set("openai", "sk-file")
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-env"}):
            self.assertEqual(keys.get("openai"), "sk-env")
        keys.clear("openai")
        self.assertEqual(keys.get("openai"), "")

    def test_switching_provider_clears_model(self):
        with mock.patch.object(codex, "installed", return_value=False):
            cloud.use("anthropic", "claude-sonnet-5-5")
            self.assertEqual(cloud.model(), "claude-sonnet-5-5")
            cloud.use("openai")
            self.assertEqual(cloud.model(), "gpt-6.3-astra")
            cloud.use("local")
        self.assertEqual(cloud.provider(), "")


class Routing(Isolated):
    def _use_anthropic(self):
        config.update({"cloud": {"provider": "anthropic"}})
        keys.set("anthropic", "sk-ant-x")

    def test_inactive_without_key(self):
        config.update({"cloud": {"provider": "anthropic"}})
        self.assertEqual(cloud.active(), "")

    def test_agent_model_uses_cloud_when_active(self):
        self._use_anthropic()
        reply = {"content": "", "tool_calls": [{"name": "open_app", "arguments": {}}]}
        with mock.patch.object(anthropic_api, "chat", return_value=reply) as fake, \
                mock.patch.object(model, "abandonable") as local:
            self.assertEqual(model.chat(MSGS, TOOLS), reply)
        fake.assert_called_once()
        local.assert_not_called()

    def test_agent_model_falls_back_to_ollama(self):
        self._use_anthropic()
        with mock.patch.object(anthropic_api, "chat", side_effect=cloud.CloudError("down")), \
                mock.patch.object(model, "abandonable", return_value={"message": {"content": "local"}}), \
                mock.patch("voicepilot.train.record.write"):
            self.assertEqual(model.chat(MSGS)["content"], "local")

    def test_no_fallback_raises(self):
        self._use_anthropic()
        config.update({"cloud": {"fallback_local": False}})
        with mock.patch.object(anthropic_api, "chat", side_effect=cloud.CloudError("down")):
            with self.assertRaises(cloud.CloudError):
                model.chat(MSGS)

    def test_small_text_jobs_stay_local_unless_everything_is_cloud(self):
        self._use_anthropic()
        here = {"message": {"content": "{\"x\": 5}"}}
        text = [{"role": "user", "content": "text only"}]
        with mock.patch.object(anthropic_api, "chat", return_value={"content": "{\"x\": 2}", "tool_calls": []}) as remote, \
                mock.patch.object(model, "_post", return_value=here) as local:
            self.assertEqual(model.json_call(MSGS, SCHEMA, role="quick"), {"x": 2})  # a screenshot
            local.assert_not_called()
            remote.reset_mock()
            self.assertEqual(model.json_call(text, SCHEMA, role="quick"), {"x": 5})
            remote.assert_not_called()
            config.update({"cloud": {"scope": "all"}})
            self.assertEqual(model.json_call(text, SCHEMA, role="quick"), {"x": 2})


if __name__ == "__main__":
    unittest.main()
