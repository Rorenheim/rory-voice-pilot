"""Scenario benchmarks for the v3 engine (dry runs: nothing on the machine changes)."""

from __future__ import annotations

import json
import urllib.request
from contextlib import contextmanager
from unittest import mock


@contextmanager
def using_model(name: str | None):
    """Run the agent on another Ollama model for the length of a benchmark."""
    if not name:
        yield
        return
    from voicepilot.core import llm

    with mock.patch.object(llm, "agent_model", lambda: name):
        yield


def model_memory(name: str) -> str:
    """What `ollama ps` reports for the model: total size and how much of it is on the GPU."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=3) as res:
            models = json.load(res).get("models") or []
    except Exception:  # noqa: BLE001
        return "?"
    for m in models:
        if m.get("name") == name or m.get("model") == name:
            size, vram = m.get("size") or 0, m.get("size_vram") or 0
            return f"{size / 1e9:.1f} GB ({vram / 1e9:.1f} GB on GPU)"
    return "not loaded"
