"""Memory tools the agent can call. Saving needs the user's yes (permission 'sensitive' = approval)."""

from __future__ import annotations

from voicepilot import memory
from voicepilot.agent.tools import tool


@tool("memory_save_preference", "memory", "Remember a preference the user just stated, in their "
      "own words: scope = the game or area it applies to, key = what it is about, value = what they want. "
      "Use only what the user said in this request.",
      {"scope": {"type": "string"}, "key": {"type": "string"}, "value": {"type": "string"}},
      ["scope", "key", "value"], permission="sensitive")
def save_preference(scope: str, key: str, value: str) -> dict:
    return {"ok": True, "id": memory.add_preference(scope.lower() or "global", key, value)}


@tool("memory_save_procedure", "memory", "Remember how the user wants a kind of problem handled, as ordered "
      "steps and constraints. name = short id, scope = game or area, triggers = situations, steps = what to do "
      "in order, constraints = things never to do.",
      {"name": {"type": "string"}, "scope": {"type": "string"}, "triggers": {"type": "array", "items": {"type": "string"}},
       "steps": {"type": "array", "items": {"type": "string"}},
       "constraints": {"type": "array", "items": {"type": "string"}}},
      ["name", "scope", "steps"], permission="sensitive")
def save_procedure(name: str, scope: str, steps: list, triggers: list | None = None,
                   constraints: list | None = None) -> dict:
    return {"ok": True, "id": memory.add_procedure(name, scope.lower(), triggers or [], steps, constraints or [])}


@tool("memory_search", "memory", "Look up what the assistant remembers about a topic.",
      {"query": {"type": "string"}}, ["query"])
def search(query: str) -> dict:
    return {"ok": True, **memory.retrieve(query, [w for w in memory.keywords(query)], limit=5)}
