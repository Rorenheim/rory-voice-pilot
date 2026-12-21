"""Watches the PC while a benchmark runs: GPU power, heat and memory, and this process's own memory.

Reads only (AMD's files in /sys, no root). It stops the benchmark, with results saved, when memory keeps growing or
the GPU gets too hot. It can't cap the power: that needs root. Power is what the driver reports, an average over a
short moment, so a spike of a few milliseconds is not visible here.
"""

from __future__ import annotations

import glob
import os
import threading
import time

HOT_C = 90          # hotspot; the card's own limit is higher
GREW_VRAM_GB = 1.5  # over what it used once the model was loaded
GREW_RSS_MB = 400


class Stop(RuntimeError):
    """The guard ended the run."""


def _read(path: str) -> int | None:
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def _card() -> str:
    cards = glob.glob("/sys/class/drm/card[0-9]/device")
    best = max(cards, key=lambda c: _read(c + "/mem_info_vram_total") or 0, default="")
    return best if best and _read(best + "/mem_info_vram_total") else ""


def _rss_mb() -> float:
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6


class Guard:
    def __init__(self, card: str | None = None):
        self.card = _card() if card is None else card
        self.hw = next(iter(glob.glob(self.card + "/hwmon/hwmon*")), "") if self.card else ""
        self.watts: list[float] = []
        self.vram: list[float] = []
        self.rss: list[float] = []
        self.hot = 0.0
        self.base: tuple[float, float] | None = None
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._end.set()
        self._thread.join(2)

    def _watch(self) -> None:
        while not self._end.wait(0.05):
            w = _read(self.hw + "/power1_average") or _read(self.hw + "/power1_input")
            if w:
                self.watts.append(w / 1e6)
            self.hot = max(self.hot, (_read(self.hw + "/temp2_input") or 0) / 1000)

    def check(self) -> None:
        """After each task: note the memory, and stop when it grows without end."""
        vram, rss = (_read(self.card + "/mem_info_vram_used") or 0) / 1e9, _rss_mb()
        self.vram.append(vram)
        self.rss.append(rss)
        if self.base is None:
            self.base = (vram, rss)
        if vram - self.base[0] > GREW_VRAM_GB:
            raise Stop(f"GPU memory grew from {self.base[0]:.1f} to {vram:.1f} GB")
        if rss - self.base[1] > GREW_RSS_MB:
            raise Stop(f"the benchmark's own memory grew from {self.base[1]:.0f} to {rss:.0f} MB")
        now = (_read(self.hw + "/temp2_input") or 0) / 1000
        if now > HOT_C:
            raise Stop(f"the GPU is at {now:.0f} °C")

    def summary(self) -> dict:
        w = sorted(self.watts)
        out = {"rss_mb": [round(x) for x in (self.rss[0], max(self.rss), self.rss[-1])] if self.rss else []}
        if w:
            out["gpu_watts"] = {"median": round(w[len(w) // 2]), "p95": round(w[int(len(w) * .95)]), "max": round(w[-1])}
            out["hotspot_c"] = round(self.hot)
        if self.card and self.vram:
            out["vram_gb"] = [round(x, 2) for x in (self.vram[0], max(self.vram), self.vram[-1])]
        return out
