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
            make_room(args[0]["model"])
            self.wait()
            return fn(*args, **kwargs)
        return paced


BIG_GB = 5.0            # a model file above this is big: only one of those is loaded at a time
TOGETHER_GB = 12.0      # and all loaded models together stay below this


def _ollama(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(f"http://127.0.0.1:11434/api/{path}", data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as res:
        return json.load(res)


def _too_much(model: str, loaded: list[str], sizes: dict[str, float]) -> list[str]:
    """Which loaded models have to leave before this one is used. A model of unknown size counts as big."""
    def size(name: str) -> float:
        return sizes.get(name, BIG_GB + 1)

    others = [m for m in loaded if m != model]
    leave = [m for m in others if size(model) > BIG_GB and size(m) > BIG_GB]
    stay = sorted((m for m in others if m not in leave), key=size)
    while stay and size(model) + sum(map(size, stay)) > TOGETHER_GB:
        leave.append(stay.pop())
    return leave


def make_room(model: str, patience_s: float = 30) -> None:
    """Call before every model call of a benchmark. Two big models at once filled the graphics memory on 2026-12-22
    and took the desktop down. If a model does not leave, the benchmark ends instead of loading the next one."""
    import time

    model = model if ":" in model else model + ":latest"
    names = lambda: [m["name"] for m in _ollama("ps").get("models") or []]  # noqa: E731
    loaded = names()
    if not [m for m in loaded if m != model]:
        return
    leave = _too_much(model, loaded, {m["name"]: m["size"] / 1e9 for m in _ollama("tags").get("models") or []})
    for name in leave:
        _ollama("generate", {"model": name, "keep_alive": 0})
    end = time.monotonic() + patience_s
    while left := set(leave) & set(names()):
        if time.monotonic() > end:
            raise SystemExit(f"{', '.join(sorted(left))} doesn't leave the graphics memory: benchmark stopped before loading {model}")
        time.sleep(0.5)


@contextmanager
def using_model(name: str | None, in_cloud: str = ""):
    """Run the agent on another Ollama model for the length of a benchmark (after the PC is idle), paced.
    in_cloud: a cloud provider instead, on the user's own account; only when somebody asked for exactly that."""
    from voicepilot import cloud
    from voicepilot.core import llm

    wait_for_quiet_machine()
    pace = Pace()
    patches = [mock.patch.object(llm, "_post", pace.wrap(llm._post)),
               mock.patch.object(cloud, "provider", lambda: in_cloud)]  # never the user's cloud account just because it is set up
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
