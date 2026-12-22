"""Is what a click was planned on still there?

A click by position is planned on a picture. While the model thinks, a pop-up can open over the target or the page can
move. So right before such a click only the area around the target is compared with a new picture. When it changed, the
target is looked up again by name; the old position is never clicked. Movement elsewhere (a video, a clock) doesn't count.
A screenshot costs about half a second, so a picture that is still new is trusted.
"""

from __future__ import annotations

import logging
import os
import time

from voicepilot.core import config
from voicepilot.perceive import screen

log = logging.getLogger("voicepilot")
NEW_S = 1.5              # younger pictures are trusted: no model was asked in between
AROUND = (0.05, 0.03)    # half the width and height of the area that counts, as a share of the screen
CHANGED = 0.12           # share of that area that must differ


def _area(image, at):
    import numpy as np

    w, h = image.size
    box = (max(0, int((at[0] - AROUND[0]) * w)), max(0, int((at[1] - AROUND[1]) * h)),
           min(w, int((at[0] + AROUND[0]) * w)), min(h, int((at[1] + AROUND[1]) * h)))
    if box[2] - box[0] < 2 or box[3] - box[1] < 2:
        return None
    return np.asarray(image.crop(box).convert("L").resize((96, 48))).astype("int16")


def same_area(before, now, at) -> bool:
    """Does the area around `at` look the same in both pictures?"""
    if before.size != now.size:
        return False
    a, b = _area(before, at), _area(now, at)
    return a is None or b is None or float((abs(a - b) > 18).mean()) < CHANGED


def _picture():
    """The screen as it is now, without reading its text."""
    from PIL import Image

    path = os.path.join(config.RUNTIME_DIR, "rory-fresh.png")
    try:
        screen.save(path)
        with Image.open(path) as img:
            img.load()
            return screen.without_pill(img.convert("RGB"))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def aim(obs, at, look, find):
    """Where to click for a target planned at `at` on `obs`: (the picture that counts, the place), place None = it is gone.
    look() takes a full new look, find(look) gives the target's place on it or None."""
    taken = getattr(obs, "taken", None)
    if not isinstance(taken, float) or time.monotonic() - taken < NEW_S:
        return obs, at
    try:
        if same_area(obs.image, _picture(), at):
            return obs, at
    except (OSError, RuntimeError) as e:  # no quick picture: the click is still checked afterwards
        log.info("fresh: no picture before the click (%s)", e)
        return obs, at
    new = look()
    place = find(new)
    log.info("fresh: the screen changed before the click, target %s", "found again" if place else "gone")
    return new, place
