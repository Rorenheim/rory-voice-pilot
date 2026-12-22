"""Typed tools the agent can call, grouped by domain, each with a permission class.

A tool is a plain function run(**args) -> dict: whatever the model needs to see (keep it small), and how it
ended as one of the outcomes in core/outcome.py. Tools that change state also return "before" / "after" and may
have verify(args, result) -> (ok, observed) that re-reads the real state. Everything calls a tool through
Tool.call(), which turns a crash, a missing service or a failed check into the matching outcome.

Permission classes:
  read        inspect only; always allowed
  reversible  changes something that can be changed back; allowed
  sensitive   restarts, deletes, account/system changes; needs the user's approval each time
  blocked     never offered to the model
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from voicepilot.core import health, outcome
from voicepilot.core.tasks import Cancelled, current_token

log = logging.getLogger("voicepilot")

# Tools that open or start something. They run once per task and target; a check step looks instead.
LAUNCH = ("app_start", "web_search", "browser_go", "steam_open_page", "steam_launch",
          "steam_open_big_picture", "steam_open_game_page", "steam_open_chat", "steam_open_screenshots",
          "steam_open_controller_config", "steam_open_controller_settings", "steam_open_menu",
          "gmail_open", "calendar_open", "app_open", "game_launch", "web_open", "mail_open", "steam_page", "steam_store")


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

    service: str = ""                                 # what it runs on, as named in core/health.py
    # What the planner may do with it, said here once instead of in patterns that look for words in a request:
    if_asked: str | dict = ""                         # "The user ...": when it may be used at all; {action: when} for some actions
    traits: tuple = ()                                # screen, opens, shows, looks, on_game (agent/steps.py), silent (agent/proof.py)
    wish: str = ""                                    # the argument that takes the request in the user's own words
    leave_out: object = None                          # () -> {argument: choices that don't exist right now}
    open: object = None                               # (args, the words for this step) -> what the user still has to say (agent/gaps.py)
    tidy: object = None                               # (args, request, the words for this step or "") -> args; the user's own numbers and names win

    def rule(self, args: dict | None) -> str:
        """The condition this call depends on, "" if there is none."""
        if isinstance(self.if_asked, dict):
            return self.if_asked.get(str((args or {}).get("action") or ""), "")
        return self.if_asked

    def usable(self) -> bool:
        """Whether it can run right now. A service that is down takes only its own tools away."""
        if self.service and not health.usable(self.service):
            return False
        try:
            return self.available is None or bool(self.available())
        except Exception:  # noqa: BLE001 - it can't even say so
            log.exception("tool %s: its availability check failed, leaving it out", self.name)
            return False

    def call(self, args: dict, settle_s: float = 0.0) -> dict:
        """Run it. Always returns a result with one outcome; only a cancelled task raises."""
        if not (health.usable(self.service) if self.service else self.usable()):  # a service may be reconnecting right now
            why = health.why(self.service) if self.service else ""
            return outcome.unavailable(f"{self.service or self.name.replace('_', ' ')} isn't available right now"
                                       + (f" ({why})" if why else ""))
        try:
            result = outcome.settle(self.run(**args))
        except Cancelled:
            raise
        except TypeError as error:
            log.exception("tool %s: bad arguments", self.name)
            return outcome.failed(f"bad arguments: {error}")
        except Exception as error:  # noqa: BLE001 - one crashing tool is one failed step
            log.warning("tool %s failed: %s: %s", self.name, type(error).__name__, error, exc_info=not isinstance(error, outcome.BRIEF))
            result = outcome.from_error(error, reads=self.only_reads(args))
        unclear = result["outcome"] == outcome.UNCLEAR
        if self.verify is None or not (result["ok"] or unclear):
            return result
        if settle_s:
            current_token().sleep(settle_s)  # let the change settle before reading it back
        try:
            good, seen = self.verify(args, result)
        except Cancelled:
            raise
        except Exception as error:  # noqa: BLE001
            log.warning("tool %s: its check failed: %s", self.name, error)
            good, seen = None, f"check failed: {error}"
        if unclear:  # the read-back settles it, if it can
            if good is None:
                return result
            if not good:
                return outcome.failed(str(seen or "it did not go through")[:200], retry=True)  # it surely did not happen
            result.pop("reason", None)
            result.update(outcome.done())
        result["verified"] = None if good is None else bool(good)  # None: accepted, but nothing reports the effect
        result.setdefault("check", seen)
        if good is not None and not good:
            result.update(ok=False, outcome=outcome.UNVERIFIED, reason=str(seen or "the change doesn't show")[:200])
        return result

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
         required: list | None = None, permission: str = "read", verify=None, available=None, **about):
    """Decorator: register fn as a tool. about: if_asked, traits, wish, leave_out, tidy (see Tool)."""
    def register(fn):
        add(Tool(name, domain, description, fn, params or {}, required or [], permission, verify, available, **about))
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


_loaded = False


def load() -> None:
    """Import every integration so its tools register (MCP tools register via the bridge)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    import importlib

    for module in ("voicepilot.integrations.audio", "voicepilot.integrations.system", "voicepilot.integrations.performance",
                   "voicepilot.integrations.steam", "voicepilot.adapters.deadlock",
                   "voicepilot.integrations.desktop", "voicepilot.memory.tools",
                   "voicepilot.notes.tools", "voicepilot.agent.help", "voicepilot.agent.conversation", "voicepilot.integrations.input_tools", "voicepilot.integrations.ui", "voicepilot.integrations.controller_layout", "voicepilot.reminders.tools",
                   "voicepilot.integrations.google_web", "voicepilot.integrations.bluetooth",
                   "voicepilot.integrations.display", "voicepilot.integrations.media", "voicepilot.integrations.text_focus", "voicepilot.integrations.fields", "voicepilot.integrations.network",
                   "voicepilot.integrations.session_switch",
                   "voicepilot.integrations.mcp_tools", "voicepilot.integrations.pc_tools",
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
