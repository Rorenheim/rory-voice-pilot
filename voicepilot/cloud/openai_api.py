"""OpenAI models through the Responses API with an OpenAI API key (plain HTTP, no extra package)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from voicepilot.cloud import convert, keys
from voicepilot.cloud.errors import CloudError

DEFAULT_MODEL = "gpt-6.3-astra"
URL = "https://api.openai.com/v1/responses"


def inputs(msgs: list[dict]) -> list[dict]:
    out = []
    for turn in convert.turns(msgs):
        if turn["role"] == "assistant":
            out.append({"role": "assistant", "content": [{"type": "output_text", "text": turn["text"]}]})
            continue
        parts = [{"type": "input_text", "text": turn["text"] or "(no text)"}]
        parts += [{"type": "input_image", "image_url": f"data:image/png;base64,{img}"} for img in turn["images"]]
        out.append({"role": "user", "content": parts})
    return out


def request(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None,
            max_tokens: int, effort: str) -> dict:
    body: dict = {"model": model, "input": inputs(msgs), "max_output_tokens": int(max_tokens), "store": False}
    system = convert.system_text(msgs)
    if system:
        body["instructions"] = system
    if specs:
        body["tools"] = [{"type": "function", "name": t["name"], "description": t["description"],
                          "parameters": t["parameters"], "strict": False} for t in convert.tool_specs(specs)]
    if schema:
        body["text"] = {"format": {"type": "json_schema", "name": "answer",
                                   "schema": convert.strict(schema, require_all=True), "strict": True}}
    if effort:
        body["reasoning"] = {"effort": effort}
    return body


def parse(data: dict) -> dict:
    text, calls = [], []
    for item in data.get("output") or []:
        kind = item.get("type")
        if kind == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text":
                    text.append(part.get("text") or "")
                elif part.get("type") == "refusal":
                    raise CloudError("The model declined this request")
        elif kind == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append({"name": item.get("name", ""), "arguments": args if isinstance(args, dict) else {}})
    used = data.get("usage") or {}
    cached = int((used.get("input_tokens_details") or {}).get("cached_tokens") or 0)
    return {"content": "".join(text).strip(), "tool_calls": calls,
            "usage": {"input": max(0, int(used.get("input_tokens") or 0) - cached), "cache_read": cached,
                      "output": int(used.get("output_tokens") or 0)}}


def chat(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None,
         max_tokens: int, timeout: float, effort: str) -> dict:
    key = keys.get("openai")
    if not key:
        raise CloudError("No OpenAI API key. Run: python -m voicepilot.cli cloud key openai")
    body = request(model, msgs, specs, schema, max_tokens, effort)
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = (json.load(error).get("error") or {}).get("message") or ""
        except Exception:  # noqa: BLE001 - the body is only for the message
            pass
        if error.code == 401:
            raise CloudError("OpenAI rejected the API key") from error
        if error.code == 429:
            raise CloudError("OpenAI rate limit or quota; try again later") from error
        raise CloudError(f"OpenAI error {error.code}: {detail[:200]}") from error
    except (urllib.error.URLError, OSError) as error:
        raise CloudError("Can't reach the OpenAI API") from error
    return parse(data)
