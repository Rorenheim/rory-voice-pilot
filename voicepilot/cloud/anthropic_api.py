"""Claude through the Anthropic Messages API (Console API key; `pip install anthropic`)."""

from __future__ import annotations

import logging

from voicepilot.cloud import convert, keys
from voicepilot.cloud.errors import CloudError

log = logging.getLogger("voicepilot")
DEFAULT_MODEL = "claude-sonnet-5-6"  # fast, and enough for planning steps; opus for more
# Models with server-side refusal fallbacks ("default" picks the fallback by refusal category).
_FALLBACK_PREFIXES = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def messages(msgs: list[dict]) -> list[dict]:
    out = []
    for turn in convert.turns(msgs):
        blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}}
                  for img in turn["images"]]
        if turn["text"] or not blocks:
            blocks.append({"type": "text", "text": turn["text"] or "(no text)"})
        out.append({"role": turn["role"], "content": blocks})
    return out


def tools(specs: list[dict] | None) -> list[dict]:
    return [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in convert.tool_specs(specs)]


def request(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None,
            max_tokens: int, effort: str) -> dict:
    """Keyword arguments for client.beta.messages.create (kept separate so tests can check them)."""
    kwargs: dict = {"model": model, "max_tokens": int(max_tokens), "messages": messages(msgs)}
    system = convert.system_text(msgs)
    if system:
        # The tool list and the rules are the same for every request: cached, they cost a tenth or less.
        kwargs["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    if specs:
        kwargs["tools"] = tools(specs)
    output_config: dict = {}
    if effort:
        output_config["effort"] = effort
    if schema:
        output_config["format"] = {"type": "json_schema", "schema": convert.strict(schema)}
    if output_config:
        kwargs["output_config"] = output_config
    if model.startswith(_FALLBACK_PREFIXES):
        kwargs["betas"] = [_FALLBACK_BETA]
        kwargs["fallbacks"] = "default"
    return kwargs


def parse(response) -> dict:
    if getattr(response, "stop_reason", "") == "refusal":
        raise CloudError("Claude declined this request")
    if getattr(response, "stop_reason", "") in ("schema_enforcement_failed", "max_tokens"):
        raise CloudError("Claude's answer was cut off or didn't fit the format")
    text, calls = [], []
    for block in response.content or []:
        kind = getattr(block, "type", "")
        if kind == "text":
            text.append(block.text)
        elif kind == "tool_use":
            args = block.input if isinstance(block.input, dict) else {}
            calls.append({"name": block.name, "arguments": args})
    return {"content": "".join(text).strip(), "tool_calls": calls, "usage": usage(response)}


def usage(response) -> dict:
    """Tokens of every attempt: a request that a fallback model answered is billed for both."""
    used = getattr(response, "usage", None)
    parts = getattr(used, "iterations", None) or [used]
    total = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for part in parts:
        for ours, theirs in (("input", "input_tokens"), ("output", "output_tokens"),
                             ("cache_read", "cache_read_input_tokens"), ("cache_write", "cache_creation_input_tokens")):
            total[ours] += int(getattr(part, theirs, 0) or 0)
    return total


def chat(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None,
         max_tokens: int, timeout: float, effort: str) -> dict:
    key = keys.get("anthropic")
    if not key:
        raise CloudError("No Anthropic API key. Run: python -m voicepilot.cli cloud key anthropic")
    try:
        import anthropic
    except ImportError as error:
        raise CloudError("The anthropic package is missing. Run: pip install anthropic") from error
    client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=1)
    try:
        response = client.beta.messages.create(**request(model, msgs, specs, schema, max_tokens, effort))
    except anthropic.AuthenticationError as error:
        raise CloudError("Anthropic rejected the API key") from error
    except anthropic.PermissionDeniedError as error:
        raise CloudError("The Anthropic key can't use this model") from error
    except anthropic.NotFoundError as error:
        raise CloudError(f"Anthropic doesn't know the model {model!r}") from error
    except anthropic.RateLimitError as error:
        raise CloudError("Anthropic rate limit; try again in a moment") from error
    except anthropic.APIStatusError as error:
        raise CloudError(f"Anthropic error {error.status_code}: {error.message}") from error
    except anthropic.APIConnectionError as error:
        raise CloudError("Can't reach the Anthropic API") from error
    return parse(response)
