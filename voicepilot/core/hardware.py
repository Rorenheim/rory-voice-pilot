"""The graphics memory Rory may use. Models are chosen by what is free, so a game never loses its memory."""

from __future__ import annotations

import glob
import json
import subprocess
import time
import urllib.request

from voicepilot.core import config

GB = 1024 ** 3
# About what a model takes with Rory's 8k context, in GB; for a model not listed, its file size and a bit.
NEEDS = {"qwen3.5:4b": 4.5, "qwen3.5:9b": 8.0}
SPARE_IN_GAME = 1.5   # GB left free for the running game on top of the model
_cache: dict = {"at": 0.0, "value": (0.0, 0.0)}


def vram() -> tuple[float, float]:
    """(total, free) GB of the biggest graphics card; (0, 0) when there is none Rory can read."""
    if time.monotonic() - _cache["at"] < 5 and _cache["at"]:
        return _cache["value"]
    cards = []
    for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):  # AMD, and Intel's newer driver
        try:
            with open(path) as total, open(path.replace("_total", "_used")) as used:
                size = int(total.read())
                cards.append((size / GB, (size - int(used.read())) / GB))
        except (OSError, ValueError):
            continue
    if not cards:
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=4).stdout
            cards = [tuple(int(x) * 1048576 / GB for x in line.split(",")) for line in out.splitlines() if "," in line]
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    _cache.update(at=time.monotonic(), value=max(cards, default=(0.0, 0.0)))
    return _cache["value"]


def _models() -> list[dict]:
    try:
        with urllib.request.urlopen(config.load()["ollama_url"].rstrip("/") + "/api/ps", timeout=1.5) as res:
            return json.load(res).get("models") or []
    except Exception:  # noqa: BLE001 - not running: nothing is loaded
        return []


def held_gb() -> float:
    """Graphics memory Ollama's models hold now."""
    return sum(m.get("size_vram") or 0 for m in _models()) / 1e9


def loaded() -> dict[str, float]:
    """Models Ollama holds now -> share of each on the graphics card (0 to 1)."""
    return {str(m.get("name")): (m.get("size_vram") or 0) / max(1, m.get("size") or 1) for m in _models()}


def fits(model: str, in_game: bool = False) -> bool:
    """Whether the model can run on the graphics card now without pushing something else out."""
    if loaded().get(model, 0) > 0.9:
        return True
    total, free = vram()
    if not total:
        return True   # can't tell: let Ollama decide, as it always did
    return free >= NEEDS.get(model, 8.0) + (SPARE_IN_GAME if in_game else 0)


def recommended() -> dict:
    """Models for this PC. agent_model_desktop is used while no game runs; "" = agent_model everywhere.
    On the simulated PC the 9B gets a little more right and the 4B is more than twice as fast (docs/benchmarks.md)."""
    total, _free = vram()
    return {"agent_model": "qwen3.5:4b", "llm_model": "qwen3.5:4b", "vision_model": "qwen3.5:4b",
            "agent_model_desktop": "qwen3.5:9b" if total >= 10 else ""}
