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
        if "voicepilot.bench" in args and "python" in args.split()[0]:  # not the shell around this one
            found.append(f"another benchmark (pid {pid}): {args[:60]}")
        elif cpu > 300:
            found.append(f"{args.split()[0].rsplit('/', 1)[-1]} (pid {pid}) at {cpu:.0f}% CPU")
    try:
        from voicepilot.skills import games

        found += [f"a running game ({g['name']})" for g in games.running()]
    except Exception:  # noqa: BLE001
        pass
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


class Pace:
    """Keeps benchmark model calls from hammering the GPU: a gap before every call, and a longer rest after a
    stretch of work. Back-to-back short calls swing the GPU between idle and full power many times a second,
    and this PC has lost power during exactly that. VP_BENCH_GAP / VP_BENCH_REST change the seconds."""

    def __init__(self, gap: float | None = None, rest: float | None = None, every: int = 40):
        import os

        self.gap = float(os.environ.get("VP_BENCH_GAP", 0.8)) if gap is None else gap
        self.rest = float(os.environ.get("VP_BENCH_REST", 8)) if rest is None else rest
        self.every, self.calls, self.slept = every, 0, 0.0

    def wait(self) -> None:
        import time

        pause = self.gap + (self.rest if self.calls and self.calls % self.every == 0 else 0)
        self.calls += 1
        self.slept += pause
        time.sleep(pause)

    def wrap(self, fn):
        def paced(*args, **kwargs):
            self.wait()
            return fn(*args, **kwargs)
        return paced


@contextmanager
def using_model(name: str | None):
    """Run the agent on another Ollama model for the length of a benchmark (after the PC is idle), paced."""
    from voicepilot import cloud
    from voicepilot.agent import model
    from voicepilot.core import llm

    wait_for_quiet_machine()
    pace = Pace()
    patches = [mock.patch.object(model, "_post", pace.wrap(model._post)),
               mock.patch.object(llm, "_stream", pace.wrap(llm._stream)),
               mock.patch.object(cloud, "provider", lambda: "")]  # never the user's cloud account, whatever is set
    if name:
        patches.append(mock.patch.object(llm, "agent_model", lambda: name))
    for p in patches:
        p.start()
    try:
        yield pace
    finally:
        for p in reversed(patches):
            p.stop()
        if name:
            llm.unload(name)  # nothing stays in GPU memory after a benchmark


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
