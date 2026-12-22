"""What can be used on the screen, as a list of real controls: "Dark mode, switch, on" or "Bass, slider, 50".

The model never points at pixels. It names one of these controls and the state it should have; skills/operate.py does the
clicking and reads the state again afterwards. Two sources:

  the accessibility tree   names, roles and states straight from the app (KDE desktop, through kwin-mcp)
  the picture              for Game Mode, games and apps without a tree: each text is paired with the switch, tick box,
                           slider or row of options drawn in the same row

Shapes are found by geometry only (a pill with a knob at one end, a thin line with a knob on it), never by colour names,
positions or an app's look.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger("voicepilot")

ACTED = ("switch", "slider", "choice", "field")   # these have a state; everything else is only pressed


@dataclass
class Control:
    kind: str                       # switch | slider | choice | field | button | tab | item | icon | text
    name: str
    x: float                        # where to press, 0..1 of the screen
    y: float
    state: object = None            # True/False, 0..100, the chosen option, the text; None = could not be read
    options: list = field(default_factory=list)      # choice: (name, x, y)
    track: tuple = ()               # slider: x where it starts, x where it ends
    box: tuple = ()                 # x0, y0, x1, y1
    source: str = "picture"

    def line(self) -> str:
        """How the model reads it."""
        if self.kind == "switch":
            return f"{self.name} (switch, {'on' if self.state else 'off' if self.state is not None else 'state unknown'})"
        if self.kind == "slider":
            return f"{self.name} (slider, {self.state if self.state is not None else '?'} of 100)"
        if self.kind == "choice":
            return f"{self.name} (one of: {', '.join(o[0] for o in self.options)}; now {self.state or 'unknown'})"
        if self.kind == "field":
            return f"{self.name} (text field{f', has: {self.state}' if self.state else ''})"
        return self.name if self.kind in ("item", "text") else f"{self.name} ({self.kind})"


def norm(text: str) -> str:
    return re.sub(r"[^\w]+", " ", str(text or "").lower()).strip()


# ---- the picture -----------------------------------------------------------------------------------------------
def _pixels(image):
    import numpy as np

    return np.asarray(image.convert("RGB")).astype("int16")


def _parts(pixels, x0: int, y0: int, x1: int, y1: int, least: int = 26):
    """Connected shapes that stand out from the background of this strip: (x, y, w, h, area, mask)."""
    import cv2
    import numpy as np

    strip = pixels[y0:y1, x0:x1]
    if strip.size == 0:
        return []
    flat = strip.reshape(-1, 3) // 8
    codes, counts = np.unique(flat[:, 0] * 1024 + flat[:, 1] * 32 + flat[:, 2], return_counts=True)
    top = int(codes[counts.argmax()])
    back = np.array([top // 1024, top // 32 % 32, top % 32]) * 8 + 4
    mask = (np.abs(strip - back).max(axis=2) > least).astype("uint8")
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return [(x0 + int(s[0]), y0 + int(s[1]), int(s[2]), int(s[3]), int(s[4]), labels[s[1]:s[1] + s[3], s[0]:s[0] + s[2]] == i)
            for i, s in enumerate(stats[1:], 1)]


def _knob(pixels, x: int, y: int, w: int, h: int):
    """Inside a pill: where the knob sits, 0 (left) .. 1 (right); None if there is no single round thing in it."""
    import cv2
    import numpy as np

    inner = pixels[y + 1:y + h - 1, x + 1:x + w - 1]
    if inner.size == 0:
        return None
    body = np.median(np.concatenate([inner[:, i] for i in (w // 2 - 2, w // 2 - 1, w // 2)]), axis=0)
    mask = (np.abs(inner - body).max(axis=2) > 30).astype("uint8")
    yy, xx = np.mgrid[0:inner.shape[0], 0:inner.shape[1]]          # the corners outside the pill are not part of it
    r = h / 2 - 1
    ends = np.where(xx < r, r - xx, np.where(xx > inner.shape[1] - r, xx - (inner.shape[1] - r), 0))
    mask[(ends ** 2 + (yy - r) ** 2) > (r - 1) ** 2] = 0
    n, _labels, stats, centres = cv2.connectedComponentsWithStats(mask, connectivity=4)
    found = [(s, c) for s, c in zip(stats[1:], centres[1:]) if s[4] > 0.12 * h * h]
    if len(found) != 1:
        return None
    s, c = found[0]
    if not 0.6 < s[2] / max(1, s[3]) < 1.6 or s[3] < 0.35 * h:
        return None
    return float(c[0]) / inner.shape[1]


def _switch(pixels, part, height: int):
    x, y, w, h, area, _mask = part
    if not (1.4 <= w / max(1, h) <= 2.8 and 0.012 * height <= h <= 0.075 * height and area > 0.45 * w * h):
        return None
    at = _knob(pixels, x, y, w, h)
    if at is None or 0.42 < at < 0.58:
        return None
    return at > 0.5


def _slider(part, width: int, height: int):
    """(value 0..100, x of the start, x of the end) of a thin line with a knob on it."""
    import numpy as np

    x, y, w, h, _area, mask = part
    if w < 0.05 * width or not 0.006 * height <= h <= 0.06 * height or w < 5 * h:
        return None
    tall = mask.sum(axis=0)
    line = float(np.median(tall))
    if line > 0.6 * h or line < 1:
        return None
    knob = np.flatnonzero(tall > line + 0.5 * (h - line))
    if not len(knob) or knob[-1] - knob[0] > 2.5 * h:
        return None
    r = (knob[-1] - knob[0]) / 2
    at = (knob[0] + knob[-1]) / 2
    start = 0 if knob[0] > 0.3 * h else r                       # with the knob at an end, the line starts under its middle
    end = w - 1 if knob[-1] < w - 1 - 0.3 * h else w - 1 - r
    return max(0, min(100, round(100 * (at - start) / max(1, end - start)))), float(x + start), float(x + end)


def _tick(pixels, part, height: int):
    """A tick box next to a label: a small square, filled or with something in it when it is on."""
    import numpy as np

    x, y, w, h, area, _mask = part
    if not (0.8 <= w / max(1, h) <= 1.25 and 0.012 * height <= h <= 0.045 * height):
        return None
    edge = pixels[[y + 1, y + h - 2], x + w // 4:x + 3 * w // 4].reshape(-1, 3)
    if np.abs(edge - np.median(edge, axis=0)).max(axis=1).mean() > 24:      # a letter or a drawing, not a box
        return None
    side = pixels[y + h // 4:y + 3 * h // 4, [x + 1, x + w - 2]].reshape(-1, 3)
    if np.abs(side - np.median(edge, axis=0)).max(axis=1).mean() > 40:
        return None
    inner = pixels[y + h // 5:y + h - h // 5, x + w // 5:x + w - w // 5].reshape(-1, 3)
    return bool(np.abs(inner - np.median(inner, axis=0)).max(axis=1).mean() > 9) or area > 0.8 * w * h


def _behind(pixels, word, width: int, height: int):
    """The colour a text stands on."""
    import numpy as np

    x0, x1 = int(word.x0 * width) - 5, int(word.x1 * width) + 5
    y0, y1 = int(word.y0 * height), int(word.y1 * height)
    cols = [c for c in (x0, x0 + 1, x1, x1 - 1) if 0 <= c < width]
    return np.median(pixels[y0:max(y0 + 1, y1), cols].reshape(-1, 3), axis=0)


def _picked(pixels, words, width: int, height: int):
    """Which of a row of options is highlighted: the one that stands on another colour than the rest."""
    import numpy as np

    behind = [_behind(pixels, w, width, height) for w in words]
    if len(words) > 2:
        usual = np.median(np.array(behind), axis=0)
        far = [float(np.abs(b - usual).max()) for b in behind]
    else:                                                  # with two there is no majority: the highlight is the colourful one
        far = [float(b.max() - b.min()) for b in behind]
    order = sorted(range(len(words)), key=lambda i: -far[i])
    return order[0] if far[order[0]] > far[order[1]] + 18 else None


def _rows(words):
    """Texts on one line, left to right."""
    rows: list[list] = []
    for w in sorted(words, key=lambda w: w.cy):
        row = next((r for r in rows if abs(r[0].cy - w.cy) < 0.6 * max(w.y1 - w.y0, r[0].y1 - r[0].y0)), None)
        (row.append(w) if row is not None else rows.append([w]))
    return [sorted(r, key=lambda w: w.x0) for r in rows]


def from_picture(image, words) -> list[Control]:
    try:
        import cv2  # noqa: F401 - comes with the text reader
    except ImportError:
        return [Control("item", w.text, w.cx, w.cy, box=(w.x0, w.y0, w.x1, w.y1)) for w in words]
    pixels = _pixels(image)
    height, width = pixels.shape[:2]
    out: list[Control] = []
    for row in _rows(words):
        out += _row(pixels, row, width, height)
    for c in [c for c in out if c.kind in ("switch", "slider")]:   # one drawing belongs to one text: the one level with it
        def off(o):
            return abs((o.box[1] + o.box[3]) / 2 - o.y) + 0.1 * abs(o.x - o.box[2])
        rival = min((o for o in out if o.kind == c.kind and abs(o.x - c.x) < 0.01 and abs(o.y - c.y) < 0.02), key=off)
        if rival is not c:
            c.kind, c.state, c.track = "item", None, ()
            c.x, c.y = (c.box[0] + c.box[2]) / 2, (c.box[1] + c.box[3]) / 2
    out += _icons(pixels, words, out, width, height)
    return out


def _row(pixels, row, width: int, height: int) -> list[Control]:
    out: list[Control] = []
    tall = max(w.y1 - w.y0 for w in row)
    y0 = max(0, int((min(w.y0 for w in row) - 0.55 * tall) * height))
    y1 = min(height, int((max(w.y1 for w in row) + 0.55 * tall) * height))
    used: set[int] = set()
    n = 0
    while n < len(row):
        label = row[n]
        after = row[n + 1] if n + 1 < len(row) else None
        x0 = min(width - 1, int(label.x1 * width) + 3)
        x1 = int(after.x0 * width) - 3 if after is not None else width
        found = None
        parts = _parts(pixels, x0, y0, x1, y1) if x1 - x0 > 12 else []
        for part in sorted(parts, key=lambda p: p[0]):
            if part[0] <= x0 or part[0] + part[2] >= x1 < width:       # cut off by the strip: part of something bigger
                continue
            on = _switch(pixels, part, height)
            line = _slider(part, width, height) if on is None else None
            if on is not None:
                found = Control("switch", label.text, (part[0] + part[2] / 2) / width, (part[1] + part[3] / 2) / height, on)
            elif line is not None:
                found = Control("slider", label.text, (part[0] + part[2] / 2) / width, (part[1] + part[3] / 2) / height, line[0],
                                track=(line[1] / width, line[2] / width))
                if after is not None and re.fullmatch(r"\d{1,3}\s?%?", after.text.strip()):
                    used.add(n + 1)                       # its value, written next to it
            if found:
                break
        if found is None:                                  # tick boxes stand right before or after their text
            h = label.y1 - label.y0
            left = _parts(pixels, max(0, int((label.x0 - 3 * h * height / width) * width)), y0, max(1, int(label.x0 * width) - 2), y1)
            near = [p for p in parts if p[0] < x0 + 3 * h * height]
            edges = {max(0, int((label.x0 - 3 * h * height / width) * width)), max(1, int(label.x0 * width) - 2)}
            for part in left[::-1] + near:
                cut = part[0] in edges or part[0] + part[2] in edges or part[1] <= y0 or part[1] + part[3] >= y1
                on = None if cut else _tick(pixels, part, height)
                if on is not None:
                    found = Control("switch", label.text, (part[0] + part[2] / 2) / width, (part[1] + part[3] / 2) / height, on)
                    break
        if found is not None:
            found.box = (label.x0, label.y0, label.x1, label.y1)
            out.append(found)
            used.add(n)
        n += 1
    rest = [w for i, w in enumerate(row) if i not in used]
    picked = _options(pixels, rest, width, height)
    if picked is not None:
        out.append(picked)
        rest = [w for w in rest if w.text != picked.name and all(w.cx != o[1] for o in picked.options)]
    out += [Control("item", w.text, w.cx, w.cy, box=(w.x0, w.y0, w.x1, w.y1)) for w in rest]
    return out


def _options(pixels, row, width: int, height: int):
    """ "Quality   480p  [720p]  1080p": a label, then short options of which one is highlighted."""
    if len(row) < 3:
        return None
    gaps = [b.x0 - a.x1 for a, b in zip(row, row[1:])]
    cut = max(range(len(gaps)), key=lambda i: gaps[i])      # the label stands apart from its options
    label, options, inner = row[cut], row[cut + 1:], gaps[cut + 1:]
    if len(options) < 2 or gaps[cut] < 1.6 * max(inner) or any(len(w.text) > 24 for w in options):
        return None                                         # evenly spread words are tabs
    at = _picked(pixels, options, width, height)
    if at is None:
        return None
    return Control("choice", label.text, options[at].cx, options[at].cy, options[at].text,
                   options=[(w.text, w.cx, w.cy) for w in options], box=(label.x0, label.y0, label.x1, label.y1))


def _icons(pixels, words, controls, width: int, height: int) -> list[Control]:
    """Small drawings without a text, along the edges where apps keep them."""
    out = []
    bands = [(0, 0, width, int(0.12 * height)), (0, int(0.9 * height), width, height), (0, 0, int(0.06 * width), height)]
    for band in bands:
        for x, y, w, h, area, _mask in _parts(pixels, *band):
            if not (0.018 * height <= max(w, h) <= 0.08 * height and 0.4 <= w / max(1, h) <= 2.5 and area > 0.1 * w * h):
                continue
            cx, cy = (x + w / 2) / width, (y + h / 2) / height
            if any(t.x0 - 0.008 <= cx <= t.x1 + 0.008 and t.y0 - 0.012 <= cy <= t.y1 + 0.012 for t in words):
                continue
            if any(abs(cx - o.x) < 0.012 and abs(cy - o.y) < 0.02 for o in out + controls):
                continue
            out.append(Control("icon", "", cx, cy, box=(x / width, y / height, (x + w) / width, (y + h) / height)))
    return out[:8]


ICONS = ["search", "settings", "add", "notifications", "sound", "menu", "close", "back", "home", "person", "favourites", "delete",
         "share", "download", "play", "something else"]
_KNOWN_ICONS: dict = {}


def name_icons(image, controls: list[Control], ask: bool = True) -> None:
    """Ask the vision model what each unnamed icon is, enlarged and one at a time; each drawing is asked about once.
    ask=False only names the ones it knows already."""
    import base64
    import hashlib
    import io

    from voicepilot.core import llm

    schema = {"type": "object", "properties": {"icon": {"type": "string", "enum": ICONS}}, "required": ["icon"]}
    for c in controls:
        if c.kind != "icon" or c.name:
            continue
        x0, y0, x1, y1 = c.box
        pad = 0.25 * (y1 - y0) * image.height
        crop = image.crop((max(0, int(x0 * image.width - pad)), max(0, int(y0 * image.height - pad)),
                           int(x1 * image.width + pad), int(y1 * image.height + pad))).resize((224, 224))
        key = hashlib.sha1(crop.resize((24, 24)).convert("L").tobytes()).hexdigest()
        if key not in _KNOWN_ICONS and not ask:
            continue
        if key not in _KNOWN_ICONS:
            buffer = io.BytesIO()
            crop.save(buffer, "PNG")
            try:
                data = llm.json_call([{"role": "system", "content": "The picture is one icon from an app. Say what it stands for."},
                                      {"role": "user", "content": "Which icon is this?", "images": [base64.b64encode(buffer.getvalue()).decode()]}],
                                     schema, 20, role="small")
            except Exception as error:  # noqa: BLE001 - an unnamed icon is only one path less
                if type(error).__name__ == "Cancelled":
                    raise
                log.warning("controls: an icon could not be named: %s", error)
                return
            _KNOWN_ICONS[key] = str((data or {}).get("icon") or "something else")
        c.name = _KNOWN_ICONS[key]


# ---- the accessibility tree ------------------------------------------------------------------------------------
_ROLES = {"check box": "switch", "toggle button": "switch", "switch": "switch", "check menu item": "switch", "slider": "slider", "spin button": "slider",
          "combo box": "choice", "entry": "field", "text": "field", "push button": "button", "button": "button",
          "push button menu": "button", "link": "button", "menu item": "button", "menu": "button", "page tab": "tab",
          "list item": "item", "tree item": "item", "table cell": "item", "label": "text", "heading": "text", "static": "text"}


def _point(el: dict):
    at = el.get("click_at") or el.get("click") or el.get("center")
    if isinstance(at, dict):
        at = [at.get("x"), at.get("y")]
    return at if at and None not in at else None


def _slider_value(el: dict):
    value, most = el.get("value"), el.get("value_max")
    if not isinstance(value, (int, float)):
        return None
    return round(100 * value / most) if most else round(value)


def from_tree(elements: list[dict], width: float, height: float) -> list[Control]:
    out: list[Control] = []
    for el in elements:
        role, name, at = str(el.get("role") or "").lower(), " ".join(str(el.get("name") or "").split()), _point(el)
        kind = _ROLES.get(role)
        if at is None or not (width and height) or role == "password text":      # passwords are never touched
            continue
        x, y = at[0] / width, at[1] / height
        if not (0 <= x <= 1 and 0 <= y <= 1):
            continue
        states = {str(s).lower() for s in el.get("states") or []}
        on = el.get("checked")
        if on is None and states:
            on = bool(states & {"checked", "pressed"})
        if role == "radio button":                         # options of one choice, named "Choice: Option" or following its label
            group, _, option = name.partition(": ")
            owner = next((c for c in reversed(out) if c.kind == "choice" and (not option or c.name == group)), None)
            if owner is not None and (option or owner.source == "radio"):
                owner.options.append((option or name, x, y))
                if on:
                    owner.state = option or name
                continue
            out.append(Control("switch", name, x, y, bool(on), source="tree"))
            continue
        if kind is None or not name or (kind == "text" and len(name) > 200):
            continue
        c = Control(kind, name, x, y, source="tree")
        if kind == "switch":
            value = el.get("value")
            c.state = value if isinstance(value, bool) else on
        elif kind == "slider":
            c.state = _slider_value(el)
            rect = el.get("rect") or {}
            if rect.get("width"):
                c.track = (rect["x"] / width, (rect["x"] + rect["width"]) / width)
        elif kind == "choice":
            c.state = el.get("value") if isinstance(el.get("value"), str) else (el.get("text") or None)
        elif kind == "field":
            c.state = el.get("text") or (el.get("value") if isinstance(el.get("value"), str) else "") or ""
        out.append(c)
    return out


def _tree(window: dict | None) -> list[Control]:
    """The controls of the window in front, from kwin-mcp; [] in Game Mode and for apps without a tree."""
    from voicepilot.agent import tools as registry
    from voicepilot.integrations import input_tools, ui

    find = registry.get("kwin_find_ui_elements")
    if find is None or not window or input_tools._session() == "gamescope":
        return []
    app = str(window.get("cls") or "").split(".")[-1]
    try:
        found = (find.run(query="", app_name=app, states=["showing"]) or {}).get("elements") or []
    except Exception as error:  # noqa: BLE001 - the picture still shows it
        if type(error).__name__ == "Cancelled":
            raise
        log.info("controls: no accessibility tree: %s", error)
        return []
    if window.get("width"):
        x0, y0, x1, y1 = window["x"], window["y"], window["x"] + window["width"], window["y"] + window["height"]
        found = [e for e in found if (p := _point(e)) and x0 <= p[0] <= x1 and y0 <= p[1] <= y1]
    return from_tree(found, *ui._logical_size())


def merge(tree: list[Control], picture: list[Control]) -> list[Control]:
    """The tree names things right, the picture shows what the tree leaves out: a slider's line, a state, a whole control."""
    out = list(tree)
    for p in picture:
        same = next((t for t in tree if norm(t.name) == norm(p.name) and p.name and abs(t.y - p.y) < 0.03), None)
        if same is None:
            inside = any(o for t in tree for o in t.options if norm(o[0]) == norm(p.name) and abs(o[2] - p.y) < 0.03)
            if not inside and (p.kind in ACTED or not any(abs(t.x - p.x) < 0.02 and abs(t.y - p.y) < 0.02 for t in tree)):
                out.append(p)
            continue
        if p.kind in ACTED and same.kind in (p.kind, "text", "item", "button"):
            same.kind, same.x, same.y = p.kind, p.x, p.y
            same.track = p.track or same.track
            same.options = same.options or p.options
            if same.state is None:
                same.state = p.state
    return out


def read(image, words, window: dict | None = None) -> list[Control]:
    """Everything usable on the screen, top to bottom, each with its own name."""
    out = merge(_tree(window), from_picture(image, words))
    name_icons(image, out, ask=False)
    out.sort(key=lambda c: (round(c.y, 2), c.x))
    return out


def same(controls: list[Control], was: Control) -> Control | None:
    """The control `was` on a newer look: same name, nearest place."""
    named = [c for c in controls if norm(c.name) == norm(was.name) and (c.kind == was.kind or was.kind not in ACTED)]
    return min(named, key=lambda c: abs(c.x - was.x) + abs(c.y - was.y)) if named else None
