"""Scenario benchmarks for the v3 engine (dry runs: nothing on the machine changes)."""

from __future__ import annotations

import json
import urllib.request
from contextlib import contextmanager
from unittest import mock


def _other_heavy_jobs() -> list[str]:
    """Other benchmarks, model servers' CPU hogs, or a busy CPU: running on top of them has powered the PC off."""
    import os
    import subprocess

    mine = {os.getpid(), os.getppid()}
    found = []
    out = subprocess.run(["ps", "-eo", "pid=,pcpu=,args="], capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or int(parts[0]) in mine:
            continue
        pid, cpu, args = int(parts[0]), float(parts[1]), parts[2]
        if "voicepilot.bench" in args and "python" in args and "timeout" not in args:
            found.append(f"another benchmark (pid {pid}): {args[:60]}")
        elif cpu > 300:
            found.append(f"{args.split()[0].rsplit('/', 1)[-1]} (pid {pid}) at {cpu:.0f}% CPU")
    load = os.getloadavg()[0]
    if load > 0.6 * (os.cpu_count() or 8):
        found.append(f"CPU load {load:.1f}")
    return found


def wait_for_quiet_machine(max_wait_s: float = 1200) -> None:
    """Benchmarks load the GPU for minutes: never start one while another heavy job runs."""
    import os
    import sys
    import time

    if os.environ.get("VP_BENCH_FORCE") == "1":
        return
    deadline = time.monotonic() + max_wait_s
    while True:
        busy = _other_heavy_jobs()
        if not busy:
            return
        if time.monotonic() > deadline:
            sys.exit("benchmark not started: the PC is busy with " + "; ".join(busy))
        print("waiting for the PC to be idle: " + "; ".join(busy), file=sys.stderr, flush=True)
        time.sleep(30)


@contextmanager
def using_model(name: str | None):
    """Run the agent on another Ollama model for the length of a benchmark (after the PC is idle)."""
    wait_for_quiet_machine()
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
