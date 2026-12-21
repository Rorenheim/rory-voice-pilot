"""Why is it slow? Two seconds of readings, then fixed rules name the likely cause. Nothing is closed or changed.

The rules live here and not in the model: a small model invents causes. FPS is not read: Gamescope writes it to a
pipe that serves one reader once, so looking would take it away from any other tool for the rest of the session.
"""

from __future__ import annotations

import os
import time

from voicepilot.agent.tools import tool
from voicepilot.core import hardware, sensors

SAMPLE_S = 2.0
GPU_HOT_BELOW_LIMIT = 8   # degrees below the card's own critical temperature
CPU_HOT = 95              # Ryzen and Core parts slow down around here; X3D parts earlier
CPU_HOT_X3D = 88
_MINE = ("voicepilot", "voice-pilot")


def _game_pids() -> tuple[str, set[int]]:
    """The running game's name and every process it started."""
    from voicepilot.skills import games

    found = games.running()
    if not found:
        return "", set()
    children: dict[int, list[int]] = {}
    for pid, (ppid, _cmd) in games._procs().items():
        children.setdefault(ppid, []).append(pid)
    tree, stack = set(), [g["pid"] for g in found]
    while stack:
        pid = stack.pop()
        if pid not in tree:
            tree.add(pid)
            stack.extend(children.get(pid, []))
    return found[0]["name"], tree


def _cpu_temp(psutil) -> float | None:
    try:
        temps = psutil.sensors_temperatures()
    except (AttributeError, OSError):
        return None
    for chip in ("k10temp", "zenpower", "coretemp"):
        if temps.get(chip):
            return max(t.current for t in temps[chip])
    return None


def _cpu_limit() -> int:
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            return CPU_HOT_X3D if "X3D" in f.read(4000) else CPU_HOT
    except OSError:
        return CPU_HOT


def sample(seconds: float = SAMPLE_S) -> dict:
    """The readings the rules need. A value that can't be read is None, never a guess."""
    import psutil

    card = sensors.card()
    hw = sensors.hwmon(card)
    game, game_pids = _game_pids()
    procs = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except psutil.Error:
            continue
    psutil.cpu_percent(None, percpu=True)
    busy, end = [], time.monotonic() + seconds
    while time.monotonic() < end:
        value = sensors.read(card + "/gpu_busy_percent") if card else None
        if value is not None:
            busy.append(value)
        time.sleep(0.1)
    cores = psutil.cpu_percent(None, percpu=True)
    apps: dict[str, float] = {}
    for p in procs:
        try:
            used = p.cpu_percent(None) / len(cores)
            line = " ".join(p.info["cmdline"] or [])
        except psutil.Error:
            continue
        # no command line: a kernel thread
        if p.info["pid"] in game_pids or p.info["pid"] == os.getpid() or not line or any(m in line for m in _MINE):
            continue
        apps[p.info["name"]] = apps.get(p.info["name"], 0) + used
    top = max(apps.items(), key=lambda x: x[1], default=("", 0.0))
    total, used = (sensors.read(f"{card}/mem_info_vram_{k}") if card else None for k in ("total", "used"))
    mem = psutil.virtual_memory()
    junction, limit = (sensors.read(f"{hw}/temp2_{k}") if hw else None for k in ("input", "crit"))
    cpu_c = _cpu_temp(psutil)
    return {"game": game, "gpu_percent": round(sum(busy) / len(busy)) if busy else None,
            "gpu_c": round(junction / 1000) if junction else None, "gpu_limit_c": round(limit / 1000) if limit else None,
            "vram_used_gb": round(used / 1e9, 1) if used is not None else None,
            "vram_gb": round(total / 1e9, 1) if total else None,
            "models_gb": round(hardware.held_gb(), 1),
            "cpu_percent": round(sum(cores) / len(cores)), "busiest_core_percent": round(max(cores)),
            "cpu_c": round(cpu_c) if cpu_c else None, "cpu_limit_c": _cpu_limit(),
            "memory_free_gb": round(mem.available / 1e9, 1), "memory_gb": round(mem.total / 1e9, 1),
            "busiest_program": {"name": top[0], "cpu_percent": round(top[1])} if top[1] >= 1 else None}


def causes(s: dict) -> list[str]:
    """What the readings point to, most serious first. Empty: nothing stands out."""
    out = []
    if s["memory_gb"] and s["memory_free_gb"] / s["memory_gb"] < 0.08:
        out.append(f"Memory is almost full: only {s['memory_free_gb']:g} of {s['memory_gb']:g} GB is free. "
                   "Closing a big program helps most.")
    if s["gpu_c"] and s["gpu_c"] >= (s["gpu_limit_c"] or 110) - GPU_HOT_BELOW_LIMIT:
        out.append(f"The graphics card is very hot, {s['gpu_c']} degrees, so it slows itself down. Check fans and dust.")
    if s["cpu_c"] and s["cpu_c"] >= s["cpu_limit_c"]:
        out.append(f"The processor is very hot, {s['cpu_c']} degrees, so it slows itself down. Check its cooling.")
    if s["vram_gb"] and s["vram_used_gb"] is not None and s["vram_used_gb"] / s["vram_gb"] >= 0.95:
        mine = f" My own models use {s['models_gb']:g} GB of it." if s["models_gb"] >= 1 else ""
        out.append(f"The graphics card's memory is full: {s['vram_used_gb']:g} of {s['vram_gb']:g} GB.{mine} "
                   "Lower texture quality helps.")
    other = s["busiest_program"]
    if other and other["cpu_percent"] >= 20:
        out.append(f"{other['name']} is busy in the background and takes {other['cpu_percent']} percent of the processor.")
    gpu = s["gpu_percent"]
    if gpu is not None and gpu >= 95:
        out.append("The graphics card is at its limit" + (", which is normal in a demanding game. A lower resolution, "
                   "FSR or lower graphics settings give more frames." if s["game"] else f", at {gpu} percent."))
    elif s["game"] and (s["busiest_core_percent"] >= 95 or s["cpu_percent"] >= 90) and (gpu is None or gpu < 85):
        out.append("The processor is the limit, not the graphics card. A lower resolution won't help; fewer characters, "
                   "shadows or a lower view distance can.")
    return out


@tool("performance_check", "system", "Why a game or the PC is slow: load, heat, memory and busy programs, with the likely cause.")
def check() -> dict:
    try:
        s = sample()
    except ImportError:
        return {"ok": False, "unsupported": True, "reason": "the Python package psutil is not installed"}
    found = causes(s)
    if found:
        message = " ".join(found[:2])
    else:
        load = [f"the processor is at {s['cpu_percent']} percent"]
        load += [f"the graphics card at {s['gpu_percent']} percent"] if s["gpu_percent"] is not None else []
        message = f"Nothing stands out: {' and '.join(load)}, and heat and memory look fine."
        if s["gpu_percent"] is None:
            message = f"Nothing stands out, but I can't read this graphics card: {load[0]}, and memory looks fine."
    return {"ok": True, "message": message, "causes": found, "readings": s, "fps": "not readable"}
