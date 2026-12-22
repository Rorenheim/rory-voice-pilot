"""The picture a click was planned on is checked right before the click."""
import isolate  # noqa: F401 - first: no personal settings, no cloud

import time
import types
import unittest
from unittest import mock

from PIL import Image, ImageDraw

from voicepilot.perceive import fresh
from voicepilot.perceive.controls import Control
from voicepilot.skills import operate

AT = (0.5, 0.5)


def page(button=(600, 340), popup=False, video=0):
    img = Image.new("RGB", (1280, 720), (30, 30, 34))
    d = ImageDraw.Draw(img)
    d.rectangle((40, 40, 400, 240), fill=(video, 255 - video, 90))  # something that always moves
    x, y = button
    d.rectangle((x, y, x + 80, y + 40), fill=(60, 120, 220))
    d.text((x + 10, y + 12), "Follow", fill="white")
    if popup:
        d.rectangle((420, 220, 860, 500), fill=(240, 240, 240))
    return img


def look(img, age=5.0, controls=()):
    return types.SimpleNamespace(image=img, taken=time.monotonic() - age, usable=list(controls), words=[], differs=lambda *_a: True)


class Aim(unittest.TestCase):
    def aim(self, now, age=5.0, found=(0.2, 0.2)):
        with mock.patch.object(fresh, "_picture", return_value=now) as quick:
            _obs, at = fresh.aim(look(page(), age), AT, lambda: look(now, 0), lambda _new: found)
        return at, quick.called

    def test_the_same_screen_is_clicked(self):
        self.assertEqual(self.aim(page()), (AT, True))

    def test_a_video_elsewhere_blocks_nothing(self):
        self.assertEqual(self.aim(page(video=250)), (AT, True))

    def test_a_pop_up_over_the_target_is_not_clicked(self):
        self.assertEqual(self.aim(page(popup=True), found=None), (None, True))

    def test_a_target_that_moved_is_found_again(self):
        self.assertEqual(self.aim(page(button=(600, 440))), ((0.2, 0.2), True))

    def test_a_new_picture_is_trusted(self):
        self.assertEqual(self.aim(page(popup=True), age=0.1), (AT, False))

    def test_without_a_quick_picture_it_still_clicks(self):
        with mock.patch.object(fresh, "_picture", side_effect=RuntimeError("no screenshot")):
            self.assertEqual(fresh.aim(look(page()), AT, None, None)[1], AT)


class Press(unittest.TestCase):
    def press(self, now, controls):
        button = Control("button", "Follow", 0.5, 0.5)
        clicks = []
        with mock.patch.object(fresh, "_picture", return_value=now), \
                mock.patch.object(operate, "_look", side_effect=lambda: look(now, 0, controls)), \
                mock.patch.object(operate, "_wait"), \
                mock.patch.object(operate, "_devices", return_value=types.SimpleNamespace(click=lambda *a, **_k: clicks.append(a))):
            _after, reacted = operate._press(look(page()), button)
        return clicks, reacted

    def test_it_follows_the_button(self):
        clicks, _reacted = self.press(page(button=(600, 440)), [Control("button", "Follow", 0.5, 0.64)])
        self.assertAlmostEqual(clicks[0][1], 0.64)

    def test_it_never_clicks_the_old_place(self):
        self.assertEqual(self.press(page(popup=True), []), ([], False))


if __name__ == "__main__":
    unittest.main()
