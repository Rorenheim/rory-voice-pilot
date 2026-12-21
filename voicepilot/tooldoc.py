"""Writes docs/tools.md from the tool registry: `rory tools > docs/tools.md`. A test keeps the two equal."""

from __future__ import annotations

HEAD = """# Tools Rory can use

Written from the code by `rory tools > docs/tools.md`. Don't edit it by hand.

These are the {n} tools the model is offered, in {g} groups. For each request, code narrows them to the ones that can matter and
that work in the current session, and the model plans with those.

- **looks**: changes nothing.
- **changes**: runs straight away; you can change it back.
- **asks**: Rory asks and waits for your yes, every time.

A tool with several actions can have more than one: "changes; asks for: remove" runs most actions and asks before removing.
Your own tools appear under "plugins" on your PC ([write-a-tool.md](write-a-tool.md)).
"""
WORDS = {"read": "looks", "reversible": "changes", "sensitive": "asks"}


def permission(tool) -> str:
    out = WORDS[tool.permission]
    if tool.permission == "reversible" and tool.reads:
        out += "; only looks for: " + ", ".join(tool.reads)
    if tool.permission != "sensitive" and tool.asks:
        out += "; asks for: " + ", ".join(tool.asks)
    return out


def page() -> str:
    from voicepilot import capabilities
    from voicepilot.agent import tools

    tools.load()
    own = [t for t in capabilities.CAPS.values() if t.domain in capabilities.GROUPS and t.domain not in ("services", "plugins")]
    groups = [g for g in capabilities.GROUPS if any(t.domain == g for t in own)]
    out = [HEAD.format(n=len(own), g=len(groups))]
    for group in groups:
        out.append(f"\n## {group}\n\n| Tool | Permission | What it does |\n|---|---|---|")
        for t in sorted((t for t in own if t.domain == group), key=lambda t: t.name):
            text = " ".join(t.description.split()).replace("|", "\\|")
            out.append(f"| `{t.name}` | {permission(t)} | {text} |")
    return "\n".join(out) + "\n"
