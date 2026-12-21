"""Shared conversions from Rory's Ollama-shaped messages, tool specs and JSON schemas."""

from __future__ import annotations

import copy
import json

# Keywords structured outputs reject (Anthropic) or that strict mode cannot express.
_UNSUPPORTED = ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "pattern", "minItems", "maxItems", "uniqueItems", "default")


def tool_specs(specs: list[dict] | None) -> list[dict]:
    """Ollama {"type":"function","function":{...}} specs -> [{"name","description","parameters"}]."""
    out = []
    for spec in specs or []:
        fn = spec.get("function") if isinstance(spec.get("function"), dict) else spec
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        params = fn.get("parameters") if isinstance(fn.get("parameters"), dict) else {}
        params = dict(params) or {"type": "object", "properties": {}}
        params.setdefault("type", "object")
        params.setdefault("properties", {})
        out.append({"name": name, "description": str(fn.get("description") or ""), "parameters": params})
    return out


def strict(schema: dict | None, require_all: bool = False) -> dict:
    """A copy of schema that structured outputs accept: every object closed (additionalProperties false),
    unsupported constraints dropped. require_all (OpenAI strict mode) makes every property required and
    lets the ones that were optional be null."""
    schema = copy.deepcopy(schema or {"type": "object", "properties": {}})

    def walk(node):
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        node = {k: walk(v) for k, v in node.items() if k not in _UNSUPPORTED}
        if node.get("type") == "object" or "properties" in node:
            node["type"] = "object"
            props = node.setdefault("properties", {})
            node["additionalProperties"] = False
            if require_all:
                had = set(node.get("required") or [])
                for key in props:
                    if key not in had:
                        props[key] = {"anyOf": [props[key], {"type": "null"}]}
                node["required"] = list(props)
        return node

    return walk(schema)


def system_text(messages: list[dict]) -> str:
    return "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "system").strip()


def turns(messages: list[dict]) -> list[dict]:
    """Non-system messages as {"role": "user"|"assistant", "text", "images"}; tool results become user text."""
    out = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        text = str(m.get("content") or "")
        if role == "tool":
            role, text = "user", f"Tool result: {text}"
        elif role != "assistant":
            role = "user"
        images = [str(i) for i in (m.get("images") or []) if i]
        out.append({"role": role, "text": text, "images": images})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "text": "Continue.", "images": []})
    return out


def parse_json(text: str) -> dict | None:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):] if "{" in text else text
    try:
        data = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start:end + 1])
        except ValueError:
            return None
    return data if isinstance(data, dict) else None
