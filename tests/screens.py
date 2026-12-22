"""The invented tuning apps as a real screen for tests: their picture, and the text on it without a text reader."""
import contextlib
import tempfile
from unittest import mock

from PIL import ImageFont

from voicepilot.bench.sim_apps import SIZE, App  # noqa: F401
from voicepilot.perceive.ocr import Word


def words(app) -> list[Word]:
    big, mid, small = (ImageFont.load_default(n) for n in (44, 32, 26))
    out = []

    def add(text, x, y, font, middle=False):
        w, h = font.getlength(text), font.size
        x -= w / 2 if middle else 0
        out.append(Word(text, 1.0, x / SIZE[0], (y - h / 2) / SIZE[1], (x + w) / SIZE[0], (y + h / 2) / SIZE[1]))
    add(app.name, 60, 64, big)
    for c in app.controls():
        x0, y0, x1, y1 = c["box"]
        y = (y0 + y1) / 2
        if c["kind"] in ("button", "yes", "no") or app.dialog:
            add(c["label"], (x0 + (x1 if app.spec["layout"] == "menu" or app.dialog else min(x1, x0 + 460))) / 2, y, mid, True)
        elif c["label"]:
            add(c["label"], x0 + 24, y, mid)
        if c["kind"] == "slider":
            add(str(app.values[c["label"]]), app._track(c)[1] + 34, y, small)
        if c["kind"] == "choice":
            for option, box in app._options(c):
                add(option, (box[0] + box[2]) / 2, y, small, True)
        if c["kind"] == "field" and app.values[c["label"]]:
            add(app.values[c["label"]], x0 + 630, y, mid)
    return out


@contextlib.contextmanager
def on_screen(app, front=None):
    """Rory's real looking and clicking, on this app."""
    from voicepilot.core import config
    from voicepilot.skills import agent

    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        for patch in (mock.patch.object(config, "RUNTIME_DIR", tmp), mock.patch.object(agent, "devices", app),
                      mock.patch("voicepilot.control.uinput.devices", app), mock.patch.object(agent, "SETTLE_S", 0),
                      mock.patch("voicepilot.perceive.screen.save", lambda p: (app.picture().save(p, "PNG"), p)[1]),
                      mock.patch("voicepilot.perceive.screen.without_pill", lambda image: image),
                      mock.patch("voicepilot.perceive.ocr.available", lambda: True),
                      mock.patch("voicepilot.perceive.ocr.read", lambda image, region=None: words(app)),
                      mock.patch.object(agent, "_windows", lambda: ""), mock.patch.object(agent, "_steam_page", lambda: ""),
                      mock.patch("voicepilot.perceive.controls._tree", lambda window: []),
                      mock.patch("voicepilot.perceive.controls.name_icons", lambda *a, **k: None),
                      mock.patch("voicepilot.integrations.text_focus.text_edit", app.edit),
                      mock.patch("voicepilot.integrations.input_tools.focused_window", front or (lambda: {"cls": app.id})),
                      mock.patch("voicepilot.core.tasks.CancelToken.sleep", lambda t, _s: t.check())):
            stack.enter_context(patch)
        agent._LAST_OCR.clear()
        yield app
