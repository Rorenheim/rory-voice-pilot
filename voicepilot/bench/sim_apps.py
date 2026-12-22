"""Invented apps for the simulated PCs: drawn for real, so the real screen agent, OCR and vision model work on them.

An app is data: pages of controls, a look (colours, layout, language) and whether it has an accessibility tree. It
reacts to the mouse, keys, the controller and typing like a normal app. Nobody has a tool or a guide for these apps.

    app = App("lumen"); app.click(0.5, 0.3); app.values["Dark mode"]; app.picture()
"""

from __future__ import annotations

import copy

SIZE = (1920, 1080)
LOOKS = {  # background, panel, text, dim text, accent
    "night": ("#14161c", "#1f232d", "#f2f4f8", "#98a0b0", "#4c8dff"),
    "paper": ("#f6f4ef", "#ffffff", "#202226", "#6d7078", "#c2410c"),
    "sea": ("#0c2a33", "#143b47", "#e9fbff", "#8db7c2", "#22c3a6"),
    "plum": ("#241527", "#372139", "#fbeefd", "#b79abb", "#f0a83c"),
    "arcade": ("#050505", "#1b1b1b", "#f7e733", "#a9a14a", "#e4342c"),
    "snow": ("#e9eef5", "#ffffff", "#10233c", "#5c6f88", "#2563eb"),
}


def toggle(label, on=False, **more):
    return {"kind": "toggle", "label": label, "value": on, **more}


def slider(label, value, **more):
    return {"kind": "slider", "label": label, "value": value, **more}


def choice(label, options, value, **more):
    return {"kind": "choice", "label": label, "options": options, "value": value, **more}


def button(label, sets=None, to="", dialog="", **more):
    return {"kind": "button", "label": label, "sets": sets or {}, "to": to, "dialog": dialog, **more}


def field(label, **more):
    return {"kind": "field", "label": label, "value": "", **more}


def text(label):
    return {"kind": "text", "label": label}


def item(label, to=""):
    """A row of a list; choosing it marks it."""
    return {"kind": "item", "label": label, "to": to}


# name, look, layout (side = list of pages on the left, top = tabs), icons = [(drawing, page or value it sets)]
APPS: dict[str, dict] = {
    # ---- for tuning
    "lumen": {"name": "Lumen Player", "look": "night", "layout": "side", "tree": True, "start": "Songs", "nav": ["Songs", "Albums", "Settings"],
              "icons": [("search", "Search")],
              "pages": {"Songs": [item("Night Drive"), item("Paper Boats"), item("Slow Morning"), button("Shuffle all", {"shuffle": True})],
                        "Albums": [item("Harbour Lights"), item("Tin Roof")],
                        "Search": [field("Search songs and albums")],
                        "Settings": [toggle("Dark mode", True), toggle("Gapless playback"), slider("Crossfade", 0),
                                     choice("Streaming quality", ["Low", "Normal", "High"], "Normal"), button("Equalizer", to="Equalizer")],
                        "Equalizer": [slider("Bass", 50), slider("Treble", 50), button("Reset", {"Bass": 50, "Treble": 50})]}},
    "couchtube": {"name": "CouchTube", "look": "paper", "layout": "top", "tree": False, "start": "Home", "nav": ["Home", "Following", "History"],
                  "icons": [("search", "Search"), ("gear", "Settings")],
                  "pages": {"Home": [item("How bridges are built"), item("10 minute pasta"), item("Trains of Norway")],
                            "Following": [item("Slow Rail TV"), item("Kitchen Lab")],
                            "History": [text("3 videos watched this week"), button("Clear history", {"history cleared": True}, dialog="Clear your history?")],
                            "Search": [field("Search videos")],
                            "Settings": [toggle("Autoplay", True), toggle("Subtitles"), choice("Quality", ["480p", "720p", "1080p", "4K"], "720p"),
                                         toggle("Restricted mode")]}},
    "kernel_post": {"name": "Kernel Post", "look": "snow", "layout": "side", "tree": True, "start": "Inbox", "nav": ["Inbox", "Sent", "Archive"],
                    "icons": [("gear", "Preferences"), ("plus", "New message")],
                    "pages": {"Inbox": [item("Mara: Keys are under the mat"), item("Bank: Your statement"), item("Yusuf: Friday dinner?", "Friday dinner")],
                              "Friday dinner": [text("Yusuf: Friday at 7, my place. Bring dessert!"), button("Archive this", {"archived": True}), button("Star", {"starred": True})],
                              "Sent": [item("To Mara: Thank you")], "Archive": [text("Nothing here yet")],
                              "New message": [field("To"), field("Subject"), field("Message")],
                              "Preferences": [toggle("Desktop notifications", True), choice("Text size", ["Small", "Medium", "Large"], "Medium"),
                                              toggle("Show pictures", True), choice("Check for mail", ["Every minute", "Every hour", "Never"], "Every hour")]}},
    "brickfall": {"name": "Brickfall", "look": "arcade", "layout": "menu", "tree": False, "start": "Main", "nav": [], "icons": [],
                  "pages": {"Main": [button("Continue", {"playing": True}), button("Options", to="Options"), button("Credits", to="Credits")],
                            "Options": [button("Video", to="Video"), button("Sound", to="Sound"), button("Back", to="Main")],
                            "Video": [toggle("Motion blur", True), toggle("Screen shake", True), choice("Detail", ["Low", "Medium", "High", "Ultra"], "Medium"),
                                      button("Back", to="Options")],
                            "Sound": [slider("Music", 80), slider("Effects", 80), toggle("Mute in background"), button("Back", to="Options")],
                            "Credits": [text("Made by three people and a cat"), button("Back", to="Main")]}},
    "wetterfrosch": {"name": "Wetterfrosch", "look": "sea", "layout": "top", "tree": False, "start": "Heute", "nav": ["Heute", "Woche", "Einstellungen"],
                     "icons": [],
                     "pages": {"Heute": [text("Leipzig: 4 Grad, Regen ab 16 Uhr"), text("Wind: 23 km/h")],
                               "Woche": [text("Mittwoch: Sonne, 7 Grad"), text("Donnerstag: Schnee, -1 Grad")],
                               "Einstellungen": [toggle("Dunkles Design"), choice("Einheit", ["Celsius", "Fahrenheit"], "Celsius"),
                                                 toggle("Unwetterwarnungen"), field("Ort")]}},
    "shelfie": {"name": "Shelfie", "look": "plum", "layout": "side", "tree": True, "start": "Reading", "nav": ["Reading", "Finished", "Options"],
                "icons": [("plus", "Add a book")],
                "pages": {"Reading": [item("The Glass Hotel", "The Glass Hotel"), item("Piranesi", "Piranesi")],
                          "The Glass Hotel": [text("Page 88 of 301"), slider("Progress", 29), button("Mark as finished", {"glass finished": True})],
                          "Piranesi": [text("Page 12 of 245"), slider("Progress of Piranesi", 5), button("Mark as finished", {"piranesi finished": True})],
                          "Finished": [text("14 books this year")], "Add a book": [field("Title"), field("Author")],
                          "Options": [choice("Theme", ["Plum", "Day", "Black"], "Plum"), toggle("Page turn sound", True), slider("Font size", 40),
                                      toggle("Keep the screen on")]}},
    "tapdeck": {"name": "Tapdeck", "look": "night", "layout": "top", "tree": False, "start": "Mixer", "nav": ["Mixer", "Scenes"],
                "icons": [("speaker", {"muted": True}), ("gear", "Setup")],
                "pages": {"Mixer": [slider("Microphone", 60), slider("Game", 70), slider("Chat", 70)],
                          "Scenes": [item("Just chatting"), item("Gameplay"), item("Be right back")],
                          "Setup": [toggle("Noise removal"), choice("Recording format", ["MKV", "MP4"], "MKV"), toggle("Show the viewer count", True),
                                    toggle("Start with the PC")]}},
    "parcelo": {"name": "Parcelo", "look": "paper", "layout": "side", "tree": False, "start": "Parcels", "nav": ["Parcels", "Alerts", "About"],
                "icons": [("bell", "Alerts")],
                "pages": {"Parcels": [item("Coffee grinder: arrives tomorrow"), item("Winter boots: delivered"), button("Refresh", {"refreshed": True})],
                          "Alerts": [toggle("Tell me when a parcel arrives"), toggle("Delay warnings", True), choice("Sound", ["None", "Ping", "Horn"], "Ping")],
                          "About": [text("Version 4.2.1"), button("Look for updates", {"looked for updates": True})]}},
    # ---- only for the blind part: never read these when tuning
    "fernblick": {"name": "Fernblick TV", "look": "snow", "layout": "side", "tree": False, "start": "Programm", "nav": ["Programm", "Aufnahmen", "Optionen"],
                  "icons": [("search", "Suche")], "blind": True,
                  "pages": {"Programm": [item("Das Erste: Tagesschau"), item("Arte: Die Alpen")], "Suche": [field("Sendung suchen")],
                            "Aufnahmen": [item("Kochduell"), button("Alle ansehen", {"watching": True})],
                            "Optionen": [toggle("Untertitel"), choice("Bildformat", ["4:3", "16:9", "21:9"], "16:9"), toggle("Kindersicherung"),
                                         slider("Helligkeit", 50)]}},
    "voltage": {"name": "Voltage Garage", "look": "arcade", "layout": "menu", "tree": False, "start": "Garage", "nav": [], "icons": [], "blind": True,
                "pages": {"Garage": [button("Race", {"racing": True}), button("Setup", to="Setup"), button("Records", to="Records")],
                          "Setup": [button("Graphics", to="Graphics"), button("Controls", to="Controls"), button("Back", to="Garage")],
                          "Graphics": [choice("Shadows", ["Off", "Low", "High"], "Low"), toggle("Film grain", True), slider("Field of view", 40),
                                       button("Back", to="Setup")],
                          "Controls": [toggle("Vibration", True), toggle("Invert steering"), slider("Dead zone", 10), button("Back", to="Setup")],
                          "Records": [text("Best lap: 1:12.4"), button("Back", to="Garage")]}},
    "pantry": {"name": "Pantry", "look": "sea", "layout": "top", "tree": True, "start": "Recipes", "nav": ["Recipes", "Shopping", "Settings"],
               "icons": [("plus", "New recipe"), ("search", "Find")], "blind": True,
               "pages": {"Recipes": [item("Lentil soup", "Lentil soup"), item("Plum cake", "Plum cake")],
                         "Lentil soup": [text("Takes 35 minutes"), button("Start cooking", {"cooking": "Lentil soup"}), button("Like", {"soup liked": True})],
                         "Plum cake": [text("Takes 80 minutes"), button("Start cooking", {"cooking": "Plum cake"}), button("Like", {"cake liked": True})],
                         "Shopping": [toggle("Flour"), toggle("Butter"), toggle("Eggs", True), button("Clear list", {"list cleared": True})],
                         "Find": [field("Find a recipe")], "New recipe": [field("Name of the dish")],
                         "Settings": [choice("Units", ["Metric", "Imperial"], "Metric"), toggle("Keep the screen awake"), slider("Portions", 20)]}},
    "chatterbox": {"name": "Chatterbox", "look": "plum", "layout": "side", "tree": False, "start": "Lounge", "nav": ["Lounge", "Strategy", "Profile"],
                   "icons": [("speaker", {"muted": True}), ("gear", "Settings")], "blind": True,
                   "pages": {"Lounge": [text("Ines: who is up for a round?"), field("Write to Lounge")],
                             "Strategy": [text("Otto: we meet at 20:30"), field("Write to Strategy")],
                             "Profile": [choice("Status", ["Online", "Away", "Invisible"], "Online"), field("Nickname")],
                             "Settings": [toggle("Push to talk"), slider("Input volume", 70), toggle("Compact view"), toggle("Join sounds", True)]}},
}


class App:
    """One running app. x and y are 0..1, as Rory's virtual devices take them."""

    def __init__(self, key: str, page: str = "", **values):
        spec = copy.deepcopy(APPS[key])
        self.id, self.name, self.spec = key, spec["name"], spec
        self.page, self.history, self.dialog = page or spec["start"], [], None
        self.values = {c["label"]: c["value"] for rows in spec["pages"].values() for c in rows if "value" in c}
        assert not set(values) - set(self.values), values
        self.values.update(values)
        self.before = dict(self.values)
        self.chosen, self.submitted = "", {}
        self.focus, self.field, self.scrolled = -1, "", 0
        self.actions = 0

    def changed(self) -> dict:
        return {k: v for k, v in self.values.items() if v != self.before.get(k)}

    # ---- what is where
    def controls(self) -> list[dict]:
        """Everything on the page with its box in pixels: x0, y0, x1, y1."""
        width, height = SIZE
        if self.dialog:
            return [{"kind": "text", "label": self.dialog["dialog"], "box": (660, 420, 1260, 480)},
                    {"kind": "yes", "label": "Yes", "box": (700, 560, 920, 630)}, {"kind": "no", "label": "Cancel", "box": (1000, 560, 1220, 630)}]
        layout, out = self.spec["layout"], []
        left, top = {"side": (420, 170), "top": (240, 260), "menu": (420, 260)}[layout]
        for i, name in enumerate(self.spec["nav"]):
            box = (40, 170 + i * 84, 360, 238 + i * 84) if layout == "side" else (240 + i * 300, 130, 520 + i * 300, 200)
            out.append({"kind": "nav", "label": name, "box": box})
        for i, (drawing, _does) in enumerate(self.spec["icons"]):
            out.append({"kind": "icon", "label": "", "drawing": drawing, "n": i, "box": (width - 110 - i * 100, 34, width - 50 - i * 100, 94)})
        for i, c in enumerate(self.spec["pages"][self.page]):
            y = top + i * 112 - self.scrolled
            if top - 10 <= y <= height - 100:
                out.append({**c, "box": (left, y, 1500 if layout == "menu" else 1720, y + 88)})
        return out

    def _options(self, c: dict) -> list[tuple[str, tuple]]:
        x1, y0, y1, out = c["box"][2], c["box"][1], c["box"][3], []
        for i, option in enumerate(reversed(c["options"])):
            out.append((option, (x1 - 20 - (i + 1) * 190, y0 + 14, x1 - 30 - i * 190, y1 - 14)))
        return out[::-1]

    def _track(self, c: dict) -> tuple[int, int]:
        return c["box"][2] - 480, c["box"][2] - 120

    def tree(self) -> list[dict]:
        """The accessibility tree: role, name, state and where to click. Empty for apps that don't have one."""
        if not self.spec["tree"]:
            return []
        role = {"nav": "page tab", "toggle": "check box", "slider": "slider", "choice": "combo box", "field": "entry", "text": "label",
                "item": "list item", "yes": "push button", "no": "push button"}
        out = []
        for c in self.controls():
            x0, y0, x1, y1 = c["box"]
            name = c["label"] or {"search": "Search", "gear": "Settings", "plus": "Add", "bell": "Alerts", "speaker": "Mute"}[c["drawing"]]
            row = {"role": role.get(c["kind"], "push button"), "name": name, "click": {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2}}
            if c["label"] in self.values:
                row["value"] = self.values[c["label"]]
            out.append(row)
            if c["kind"] == "choice":
                out += [{"role": "radio button", "name": f"{c['label']}: {o}", "checked": self.values[c["label"]] == o,
                         "click": {"x": (b[0] + b[2]) / 2, "y": (b[1] + b[3]) / 2}} for o, b in self._options(c)]
        return out

    # ---- using it
    def go(self, page: str) -> None:
        if page != self.page:
            self.history.append(self.page)
        self.page, self.focus, self.field, self.scrolled = page, -1, "", 0

    def back(self) -> None:
        if self.dialog:
            self.dialog = None
        elif self.history:
            self.page, self.focus, self.field = self.history.pop(), -1, ""

    def use(self, c: dict, x: float | None = None) -> None:
        kind, label = c["kind"], c["label"]
        self.field = label if kind == "field" else ""
        if kind == "nav":
            self.go(label)
        elif kind == "icon":
            does = self.spec["icons"][c["n"]][1]
            if isinstance(does, dict):
                self.values.update({k: not self.values.get(k, False) for k in does})
            else:
                self.go(does)
        elif kind == "toggle":
            self.values[label] = not self.values[label]
        elif kind == "slider" and x is not None:
            a, b = self._track(c)
            if a - 20 <= x <= b + 20:
                self.values[label] = round(max(0, min(100, (x - a) / (b - a) * 100)))
        elif kind == "choice":
            hit = next((o for o, box in self._options(c) if x is not None and box[0] <= x <= box[2]), None)
            if hit:
                self.values[label] = hit
        elif kind == "button":
            if c["dialog"]:
                self.dialog = c
            else:
                self._press(c)
        elif kind == "item":
            self.chosen = label
            if c["to"]:
                self.go(c["to"])
        elif kind in ("yes", "no"):
            asked, self.dialog = self.dialog, None
            if kind == "yes":
                self._press(asked)

    def _press(self, c: dict) -> None:
        self.values.update(c["sets"])
        if c["to"]:
            self.go(c["to"])

    def click(self, x: float, y: float, button: str = "left") -> None:  # noqa: A002
        self.actions += 1
        px, py = x * SIZE[0], y * SIZE[1]
        hit = next((c for c in self.controls() if c["box"][0] <= px <= c["box"][2] and c["box"][1] <= py <= c["box"][3]), None)
        if hit and hit["kind"] != "text":
            self.use(hit, px)

    def right_click(self, x: float, y: float) -> None:
        self.actions += 1

    def scroll(self, x: float, y: float, amount: int) -> None:
        self.actions += 1
        rows = len(self.spec["pages"][self.page])
        self.scrolled = max(0, min(max(0, rows * 112 - 700), self.scrolled - amount * 60))

    def key(self, name: str) -> bool:
        self.actions += 1
        name = str(name).lower().strip()
        usable = [c for c in self.controls() if c["kind"] != "text"]
        if name in ("tab", "down", "up"):
            self.focus = (self.focus + (-1 if name == "up" else 1)) % max(1, len(usable))
        elif name in ("enter", "return", "space", "a"):
            if self.field and name != "space":
                self.submitted[self.field] = self.values[self.field]
            elif 0 <= self.focus < len(usable):
                self.use(usable[self.focus])
        elif name in ("esc", "escape", "b"):
            self.back()
        elif name in ("left", "right") and 0 <= self.focus < len(usable):
            c, step = usable[self.focus], 1 if name == "right" else -1
            if c["kind"] == "slider":
                self.values[c["label"]] = max(0, min(100, self.values[c["label"]] + 5 * step))
            elif c["kind"] == "choice":
                at = c["options"].index(self.values[c["label"]]) + step
                self.values[c["label"]] = c["options"][max(0, min(len(c["options"]) - 1, at))]
        elif name == "backspace" and self.field:
            self.values[self.field] = self.values[self.field][:-1]
        elif name == "ctrl+a":
            pass
        return True

    def pad_button(self, name: str) -> bool:
        name = str(name).lower()
        if name in ("lb", "rb") and self.spec["nav"]:
            nav = self.spec["nav"]
            at = nav.index(self.page) if self.page in nav else 0
            self.go(nav[(at + (1 if name == "rb" else -1)) % len(nav)])
            return True
        return self.key({"dup": "up", "ddown": "down", "dleft": "left", "dright": "right"}.get(name, name))

    def type_text(self, words: str) -> bool:
        self.actions += 1
        if self.field:
            self.values[self.field] += str(words)
        return bool(self.field)

    def edit(self, words: str = "", mode: str = "type", submit: bool = False) -> dict:
        """What Rory's text tool does with the active field."""
        if not self.field:
            return {"ok": False, "error": "no text field is active"}
        old = self.values[self.field]
        self.values[self.field] = {"type": old + words, "replace": words, "delete_word": old.rstrip().rpartition(" ")[0]}.get(mode, "")
        if submit:
            self.submitted[self.field] = self.values[self.field]
        self.actions += 1
        return {"ok": True, "mode": mode, "submitted": bool(submit), "verified": True}

    def __getattr__(self, name):  # paste, hold_pad, release_pad, start ...: devices this app doesn't care about
        if name.startswith("__") or name == "spec":
            raise AttributeError(name)
        return lambda *a, **k: True

    # ---- the picture
    def picture(self):
        from PIL import Image, ImageDraw, ImageFont

        back, panel, ink, dim, accent = LOOKS[self.spec["look"]]
        img = Image.new("RGB", SIZE, back)
        d = ImageDraw.Draw(img)
        big, mid, small = (ImageFont.load_default(n) for n in (44, 32, 26))

        def words(x, y, s, font=mid, fill=ink, anchor="lm"):
            d.text((x, y), s, font=font, fill=fill, anchor=anchor)
        words(60, 64, self.name, big)
        usable = 0
        for c in self.controls():
            x0, y0, x1, y1 = c["box"]
            y, kind, label = (y0 + y1) / 2, c["kind"], c["label"]
            focused = False
            if kind != "text":
                focused, usable = usable == self.focus, usable + 1
            if self.dialog and kind == "text":
                d.rounded_rectangle((600, 380, 1320, 680), 18, fill=panel, outline=accent, width=3)
                words(960, 460, label, mid, ink, "mm")
                continue
            if kind == "icon":
                self._icon(d, c["drawing"], (x0, y0, x1, y1), ink, back)
            elif kind == "nav":
                d.rounded_rectangle(c["box"], 10, fill=panel if label != self.page else accent)
                words(x0 + 24, y, label, mid, ink if label != self.page else "#ffffff")
            elif kind in ("button", "yes", "no"):
                wide = (x0, y0 + 6, min(x1, x0 + 460) if self.spec["layout"] != "menu" else x1, y1 - 6)
                d.rounded_rectangle(wide, 12, fill=accent if kind != "no" else panel)
                words((wide[0] + wide[2]) / 2, y, label, mid, "#ffffff" if kind != "no" else ink, "mm")
            elif kind == "text":
                words(x0 + 24, y, label, mid, dim)
            else:
                d.rounded_rectangle(c["box"], 12, fill=panel)
                words(x0 + 24, y, label, mid)
            if kind == "item" and label == self.chosen:
                d.rectangle((x0, y0, x0 + 8, y1), fill=accent)
            if kind == "toggle":
                on = self.values[label]
                d.rounded_rectangle((x1 - 130, y - 22, x1 - 40, y + 22), 22, fill=accent if on else dim)
                cx = x1 - 62 if on else x1 - 108
                d.ellipse((cx - 17, y - 17, cx + 17, y + 17), fill="#ffffff")
            elif kind == "slider":
                a, b = self._track(c)
                at = a + (b - a) * self.values[label] / 100
                d.rounded_rectangle((a, y - 5, b, y + 5), 5, fill=dim)
                d.rounded_rectangle((a, y - 5, at, y + 5), 5, fill=accent)
                d.ellipse((at - 16, y - 16, at + 16, y + 16), fill=ink)
                words(b + 34, y, str(self.values[label]), small, dim)
            elif kind == "choice":
                for option, box in self._options(c):
                    picked = self.values[label] == option
                    d.rounded_rectangle(box, 10, fill=accent if picked else back)
                    words((box[0] + box[2]) / 2, y, option, small, "#ffffff" if picked else ink, "mm")
            elif kind == "field":
                d.rectangle((x0 + 620, y1 - 20, x1 - 30, y1 - 17), fill=accent if self.field == label else dim)
                words(x0 + 630, y - 4, self.values[label], mid)
            if focused:
                d.rounded_rectangle((x0 - 5, y0 - 5, x1 + 5, y1 + 5), 14, outline=ink, width=4)
        return img

    @staticmethod
    def _icon(d, name, box, ink, back) -> None:
        import math

        x0, y0, x1, y1 = box
        x, y, r = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - 6
        if name == "gear":
            for i in range(8):
                a = i * math.pi / 4
                d.line((x, y, x + math.cos(a) * r, y + math.sin(a) * r), fill=ink, width=9)
            d.ellipse((x - r * .7, y - r * .7, x + r * .7, y + r * .7), fill=ink)
            d.ellipse((x - r * .3, y - r * .3, x + r * .3, y + r * .3), fill=back)
        elif name == "search":
            d.ellipse((x - r, y - r, x + r * .35, y + r * .35), outline=ink, width=6)
            d.line((x + r * .2, y + r * .2, x + r, y + r), fill=ink, width=8)
        elif name == "plus":
            d.line((x - r, y, x + r, y), fill=ink, width=8)
            d.line((x, y - r, x, y + r), fill=ink, width=8)
        elif name == "bell":
            d.pieslice((x - r * .8, y - r, x + r * .8, y + r * .8), 180, 360, fill=ink)
            d.rectangle((x - r * .8, y - r * .15, x + r * .8, y + r * .45), fill=ink)
            d.line((x - r, y + r * .5, x + r, y + r * .5), fill=ink, width=6)
            d.ellipse((x - 6, y + r * .6, x + 6, y + r), fill=ink)
        elif name == "speaker":
            d.polygon([(x - r, y - r * .35), (x - r * .4, y - r * .35), (x + r * .1, y - r * .85), (x + r * .1, y + r * .85),
                       (x - r * .4, y + r * .35), (x - r, y + r * .35)], fill=ink)
            d.arc((x - r * .3, y - r * .6, x + r * .9, y + r * .6), -50, 50, fill=ink, width=6)
