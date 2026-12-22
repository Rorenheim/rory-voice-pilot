"""Steam in Game Mode for the simulated PC: Rory's real settings code runs on a fake page.

The settings come from a crawled catalog (steam_settings.json, without anything personal). Only the functions that
touch Steam's page are replaced, so finding a setting, changing it and reading it back are the real thing. Clicking
the wrong element opens the wrong page, as it does on the TV; a placeholder ("#<n>") clicks something at random.

    with GameModeWorld(page="settings/Display") as w: ...
    w.at("settings/Display"), w.values["Display/Enable HDR"], w.tune["fps_limit"]
"""

from __future__ import annotations

import json
import os
import re
import time
from unittest import mock

from voicepilot.bench.simworld import FRIENDS, GAMES, SimWorld, _norm, _pick

CATALOG = os.path.join(os.path.dirname(__file__), "steam_settings.json")
OPTIONS = {
    "Resolution": ["3840x2160", "2560x1440", "1920x1080"], "Maximum Game Resolution": ["Native", "2560x1440", "1920x1080"],
    "Dim display after": ["1 minute", "5 minutes", "15 minutes", "30 minutes", "Never"],
    "Start screensaver after": ["5 minutes", "10 minutes", "30 minutes", "Never"],
    "Sleep after": ["15 minutes", "30 minutes", "1 hour", "2 hours", "Never"],
    "Output Device": ["TV (HDMI)", "USB Headset", "Desk Speakers"], "Input Device": ["USB Headset", "Webcam"],
    "Color Filter": ["None", "Grayscale", "Protanopia", "Deuteranopia", "Tritanopia"],
    "Download region": ["Germany - Berlin", "Germany - Munich", "Austria", "Poland"],
    "Language": ["English", "German", "French", "Polish"], "Time Zone": ["Central European Time", "GMT", "Eastern Time"],
    "OS Update Channel": ["Stable", "Beta", "Preview"], "Steam Client Update Channel": ["Stable", "Beta"],
    "Default Compatibility Tool": ["Proton Experimental", "Proton 10.0-3", "GE-Proton10-25"],
    "Current Keyboard Theme": ["Default", "Digital", "Steam Green"], "Haptics": ["Off", "Low", "High"],
    "Initial Location (Desktop)": ["Center", "Bottom"], "Initial Location (Overlay)": ["Center", "Bottom"],
    "Current Screensaver": ["None", "Startup Movie", "Artwork"], "RGB Output Range": ["Automatic", "Limited", "Full"],
    "Idle Gamepad Shutdown Timeout": ["5 minutes", "15 minutes", "30 minutes", "Never"],
    "Game update timing": ["Automatic", "Only when launched", "High priority"],
    "Allow transfers from this device to": ["No one", "Only myself", "Friends"],
    "Steam Networking": ["Default", "Always", "Never"], "Allow Direct Connection (IP sharing)": ["Disabled", "Enabled"],
    "Night Mode Start Time": ["8PM", "9PM", "10PM", "11PM"], "Night Mode End Time": ["6AM", "7AM", "8AM"],
    "Show Notification Toasts...": ["Always", "Only in game", "Never"],
}
CHANGES = None  # catalog -> (what Rory knows, what is really there)
QUICK = ["Notifications", "Friends", "Quick Settings", "Performance", "Music", "Help"]
LIBRARY = ["Great on Deck", "All Games", "Installed", "Favorites", "Collections", "Non-Steam"]
PLACEHOLDER = re.compile(r"[<{\[][^>}\]]*[>}\]]|^#?n$", re.I)
SUPPORTED = {"filter": ("fsr", "nis", "linear", "nearest", "pixel", "sgsr", "sharp")}
CLICKS = {"ui_click", "ui_key", "ui_scroll", "ui_type", "screen_operate", "keyboard_press"}


class FakePage:
    """What skills/steamdom.py and skills/steamui.py see of Steam."""

    def __init__(self, values: dict):
        with open(CATALOG, encoding="utf-8") as f:
            self.catalog = json.load(f)
        self.known = self.catalog               # what Rory's last scan of this Steam found
        if CHANGES:                             # another version of Steam (bench/sim_pcs.py)
            self.known, self.catalog = CHANGES(self.catalog)
        self.tabs = [t["label"] for t in self.catalog["tabs"]]
        self.values = values
        self.rows: dict[str, list[dict]] = {}   # "Tab" or "Tab/Nested" -> rows with key and name
        self.route, self.tab, self.nested, self.menu = "/library/home", "", "", None
        self.history: list[tuple] = []
        self.pressed: list[str] = []
        self._build()

    def _build(self) -> None:
        from voicepilot.skills import steamdom

        for tab in self.catalog["tabs"]:
            seen: set[str] = set()
            for c in tab["controls"]:
                if c["role"] == "page":
                    continue
                nested, name = c.get("nested") or "", steamdom.called(tab["label"], c)
                page = f"{tab['label']}/{nested}" if nested else tab["label"]
                key = f"{page}/{name}"
                if key in seen and c["role"] != "radio":
                    n = 2
                    while f"{key} ({n})" in seen:
                        n += 1
                    key = f"{key} ({n})"
                seen.add(key)
                if c["role"] == "radio":
                    key = f"{page}/{'Startup Movie' if c.get('section') == 'Not Downloaded' else c.get('section') or 'Choice'}"
                    self.values.setdefault(key, c["label"])
                elif c["role"] == "checkbox":
                    self.values.setdefault(key, False)
                elif c["role"] == "combobox":
                    self.values.setdefault(key, self.options(name)[0])
                elif c["role"] == "slider":
                    self.values.setdefault(key, 50)
                self.rows.setdefault(page, []).append({**c, "key": key, "name": name})

    @staticmethod
    def options(name: str) -> list[str]:
        return OPTIONS.get(name) or ["Default", "Always", "Never"]

    def learn(self, label: str) -> None:
        """Rory scans a settings page again."""
        fresh = {t["label"].lower(): t for t in self.catalog["tabs"]}.get(str(label or "").lower())
        if fresh:
            tabs = self.known["tabs"]
            at = next((i for i, t in enumerate(tabs) if t["label"].lower() == str(label).lower()), None)
            self.known = {**self.known, "tabs": tabs[:at] + [fresh] + tabs[at + 1:] if at is not None else tabs + [fresh]}

    # ---- where it is
    def page(self) -> str:
        if self.tab:
            return "settings/" + self.tab + (f"/{self.nested}" if self.nested else "")
        return self.route.strip("/")

    def go(self, route: str, tab: str = "", nested: str = "") -> None:
        if (self.route, self.tab, self.nested) != (route, tab, nested):
            self.history.append((self.route, self.tab, self.nested))
        self.route, self.tab, self.nested, self.menu = route, tab, nested, None

    def open_tab(self, label: str) -> bool:
        want = str(label or "").strip().lower()
        tab = next((t for t in self.tabs if t.lower() == want), None) or \
            next((t for t in self.tabs if want and want in t.lower()), None)
        if tab:
            route = next(t["route"] for t in self.catalog["tabs"] if t["label"] == tab)
            self.go(route.replace("/:type/:controllerIndex", "/xinput/0"), tab)
        return bool(tab)

    def open_nested(self, name: str) -> bool:
        want = str(name or "").strip().lower()
        pages = [p.split("/", 1)[1] for p in self.rows if p.startswith(self.tab + "/")]
        pages += [c["nested"] for t in self.catalog["tabs"] if t["label"] == self.tab for c in t["controls"]
                  if c["role"] == "page" and c["nested"] not in pages]
        hit = next((p for p in pages if p.lower() == want), None) or next((p for p in pages if want and want in p.lower()), None)
        if hit:
            self.go(self.route, self.tab, hit)
        return bool(hit)

    def back(self) -> bool:
        if self.menu:
            self.menu = None
        elif self.history:
            self.route, self.tab, self.nested = self.history.pop()
        return True

    # ---- the page's controls
    def current(self) -> list[dict]:
        return self.rows.get(f"{self.tab}/{self.nested}" if self.nested else self.tab, []) if self.tab else []

    def snapshot(self) -> dict:
        if self.menu:
            return {"mode": "menu", "route": self.route, "items": [
                {"id": f"o{i}", "role": "option", "label": o, "on": o == self.values[self.menu["key"]]}
                for i, o in enumerate(self.options(self.menu["name"]) + ["Cancel"])]}
        items = []
        for i, c in enumerate(self.current()):
            item = {k: c[k] for k in ("role", "label", "section", "row", "desc") if c.get(k)}
            item["id"], value = f"i{i}", self.values.get(c["key"])
            if c["role"] == "checkbox":
                item["on"] = bool(value)
            elif c["role"] == "radio":
                item["on"] = value == c["label"]
            elif c["role"] == "slider":
                item.update(value=str(value), min=0, max=100)
            elif c["role"] == "combobox":
                item["value"] = value
            items.append(item)
        return {"mode": "page", "route": self.route, "items": items}

    def act(self, item_id: str, action: str = "click", value: str = "") -> str:
        n = int(re.sub(r"\D", "", str(item_id)) or 0)
        if self.menu:
            options = self.options(self.menu["name"])
            if n < len(options):
                self.values[self.menu["key"]] = options[n]
            self.menu = None
            return "ok"
        rows = self.current()
        if n >= len(rows):
            return "gone"
        return self.use(rows[n], value if action == "slider" else None)

    def use(self, c: dict, value=None) -> str:
        if c["role"] == "checkbox":
            self.values[c["key"]] = not self.values[c["key"]]
        elif c["role"] == "radio":
            self.values[c["key"]] = c["label"]
        elif c["role"] == "slider" and value is not None:
            self.values[c["key"]] = int(float(value))
        elif c["role"] == "combobox":
            self.menu = c
        elif c["role"] == "button" and not self.open_nested(c["name"]):
            self.pressed.append(c["key"])
        return "ok"

    def patches(self) -> list:
        d, u = "voicepilot.skills.steamdom.", "voicepilot.skills.steamui."
        clock = mock.MagicMock(monotonic=time.monotonic, time=time.time, sleep=lambda _s: None)

        def restore(tab, nested=""):
            return self.open_tab(tab) and (not nested or self.open_nested(nested))

        def navigate(route):
            tab = next((t["label"] for t in self.catalog["tabs"] if t["route"] == route), "")
            self.go(route, tab or ("System" if route == "/settings" else ""))
            return True
        fakes = {d + "available": lambda: True, d + "snapshot": self.snapshot, d + "act": self.act, d + "back": self.back,
                 d + "open_settings_tab": self.open_tab, d + "open_nested": self.open_nested, d + "restore_settings": restore,
                 d + "on_settings_tab": lambda label: self.tab.lower() == str(label).lower(),
                 d + "selected_tab": lambda: self.tab, d + "settings_tabs": lambda: self.tabs if self.tab else [],
                 d + "dialog_text": lambda: None, d + "dismiss_dialog": lambda: False, d + "refresh_tab": self.learn,
                 d + "load_catalog": lambda: self.known, u + "available": lambda: True,
                 u + "current_route": lambda *a, **k: self.route, u + "navigate": navigate,
                 u + "execute_url": lambda _u: True, "voicepilot.skills.steam_settings.time": clock}
        return [mock.patch(name, fake) for name, fake in fakes.items()]


def remember(thread) -> None:
    """What was said and done just before the request: (words, tool, arguments, reply)."""
    from voicepilot.agent import conversation, engine, store

    for said, tool, args, reply in thread:
        task = engine.create(said, "bench")
        store.execute("INSERT INTO events (task_id, t, kind, data) VALUES (?,?,?,?)", task, store.now(), "tool",
                      store.dumps({"tool": tool, "args": args, "result": {"ok": True}}))
        store.execute("UPDATE tasks SET status='done', finished=? WHERE id=?", store.now(), task)
        conversation.record({"text": said, "result": reply, "ok": True, "route": "engine", "task_id": task})


class GameModeWorld(SimWorld):
    """The TV: Steam or a game fills the screen, there are no windows."""

    not_state = frozenset({"dom", "thread", "placeholder_clicks", "clicked", "values_before", "tune_before", "_page_patches"})

    def __init__(self, page: str = "library/home", settings: dict | None = None, running: str = "", **state):
        self.values: dict = {}
        self.dom = FakePage(self.values)
        self.values.update(settings or {})
        unknown = set(settings or {}) - {c["key"] for rows in self.dom.rows.values() for c in rows}
        assert not unknown, unknown
        self.friend_open = ""
        self.side_menu, self.library, self.searched, self.game_section = "", "", {}, ""
        self.collections = {"Couch Co-op": ["Cuphead"], "Roguelikes": ["Hades", "Slay the Spire 2"]}
        self.notifications = ["Your download of Hades is paused", "Alex sent you a message"]
        self.convars = {"adaptive_sync_ignore_overlay": "false", "hdr_mura_correction": "true"}
        self.placeholder_clicks = 0
        self.thread = state.pop("thread", ())
        came_from, focus = state.pop("came_from", ""), state.pop("focus", "")
        state["tune"] = dict(state.pop("before_tune", {}))
        super().__init__(session="gamescope", running=running, windows=["Steam"], **state)
        self.big_picture = True
        self.show(came_from or page)
        self.dom.history.clear()
        if came_from:
            self.show(page)
        self.focused = focus or running or "Steam"

    def _state(self) -> dict:
        self.steam_page = self.dom.page()
        return super()._state()

    def at(self, page: str) -> bool:
        return self.dom.page().lower() == page.lower()

    def show(self, page: str) -> bool:
        head, _, rest = page.partition("/")
        if head == "settings":
            tab, _, nested = (rest or "System").partition("/")
            return self.dom.open_tab(tab) and (not nested or self.dom.open_nested(nested))
        self.dom.go("/" + page)
        return True

    # ---- Steam's pages
    def _leave_game(self) -> None:
        self.focused, self.side_menu = "Steam", ""

    def steam_open_page(self, page="", tab="", submenu=""):
        from voicepilot.skills import steamui

        self._leave_game()
        page = str(page or "").lower().strip()
        if page.startswith("setting") or "settings" in page or tab and page in ("", "steam"):
            if submenu and not tab:
                from voicepilot.skills import steam_settings

                entry = steam_settings.page_named(submenu)
                tab = entry["tab"] if entry else tab
            said = tab or page
            key = steamui.tab_key(said) if said not in ("settings", "setting") else ""
            if tab and not key:
                return {"ok": False, "error": f'Unknown Steam settings tab "{tab}".'}
            label = steamui.TABS[key]["label"] if key in steamui.TABS else key or "System"
            if not self.dom.open_tab(label):
                return {"ok": False, "error": f"Could not open the Steam {label} settings tab."}
            if submenu and not self.dom.open_nested(submenu):
                return {"ok": False, "error": f"there is no {submenu} on the {label} page"}
            return self._opened(f"Opened Steam {label} settings.")
        names = {"home": "library/home", "library": "library", "store": "store", "media": "media", "screenshots": "media", "recordings": "media", "news": "library/news",
                 "downloads": "downloads", "profile": "profile", "wishlist": "wishlist", "search": "search",
                 "collections": "library/tab/Collections"}
        if page in ("friends", "chat", "friends & chat", "friends list"):
            return self.steam_open_menu("quick_access", "Friends")
        where = names.get(page) or names.get(page.replace(" page", ""))
        if not where:
            return {"ok": False, "error": f"I don't know the Steam page {page}"}
        self.show(where)
        return self._opened(f"Opened {page}.")

    def _opened(self, message):
        return {"ok": True, "message": message, "after": self.dom.route, "verified": True}

    def steam_open_game_page(self, game, section="page"):
        name = self._game(game)
        if not name:
            return {"ok": False, "error": f"no game matches {game}"}
        self._leave_game()
        self.show(f"game/{name}" + ("" if section in ("", "page") else f"/{section}"))
        return self._opened(f"Opened {name}.")

    def steam_open_store_page(self, appid):
        self._leave_game()
        self.show(f"store/{appid}")
        return {"ok": True, "opened": "store"}

    def steam_open_menu(self, which="quick_access", tab=""):
        name = _pick(tab, QUICK) if tab else ""
        self.steam_menu = which
        self.side_menu = which + (f"/{name}" if name else "")
        return self._opened(f"The {name or which} menu is open.")

    def steam_open_chat(self, friend):
        name = _pick(friend, FRIENDS)
        if not name:
            return {"ok": False, "error": f"no friend called {friend}"}
        self._leave_game()
        self.side_menu, self.friend_open = "quick_access/Friends", name
        return {"ok": True, "friend": name, "verified": True}

    def steam_back(self):
        self.friend_open = ""
        if self.side_menu:
            self.side_menu = self.steam_menu = ""
        else:
            self.dom.back()
        return self._opened("Went back.")

    def steam_get_current_page(self):
        return {"ok": True, "route": self.dom.route, "ui_mode": "big picture / game mode"}

    def steam_get_client_state(self):
        return {"ok": True, "mode": "game mode", "offline": self.offline, "user": "player"}

    def steam_search(self, text, where="library"):
        self._leave_game()
        self.show("search" if where != "store" else "store/search")
        self.searched[where] = text
        return self._ok(None, text, message=f"Searched {where} for {text}.")

    def steam_library_view(self, tab="", sort="", query=""):
        self._leave_game()
        name = _pick(tab, LIBRARY + list(self.collections)) if tab else "All Games"
        if not name:
            return {"ok": False, "error": f"the library has no {tab}", "tabs": LIBRARY}
        self.library = name + (f" by {sort}" if sort else "")
        self.show("library")
        return self._opened(f"The library shows {self.library}.")

    def steam_list_collections(self):
        return {"ok": True, "collections": [{"name": k, "games": v} for k, v in self.collections.items()]}

    def steam_edit_collection(self, name, game="", action="add"):
        key = _pick(name, list(self.collections))
        if action == "create" or not key and action == "add":
            self.collections[name] = [self._game(game)] if game else []
            return self._ok(None, name)
        if not key:
            return {"ok": False, "error": f"no collection called {name}"}
        title = self._game(game)
        if action == "delete":
            self.collections.pop(key)
        elif not title:
            return {"ok": False, "error": f"no game matches {game}"}
        elif action == "add" and title not in self.collections[key]:
            self.collections[key].append(title)
        elif action == "remove" and title in self.collections[key]:
            self.collections[key].remove(title)
        return self._ok(None, self.collections.get(key))

    def steam_get_notifications(self):
        return {"ok": True, "notifications": list(self.notifications)}

    def steam_take_screenshot(self):
        self.screenshots += 1
        return {"ok": True, "verified": True, "screenshot": {"app": self.running or "Steam"}}

    def steam_open_screenshots(self, game=""):
        return self.steam_open_page("media")

    # ---- settings: the real code on the fake page
    def steam_set_setting(self, request, **more):
        from voicepilot.integrations.steam_mcp import server
        from voicepilot.skills import steam_settings

        if server.BLOCKED_SETTINGS.search(request):
            return {"ok": False, "status": "blocked", "reason": "account, security, family and payment settings are off limits"}
        self._leave_game()
        out = steam_settings.change(request, **more)
        ok, message = out[:2]
        return {"ok": ok, "message": message, "verified": bool(ok)}

    def steam_read_setting(self, name):
        from voicepilot.skills import steam_settings

        return steam_settings.read(name)

    # ---- Gamescope
    def gamescope_get_display_state(self):
        return {"ok": True, "output": "HDMI-A-1", "refresh_hz": self.refresh, "resolution": self.resolution,
                "hdr_enabled": self.hdr, "fps_limit": self.tune.get("fps_limit", 0), "vrr": self.tune.get("vrr", False), **self.tune}

    def gamescope_get_performance(self):
        return {"ok": True, "fps_limit": self.tune.get("fps_limit", 0) or "off", "vrr_in_use": 0, "refresh_hz": self.refresh,
                "frame_times": "not available: gamescope does not publish frame times; enable the MangoHud overlay"}

    def gamescope_get_modes(self):
        return {"ok": True, "current_hz": self.refresh, "refresh_rates": [60, 100, 120], "resolutions": ["3840x2160", "2560x1440", "1920x1080"]}

    def gamescope_get_hdr_state(self):
        return {"ok": True, "supported": True, "enabled": self.hdr, "display_peak_nits": 800, "fake_hdr": self.tune.get("fake_hdr", False)}

    def gamescope_get_focus(self):
        return {"ok": True, "focused": self.focused}

    gamescope_get_application = gamescope_get_focus

    def gamescope_set_refresh_rate(self, hz):
        if hz not in (60, 100, 120):
            return {"ok": False, "outcome": "unavailable", "reason": f"this screen has no {hz} Hz mode; it has 60, 100, 120"}
        return super().gamescope_set_refresh_rate(hz)

    def gamescope_set_game_resolution(self, app, resolution):
        names = {"4k": "3840x2160", "1440p": "2560x1440", "1080p": "1920x1080", "720p": "1280x720", "native": "Native"}
        return self._tuned("resolution", names.get(str(resolution).lower(), resolution))

    def gamescope_set_scaling(self, filter="", scaler="", sharpness=-1):  # noqa: A002
        if sharpness != -1:
            return self._tuned("sharpness", sharpness)
        return self._tuned("scaling", str(filter or scaler).lower())

    def gamescope_set_color_vibrance(self, percent):
        return self._tuned("vibrance", percent)

    def gamescope_set_underscan(self, level):
        return self._tuned("underscan", level)

    def gamescope_set_hdr_itm(self, enabled, sdr_nits=0, target_nits=0):
        return self._tuned("fake_hdr", enabled)

    def gamescope_set_sdr_brightness_in_hdr(self, nits):
        return self._tuned("sdr_brightness", nits)

    def gamescope_set_composite_force(self, enabled):
        return self._tuned("composite", enabled)

    def gamescope_list_reshade_effects(self):
        return {"ok": True, "effects": ["CAS", "SMAA", "Vibrance", "CRT"]}

    def gamescope_set_reshade(self, effect="", technique=0):
        name = _pick(effect, ["CAS", "SMAA", "Vibrance", "CRT"]) if effect else ""
        if effect and not name:
            return {"ok": False, "error": f"there is no ReShade effect {effect}", "effects": ["CAS", "SMAA", "Vibrance", "CRT"]}
        return self._tuned("reshade", name)

    def gamescope_set_blur(self, mode="off", radius=0):
        return self._tuned("blur", mode)

    def gamescope_list_convars(self):
        return {"ok": True, "convars": dict(self.convars)}

    def gamescope_set_convar(self, name, value):
        if name not in self.convars:
            return {"ok": False, "error": f"gamescope has no option {name}", "options": list(self.convars)}
        before, self.convars[name] = self.convars[name], str(value).lower()
        return self._ok(before, value)

    # ---- the screen
    def _elements(self) -> list[tuple[str, str]]:
        """(name, what it is) for everything that can be clicked now."""
        if self.focused != "Steam":
            return [("Resume", "game"), ("Options", "game"), ("Quit", "game")]
        if self.side_menu.startswith("quick"):
            return [(q, "quick") for q in QUICK] + ([(f, "friend") for f in FRIENDS] if self.side_menu.endswith("Friends") else [])
        if self.dom.tab:
            return [(t, "tab") for t in self.dom.tabs] + [(c["name"], "control") for c in self.dom.current()]
        page = self.dom.page()
        if page.startswith("library"):
            return [(t, "library") for t in LIBRARY] + [("Search", "search"), ("Sort by", "sort")] + [(n, "game page") for _, n in GAMES]
        if page.startswith("game/"):
            return [("Play", "play"), ("Manage", "section"), ("Achievements", "section"), ("Controller Settings", "section")]
        return [("Search", "search"), ("Wishlist", "page"), ("Library", "page"), ("Store", "page")]

    def ui_look(self, question=""):
        from voicepilot.agent import tools

        numbered = "<n>" in (tools.TOOLS["ui_click"].description if "ui_click" in tools.TOOLS else "")
        names = [n for n, _ in self._elements()]
        rows = [{"n": i, "text": n} for i, n in enumerate(names)] if numbered else names
        return {"ok": True, "focused": {"app": self.focused, "title": self.dom.page()}, "elements": rows}

    def ui_click(self, target, expect="", button="left"):
        elements = self._elements()
        said = str(target)
        if PLACEHOLDER.search(said):  # on the TV this clicked "Keyboard" and was reported as done
            self.placeholder_clicks += 1
            self.show("settings/Keyboard") if self.dom.tab else None
            return {"ok": True, "clicked": "Keyboard", "changed": True, "verified": None}
        if said.startswith("#") and said[1:].isdigit() and int(said[1:]) < len(elements):
            name, what = elements[int(said[1:])]
        else:
            said = re.sub(r"\s*\([^)]*(menu|list|page|column|side)[^)]*\)\s*$", "", said, flags=re.I)
            name = _pick(said, [n for n, _ in elements])
            what = next((w for n, w in elements if n == name), "")
        if not name:
            return {"ok": False, "reason": f"I can't see '{target}' on screen", "elements": self.ui_look()["elements"]}
        self.clicked.append(name)
        self._press(name, what)
        return {"ok": True, "clicked": name, "changed": True, "target_gone": False, "verified": None}

    def _press(self, name: str, what: str) -> None:
        if what == "tab":
            self.dom.open_tab(name)
        elif what == "control":
            self.dom.use(next(c for c in self.dom.current() if c["name"] == name))
        elif what == "friend":
            self.friend_open = name
        elif what == "quick":
            self.side_menu = f"quick_access/{name}"
        elif what == "library":
            self.library = name
        elif what == "search":
            self.show("search")
        elif what == "game page":
            self.show(f"game/{name}")
        elif what == "play":
            self.steam_launch(self.dom.page().split("/")[1])
        elif what == "section":
            self.show(f"{'/'.join(self.dom.page().split('/')[:2])}/{name.split()[0].lower()}")
        elif what == "page":
            self.show(name.lower())
        elif what == "game":
            self.game_menu_open = name == "Options"

    def text_edit(self, text="", mode="type", submit=False, field=""):
        out = super().text_edit(text, mode, submit)
        if "search" in self.dom.page():
            self.searched["store" if self.dom.page().startswith("store") else "library"] = self.field
        return out

    def keyboard_press(self, keys):
        out = super().keyboard_press(keys)
        if {"esc", "escape", "b"} & set(re.split(r"[\s,]+", str(keys).lower())):
            self.steam_back()
        return out

    def screen_operate(self, goal):
        """A stand-in for the screen agent: it finds what the goal names on Steam's pages, one part after the other."""
        self.screen_tasks.append(goal)
        did = []
        for part in re.split(r"\band then\b|\bthen\b|\band\b|[,;.]", goal.lower()):
            words = set(_norm(part).split())
            tab = next((t for t in sorted(self.dom.tabs, key=len, reverse=True) if set(_norm(t).split()) <= words), None)
            if tab and ("settings" in words or self.dom.tab):
                self.dom.open_tab(tab)
                did.append(tab)
            best = max(self.dom.current(), default=None, key=lambda c: self._fit(c["name"], words))
            if best and self._fit(best["name"], words) >= 0.6:
                want = False if words & {"off", "disable"} else True if words & {"on", "enable"} else None
                if best["role"] != "checkbox" or want is None or self.values[best["key"]] != want:
                    self.dom.use(best)
                did.append(best["name"])
        if not did:
            return {"ok": False, "message": "I couldn't find that on the screen."}
        return {"ok": True, "message": f"Did it: {', '.join(did)}."}

    @staticmethod
    def _fit(name: str, words: set) -> float:
        own = set(_norm(name).split())
        return len(own & words) / len(own) if own else 0.0

    # ---- wiring
    def snapshot(self, last_result=None):
        from voicepilot.agent import state

        snap = {"session": "gamescope", "focused": {"app": self.focused}, "steam_page": state._steam_page(),
                "running_game": self.running or None,
                "audio": {"output": self.sink, "volume": f"{self.volume}%", "muted": self.muted}, "local_time": state.clock()}
        return {k: v for k, v in snap.items() if v}

    def __enter__(self):
        self._page_patches = self.dom.patches()
        for p in self._page_patches:
            p.start()
        super().__enter__()
        self.values_before, self.tune_before = dict(self.values), dict(self.tune)
        remember(self.thread)
        return self

    def __exit__(self, *exc):
        super().__exit__(*exc)
        for p in reversed(self._page_patches):
            p.stop()
