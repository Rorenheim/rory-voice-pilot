"""JSON schemas of tools, in the form the local model's server accepts.

The planner puts every tool in one schema, and Ollama turns that into a grammar. A single tool with a "$ref" it can't
follow, an empty enum or a huge maxItems makes it refuse the whole request (HTTP 400), so tools from connected services
and plugins are made plain first."""

from __future__ import annotations

import copy
import json

MAX_DEPTH = 4      # objects nested deeper than this are left open: "any object"
MAX_ITEMS = 50     # a larger bound is dropped, the grammar would spell out every item
MAX_SIZE = 2500    # characters of one argument's schema before its inner structure is left open
_ANY = {}


def inline(spec, root: dict, seen: tuple = ()):
    """The schema with every local "$ref" replaced by what it points to. A definition inside itself becomes "anything"."""
    if isinstance(spec, list):
        return [inline(s, root, seen) for s in spec]
    if not isinstance(spec, dict):
        return spec
    ref = spec.get("$ref")
    if isinstance(ref, str):
        if ref in seen:
            return dict(_ANY)
        rest = {k: v for k, v in spec.items() if k != "$ref"}
        target = _follow(ref, root)
        target = inline(target, root, (*seen, ref)) if isinstance(target, dict) else dict(_ANY)
        return {**target, **inline(rest, root, seen)}
    return {k: inline(v, root, seen) for k, v in spec.items() if k not in ("$defs", "definitions")}


def _follow(ref: str, root: dict):
    if not ref.startswith("#/"):
        return None
    at = root
    for key in ref[2:].split("/"):
        key = key.replace("~1", "/").replace("~0", "~")
        if not isinstance(at, dict) or key not in at:
            return None
        at = at[key]
    return copy.deepcopy(at)


def plain(spec, depth: int = 0) -> dict:
    """Only what a grammar needs, with everything Ollama is known to refuse taken out."""
    if not isinstance(spec, dict) or "$ref" in spec:
        return dict(_ANY)
    out: dict = {}
    if isinstance(spec.get("type"), (str, list)) and spec["type"]:
        out["type"] = spec["type"]
    if isinstance(spec.get("enum"), list) and spec["enum"]:
        out["enum"] = spec["enum"]
    if "const" in spec:
        out["const"] = spec["const"]
    if depth >= MAX_DEPTH:
        return out
    if isinstance(spec.get("items"), dict):
        out["items"] = plain(spec["items"], depth + 1)
    for key in ("minItems", "maxItems"):
        if isinstance(spec.get(key), int) and 0 <= spec[key] <= MAX_ITEMS:
            out[key] = spec[key]
    if isinstance(spec.get("properties"), dict) and spec["properties"]:
        out["properties"] = {k: plain(v, depth + 1) for k, v in spec["properties"].items()}
        needed = [k for k in spec.get("required") or [] if k in out["properties"]]
        if needed:
            out["required"] = needed
        if spec.get("additionalProperties") is False:
            out["additionalProperties"] = False
    options = spec.get("anyOf") or spec.get("oneOf")
    if isinstance(options, list) and options:
        out["anyOf"] = [plain(o, depth + 1) for o in options]
    if isinstance(spec.get("allOf"), list):
        for part in spec["allOf"]:
            out = {**plain(part, depth + 1), **out}
    return out


def argument(spec) -> dict:
    """One argument of a tool, for the planner's schema."""
    out = plain(spec)
    if len(json.dumps(out, default=str)) > MAX_SIZE:
        out = plain(spec, MAX_DEPTH)
    return out
