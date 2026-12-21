"""The graphics card's own readings, from AMD's files in /sys. Reads only, no root; None or "" when there are none."""

from __future__ import annotations

import glob


def read(path: str) -> int | None:
    try:
        with open(path) as f:
            return int(f.read())
    except (OSError, ValueError):
        return None


def card() -> str:
    """The folder of the card with the most memory ("" when no card reports any)."""
    cards = glob.glob("/sys/class/drm/card[0-9]/device")
    best = max(cards, key=lambda c: read(c + "/mem_info_vram_total") or 0, default="")
    return best if best and read(best + "/mem_info_vram_total") else ""


def hwmon(folder: str) -> str:
    return next(iter(glob.glob(folder + "/hwmon/hwmon*")), "") if folder else ""
