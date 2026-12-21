"""Registers the tools of Rory's MCP servers (Gamescope, Steam) into the agent's registry."""

from __future__ import annotations

import logging

log = logging.getLogger("voicepilot")


def register() -> None:
    try:
        from voicepilot.integrations import mcp_bridge
    except ImportError:
        return
    mcp_bridge.register_all()


register()
