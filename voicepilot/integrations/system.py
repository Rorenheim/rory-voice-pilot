"""Read-only Linux system tools: journal, processes, hardware summary."""

from __future__ import annotations

import re
import subprocess

from voicepilot.agent.tools import tool

_UNITS = {"pipewire", "wireplumber", "pipewire-pulse", "steam", "gamescope", "plasma-kwin_wayland", "voice-pilot"}


@tool("system_journal", "system", "Recent log lines of a user service. unit = pipewire, wireplumber, pipewire-pulse, "
      "gamescope or voice-pilot; minutes = how far back (default 30); grep = optional filter word.",
      {"unit": {"type": "string"}, "minutes": {"type": "integer"}, "grep": {"type": "string"}}, ["unit"])
def journal(unit: str, minutes: int = 30, grep: str = "") -> dict:
    unit = unit.strip().removesuffix(".service")
    if unit not in _UNITS:
        return {"ok": False, "error": f"unit must be one of {sorted(_UNITS)}"}
    out = subprocess.run(["journalctl", "--user", "-u", unit, "--since", f"-{max(1, min(int(minutes), 1440))}min",
                          "--no-pager", "-o", "short-iso", "-n", "400"], capture_output=True, text=True, timeout=10)
    lines = out.stdout.splitlines()
    if grep:
        lines = [l for l in lines if grep.lower() in l.lower()]
    important = [l for l in lines if re.search(r"(error|fail|warn|not available|unavailable|no such|timeout)", l, re.I)]
    return {"ok": True, "lines": len(lines), "problems": important[-15:], "last": lines[-10:]}


@tool("system_processes", "system", "Running processes whose name or command line contains name.",
      {"name": {"type": "string"}}, ["name"])
def processes(name: str) -> dict:
    out = subprocess.run(["pgrep", "-af", name], capture_output=True, text=True, timeout=5)
    rows = [l[:200] for l in out.stdout.splitlines() if "pgrep" not in l][:15]
    return {"ok": True, "count": len(rows), "processes": rows}


def now() -> dict:
    """What changes from minute to minute, read live: disk space, memory, uptime."""
    import os
    import shutil
    import time

    from voicepilot.integrations import steam

    gb = 1e9
    disks, seen = [], set()
    for path in ["/", os.path.expanduser("~"), *steam.libraries()]:
        try:
            device, use = os.stat(path).st_dev, shutil.disk_usage(path)
        except OSError:
            continue
        if (use.total, use.free) in seen or device in seen:  # btrfs: / and /home are one disk
            continue
        seen |= {device, (use.total, use.free)}
        disks.append({"path": path, "free_gb": round(use.free / gb), "size_gb": round(use.total / gb)})
    out = {"disks": disks}
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            mem = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in f)}
        out["memory"] = {"free_gb": round(mem["MemAvailable"] * 1024 / gb), "size_gb": round(mem["MemTotal"] * 1024 / gb)}
        out["uptime_hours"] = round(time.clock_gettime(time.CLOCK_BOOTTIME) / 3600, 1)
    except (OSError, KeyError, ValueError):
        pass
    return out


@tool("system_facts", "system", "What the assistant knows about this machine (from the last 'Initialize my system').")
def facts() -> dict:
    from voicepilot.agent import store

    return {"ok": True, "facts": {r["key"]: store.loads(r["value"], r["value"])
                                  for r in store.rows("SELECT key, value FROM environment_facts")}}
