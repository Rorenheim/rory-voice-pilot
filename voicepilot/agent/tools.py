"""Typed tools the agent can call, grouped by domain, each with a permission class.

A tool is a plain function run(**args) -> dict. The dict should carry "ok" and whatever the
model needs to see (keep it small). Tools that change state also return "before" / "after"
and may have verify(args, result) -> (ok, observed) that re-reads the real state; the
engine only marks a step done when that check passes.

Permission classes:
  read        inspect only; always allowed
  reversible  changes something that can be changed back; allowed
  sensitive   restarts, deletes, account/system changes; needs the user's approval each time
  blocked     never offered to the model
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger("voicepilot")

DOMAINS = {
    "audio": "sound devices, per-app audio streams, volume, PipeWire",
    "system": "processes, logs, hardware, the Linux system",
    "steam": "the Steam client: library, game properties, downloads, Steam settings, Steam Input, "
             "friends, screenshots, music, Big Picture / Game Mode pages",
    "game": "a specific game's own files: its config, logs, in-game settings, what the game supports",
    "gamescope": "Game Mode compositor: FPS limit, scaling/FSR, HDR, VRR, tearing, focused app",
    "desktop": "KDE desktop: windows and apps",
    "memory": "the assistant's memory: preferences and procedures the user teaches",
    "notes": "the user's written notes: create, add to, list, show on screen, hide, delete",
    "assistant": "what the assistant itself can do (help)",
    "input": "virtual keyboard typing and keys, in-game chat, web search and sites in the browser, "
             "looking at what is on screen",
}

# Tools that open or start something. They run once per task and target; a check step looks instead.
LAUNCH = ("do_open_app", "do_open_game", "web_search", "browser_go", "steam_open_page", "steam_launch",
          "steam_open_big_picture", "steam_open_game_page", "steam_open_chat", "steam_open_screenshots",
          "steam_open_controller_config", "steam_open_controller_settings", "steam_open_menu",
          "gmail_open", "calendar_open", "app_open", "game_launch", "web_open", "mail_open", "steam_page")


@dataclass
class Tool:
    name: str
    domain: str
    description: str
    run: object
    params: dict = field(default_factory=dict)       # JSON-schema properties
    required: list = field(default_factory=list)
    permission: str = "read"
    verify: object = None                             # (args, result) -> (bool, str)
    available: object = None                          # () -> bool; None = always
    # For a tool with an "action" argument, where one permission doesn't fit every action:
    reads: tuple = ()                                 # actions that only look
    asks: tuple = ()                                  # actions the user has to approve each time

    def needs_approval(self, args: dict | None) -> bool:
        return self.permission == "sensitive" or str((args or {}).get("action") or "") in self.asks

    def only_reads(self, args: dict | None) -> bool:
        return self.permission == "read" or str((args or {}).get("action") or "") in self.reads

    def read_only(self) -> "Tool | None":
        """This tool with nothing but its reading actions, for requests that only ask something."""
        if self.permission == "read":
            return self
        if not self.reads:
            return None
        import copy

        t = copy.copy(self)
        t.permission, t.asks = "read", ()
        t.params = {**self.params, "action": {**self.params.get("action", {}), "enum": list(self.reads)}}
        return t

    def spec(self) -> dict:
        """Ollama / OpenAI function-tool spec."""
        return {"type": "function", "function": {
            "name": self.name,
            "description": f"[{self.permission}] {self.description}",
            "parameters": {"type": "object", "properties": self.params, "required": self.required},
        }}


TOOLS: dict[str, Tool] = {}
# Internal tools that share their name with a capability. The capability is what the model sees under that
# name and calls the internal one; which of the two was imported first must not matter.
SHADOWED: dict[str, Tool] = {}


def tool(name: str, domain: str, description: str, params: dict | None = None,
         required: list | None = None, permission: str = "read", verify=None, available=None):
    """Decorator: register fn as a tool."""
    def register(fn):
        add(Tool(name, domain, description, fn, params or {}, required or [], permission, verify, available))
        return fn
    return register


def add(t: Tool) -> None:
    old = TOOLS.get(t.name)
    if old is not None and old is not t:
        if getattr(old, "cap", False) and not getattr(t, "cap", False):
            SHADOWED[t.name] = t  # an internal tool arriving after its capability
            return
        if getattr(t, "cap", False) and not getattr(old, "cap", False):
            SHADOWED[t.name] = old
    TOOLS[t.name] = t


def get(name: str) -> Tool | None:
    load()
    return TOOLS.get(name)


def for_domains(domains: list[str]) -> list[Tool]:
    load()
    out = []
    for t in TOOLS.values():
        if t.domain not in domains or t.permission == "blocked":
            continue
        if _index_says_unsupported(t):
            continue
        try:
            if t.available is not None and not t.available():
                continue
        except Exception:  # noqa: BLE001 - an availability probe must never break planning
            continue
        out.append(t)
    return out


def _index_says_unsupported(t) -> bool:
    try:
        from voicepilot.discovery import scan

        return scan.unsupported(t.domain, t.name)
    except Exception:  # noqa: BLE001 - no index yet
        return False


_loaded = False


def load() -> None:
    """Import every integration so its tools register (MCP tools register via the bridge)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    import importlib

    for module in ("voicepilot.integrations.audio", "voicepilot.integrations.system",
                   "voicepilot.integrations.steam", "voicepilot.adapters.deadlock",
                   "voicepilot.integrations.desktop", "voicepilot.memory.tools",
                   "voicepilot.notes.tools", "voicepilot.agent.help", "voicepilot.agent.conversation", "voicepilot.integrations.input_tools", "voicepilot.integrations.ui", "voicepilot.integrations.controller_layout", "voicepilot.reminders.tools",
                   "voicepilot.integrations.google_web", "voicepilot.integrations.bluetooth",
                   "voicepilot.integrations.display", "voicepilot.integrations.network",
                   "voicepilot.integrations.session_switch",
                   "voicepilot.integrations.mcp_tools", "voicepilot.integrations.skills_tools",
                   "voicepilot.capabilities"):
        try:
            importlib.import_module(module)
        except Exception:  # noqa: BLE001
            log.exception("tools: %s failed to load", module)
    try:
        from voicepilot import capabilities

        capabilities.install()
    except Exception:  # noqa: BLE001
        log.exception("tools: capabilities failed to install")
    from voicepilot import sdk

    sdk.load()
