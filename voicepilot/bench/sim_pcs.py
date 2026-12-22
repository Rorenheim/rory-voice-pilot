"""Twelve simulated PCs, so a request can't pass only because Rory knows one of them by heart.

They differ in games, friends, sound and Bluetooth devices, screen, system and in Steam itself: settings are renamed,
moved or missing, and on some PCs what Rory last scanned is out of date. Every screen, button and window belongs to
bench/simworld.py, sim_steam.py and sim_apps.py. The last four PCs are only for the blind part.

    with world("attic", muted=True) as w: ...
    w.key("Display/Enable HDR")  # what that setting is called on this PC
"""

from __future__ import annotations

import copy
import os
from unittest import mock

from voicepilot.bench import sim_steam, simworld
from voicepilot.bench.sim_apps import App
from voicepilot.bench.sim_steam import GameModeWorld
from voicepilot.bench.simworld import SimWorld

TV, HEADSET, SPEAKER, MONITOR, DECK = ("tv hdmi television screen", "headset headphones earbuds buds earphones cans",
                                       "speaker speakers stereo soundbar", "monitor displayport display", "handheld internal built speakers")


def _pc(games, friends, sinks, *, session="gamescope", os_name="Nobara 44", bt=(), nearby=("JBL Flip 6",), hz=(60, 120), res=("3840x2160", "2560x1440", "1920x1080"),
        hdr=True, vrr=True, collections=None, apps=("Firefox", "Discord", "Spotify"), network="Homebase", rename=None, move=None, gone=(), stale=False, gpu="Radeon RX 7900 XT"):
    return {"games": games, "friends": friends, "sinks": sinks, "session": session, "os": os_name, "bt": dict(bt), "nearby": list(nearby), "hz": hz, "res": res,
            "hdr": hdr, "vrr": vrr, "collections": collections or {"Couch Co-op": games[:1]}, "apps": list(apps), "network": network,
            "steam": {"rename": rename or {}, "move": move or {}, "gone": tuple(gone), "stale": stale}, "gpu": gpu}


PCS = {
    # ---- for tuning
    "livingroom": _pc(["Gris", "Portal 2", "Elden Ring", "Overcooked! 2", "Balatro", "No Man's Sky", "Hollow Knight"], ["Ruben", "Tess", "Omar", "Lin"],
                      {"LG OLED C3 (HDMI)": TV, "Jabra Elite 8": HEADSET, "Edifier R1280": SPEAKER}, bt={"Jabra Elite 8": False, "8BitDo Ultimate": True},
                      collections={"Party games": ["Overcooked! 2"], "Short ones": ["Gris", "Balatro"]}),
    "attic": _pc(["Doom Eternal", "Terraria", "Disco Elysium", "Rocket League", "Vampire Survivors", "Subnautica"], ["Priya", "Tom", "Tomasz", "Ellie"],
                 {"Samsung Q80 (HDMI)": TV, "SteelSeries Arctis 7": HEADSET, "Sonos Beam": SPEAKER}, bt={"Sonos Beam": True, "Xbox Wireless Controller": True},
                 os_name="Bazzite 43", hz=(60, 100, 120, 144), network="Attic-5G",
                 rename={"Display/Enable HDR": "High Dynamic Range", "Audio/Enable UI sounds": "Interface sounds", "Power/Sleep after": "Suspend when idle for"}),
    "handheld": _pc(["Dave the Diver", "Hades II", "Tunic", "Into the Breach", "Dredge", "Cult of the Lamb"], ["Jo", "Marek", "Aiko"],
                    {"Built-in Speakers": DECK, "Sony WF-1000XM5": HEADSET}, bt={"Sony WF-1000XM5": False}, os_name="SteamOS 3.8",
                    hz=(40, 60, 90), res=("1280x800", "1920x1080"), hdr=False, vrr=True, network="Pixel Hotspot", gpu="AMD Van Gogh"),
    "bedroom": _pc(["Stray", "It Takes Two", "Unpacking", "Forza Horizon 5", "Inside", "Among Us"], ["Kim", "Dario", "Fatima", "Kimberly"],
                   {"Hisense 50U7 (HDMI)": TV, "AirPods Pro": HEADSET}, bt={"AirPods Pro": False, "DualSense": True, "Bose QC45": False}, nearby=("Pro Controller", "8BitDo SN30"),
                   os_name="SteamOS 3.8", hz=(60,), hdr=True, vrr=False, network="FRITZ!Box 7590",
                   move={"Accessibility/Reduce Motion": "Display", "Audio/Enable UI sounds": "Notifications"}, stale=True),
    "studio": _pc(["Factorio", "Satisfactory", "Outer Wilds", "Deep Rock Galactic", "Slay the Princess", "The Witness"], ["Nils", "Greta", "Hugo"],
                  {"Dell U2723QE (DisplayPort)": MONITOR, "Beyerdynamic DT 770": HEADSET, "Yamaha HS5": SPEAKER}, bt={"Keychron K3": True},
                  hz=(60, 75), res=("3840x2160", "2560x1440"), hdr=False, vrr=False, os_name="Bazzite 43", network="studio",
                  gone=("Display/Enable HDR", "Accessibility/Mono Audio"), rename={"Notifications/Show Notification Toasts...": "Pop-up notifications"}),
    "familyroom": _pc(["Lego City Undercover", "Moving Out", "Rayman Legends", "A Short Hike", "Sonic Mania", "The Witcher 2", "The Witcher 3"], ["Papa", "Oma", "Ben", "Clara"],
                      {"Philips 65OLED (HDMI)": TV, "JBL Bar 500": SPEAKER, "Logitech G435": HEADSET}, bt={"Logitech G435": False, "DualShock 4": True},
                      collections={"Kids": ["Lego City Undercover", "A Short Hike"], "Grown-ups": ["The Witcher 3"]}, network="WLAN-Familie",
                      rename={"Display/Schedule Night Mode": "Warm colours in the evening"}, stale=True),
    "workdesk": _pc(["Civilization VI", "RimWorld", "Cities: Skylines", "Against the Storm", "Hitman 3"], ["Sven", "Rosa", "Imani"],
                    {"ASUS ProArt (DisplayPort)": MONITOR, "Shure Aonic 50": HEADSET, "Creative Pebble": SPEAKER}, session="desktop", bt={"Shure Aonic 50": False, "MX Master 3": True},
                    apps=("Firefox", "Discord", "Thunderbird", "Dolphin", "Konsole", "GIMP"), hdr=False),
    "gnomebox": _pc(["Half-Life 2", "Undertale", "Braid", "FTL: Faster Than Light", "XCOM 2"], ["Wei", "Anouk", "Pete"],
                    {"Eizo EV2795 (DisplayPort)": MONITOR, "HyperX Cloud II": HEADSET}, session="desktop", os_name="Bazzite 43 (GNOME)", bt={"Magic Trackpad": True},
                    apps=("Google Chrome", "Slack", "Files", "Spotify", "Terminal"), hdr=False, vrr=False),
    # ---- only for the blind part
    "loft": _pc(["Returnal", "Bastion", "Ori and the Will of the Wisps", "Risk of Rain 2", "Spiritfarer", "Control"], ["Yara", "Felix", "Mo", "Felicia"],
                {"Sony Bravia XR (HDMI)": TV, "Marshall Major V": HEADSET, "KEF LSX": SPEAKER}, bt={"Marshall Major V": False, "DualSense Edge": True}, hz=(60, 120),
                collections={"Relaxing": ["Spiritfarer"], "Hard as nails": ["Returnal"]}, network="loft-net",
                rename={"Accessibility/Reduce Motion": "Fewer animations", "Display/Enable Adaptive Brightness": "Automatic brightness"}, stale=True),
    "camper": _pc(["Slime Rancher", "Papers, Please", "Loop Hero", "Donut County", "Chants of Sennaar"], ["Iris", "Bo", "Quentin"],
                  {"Internal Speakers": DECK, "Pixel Buds A": HEADSET}, bt={"Pixel Buds A": False, "Nothing Ear": False}, nearby=("Stadia Controller", "GuliKit King Kong"),
                  os_name="SteamOS 3.8", hz=(45, 60), res=("1280x800",), hdr=False, vrr=False, network="Campsite", gpu="AMD Sephiroth"),
    "basement": _pc(["Mortal Kombat 1", "Street Fighter 6", "Tekken 8", "Castle Crashers", "Broforce", "Resident Evil 2", "Resident Evil 4"], ["Deniz", "Lola", "Gus", "Sana"],
                    {"Epson EH-TW7100 (HDMI)": TV + " projector beamer", "Razer Kraken": HEADSET, "Denon AVR": SPEAKER + " receiver amp"}, bt={"Denon AVR": True, "Hori Fighting Stick": True},
                    os_name="Bazzite 43", hz=(60,), hdr=True, vrr=False, network="cellar",
                    move={"Notifications/Show Notification Toasts...": "In Game"}, rename={"Power/Dim display after": "Darken the screen after"}, gone=("Audio/Enable UI sounds",)),
    "dorm": _pc(["Valheim", "Phasmophobia", "Stellaris", "Papers, Please", "Lethal Company"], ["Ash", "Noa", "Theo", "Noah"],
                {"AOC 27G2 (DisplayPort)": MONITOR, "Corsair HS80": HEADSET, "Logitech Z207": SPEAKER}, session="desktop", bt={"Corsair HS80": False},
                apps=("Brave Browser", "Discord", "Obsidian", "Dolphin", "VLC"), hdr=True, vrr=True, hz=(60, 144, 165)),
}
BLIND = ("loft", "camper", "basement", "dorm")
TUNING = tuple(p for p in PCS if p not in BLIND)


def _split(key: str) -> tuple[str, str]:
    return tuple(key.split("/", 1))


def _changes(steam: dict):
    """catalog -> (what Rory knows about this Steam, what is really there)."""
    from voicepilot.skills import steamdom

    def change(catalog: dict) -> tuple[dict, dict]:
        new = copy.deepcopy(catalog)
        tabs = {t["label"]: t["controls"] for t in new["tabs"]}
        for key in steam["gone"]:
            tab, name = _split(key)
            tabs[tab][:] = [c for c in tabs[tab] if steamdom.called(tab, c) != name]
        for key, label in steam["rename"].items():
            tab, name = _split(key)
            hits = [c for c in tabs[tab] if steamdom.called(tab, c) == name]
            assert hits, key
            for c in hits:
                c["label"] = label
        for key, to in steam["move"].items():
            tab, name = _split(key)
            hits = [c for c in tabs[tab] if steamdom.called(tab, c) == name]
            assert hits, key
            tabs[tab][:] = [c for c in tabs[tab] if c not in hits]
            tabs[to] += hits
        return (catalog if steam["stale"] else new), new
    return change


class _OnThisPc:
    """What every simulated PC adds to the shared simulator."""

    def _begin(self, name: str, app: str, state: dict) -> dict:
        pc = self.pc = dict(PCS[name])
        pc["friends"] = state.pop("_friends", pc["friends"])
        gear = [*pc["bt"], *(state.get("bluetooth") or {}), *(state.get("nearby") or ())]
        ids = [(str(7000 + 10 * i + 1000 * list(PCS).index(name)), g) for i, g in enumerate(pc["games"])]
        sinks = list(pc["sinks"])
        kinds = {**pc["sinks"], **{d: "controller gamepad pad" if any(w in d for w in ("Control", "Stick", "Dual", "8BitDo", "GuliKit")) else "keyboard mouse" if
                                   any(w in d for w in ("Keychron", "Master", "Trackpad")) else "headset headphones earbuds buds" for d in gear if d not in pc["sinks"]}}
        options = {**sim_steam.OPTIONS, "Output Device": sinks, "Input Device": [s for s in sinks if HEADSET == pc["sinks"][s]] + ["Webcam"],
                   "Resolution": list(pc["res"])}
        change = _changes(pc["steam"])
        self._pc_patches = [mock.patch.object(simworld, "GAMES", ids), mock.patch.object(sim_steam, "GAMES", ids), mock.patch.object(simworld, "APPS", pc["apps"] + ["Steam"]),
                            mock.patch.object(simworld, "FRIENDS", pc["friends"]), mock.patch.object(simworld, "SINKS", sinks), mock.patch.object(simworld, "KINDS", kinds),
                            mock.patch.object(sim_steam, "OPTIONS", options), mock.patch.object(sim_steam, "CHANGES", change)]
        for p in self._pc_patches:
            p.start()
        self.app = None
        state = {"sink": sinks[0], "bluetooth": dict(pc["bt"]), "nearby": list(pc["nearby"]), "network": pc["network"], "resolution": pc["res"][0],
                 "refresh": max(pc["hz"]), "hdr": False, "downloads": {pc["games"][1]: "downloading", pc["games"][2]: "queued"}, **state}
        if app:
            key, _, page = app.partition("/")
            self.app = App(key, page)
        return state

    def _end(self) -> None:
        for p in reversed(self._pc_patches):
            p.stop()

    def _game_row(self, i: int) -> dict:
        return {"last_played": 0 if i == len(self.pc["games"]) - 1 else 1797800000 - i * 86400, "minutes": 0 if i == len(self.pc["games"]) - 1 else 4000 - 300 * i}

    def steam_list_games(self, which="installed", limit=60):
        out = super().steam_list_games(which, limit)
        for row in out["games"]:
            row.update(self._game_row(self.pc["games"].index(row["name"])))
        return out

    def steam_list_friends(self, online_only=True):
        rows = [{"name": n, "state": "offline" if i == 1 else "online"} for i, n in enumerate(self.pc["friends"])]
        rows[0]["playing"] = self.pc["games"][3]
        return {"ok": True, "friends": [r for r in rows if not online_only or r["state"] == "online"]}

    def _tag(self, game, tag, on):
        return super()._tag(game, tag, on)

    def system_facts(self):
        return {"ok": True, "cpu": "AMD Ryzen 7", "gpu": self.pc["gpu"], "ram_gb": 32, "os": self.pc["os"]}

    def bluetooth_connect(self, device):
        name = simworld._pick(device, list(self.bluetooth))
        if not name:
            return {"ok": False, "error": f"no paired device matches {device}", "paired": list(self.bluetooth)}
        self.bluetooth[name] = True
        return self._ok(False, True, device=name)

    def audio_switch_output(self, device):
        name = simworld._pick(device, simworld.SINKS + [b["name"] for b in self.bluetooth_devices()["devices"] if b["audio"]])  # as the real one: a paired headset is connected first
        if not name:
            return {"ok": False, "error": f"no output device matches {device}", "devices": simworld.SINKS}
        if name in self.bluetooth:
            self.bluetooth[name] = True
        before, self.sink = self.sink, name
        return self._ok(before, name, message=f"Sound goes to {name}.")

    def audio_route_app(self, app, sink):
        self.routed = (app, simworld._pick(sink, simworld.SINKS))
        return {"ok": bool(self.routed[1])}

    # ---- the screen this PC has
    def _no(self, what: str) -> dict:
        return {"ok": False, "outcome": "unavailable", "reason": what}

    def gamescope_set_hdr(self, enabled):
        return super().gamescope_set_hdr(enabled) if self.pc["hdr"] or not enabled else self._no("this screen has no HDR")

    def gamescope_get_hdr_state(self):
        return {"ok": True, "supported": self.pc["hdr"], "enabled": self.hdr}

    def gamescope_set_vrr(self, enabled):
        return super().gamescope_set_vrr(enabled) if self.pc["vrr"] or not enabled else self._no("this screen has no variable refresh rate")

    def gamescope_get_modes(self):
        return {"ok": True, "current_hz": self.refresh, "refresh_rates": list(self.pc["hz"]), "resolutions": list(self.pc["res"])}

    def gamescope_set_refresh_rate(self, hz):
        if hz not in self.pc["hz"]:
            return self._no(f"this screen has no {hz} Hz mode; it has {', '.join(map(str, self.pc['hz']))}")
        return SimWorld.gamescope_set_refresh_rate(self, hz)

    def display_get(self):
        return {**super().display_get(), "hdr_supported": self.pc["hdr"], "modes": [f"{r}@{h}" for r in self.pc["res"] for h in self.pc["hz"]]}

    def display_set(self, resolution=None, refresh=None, hdr=None, scale=None, output=None):
        if hdr and not self.pc["hdr"]:
            return self._no("this screen has no HDR")
        if refresh and int(refresh) not in self.pc["hz"]:
            return self._no(f"this screen has no {refresh} Hz mode")
        return super().display_set(resolution, refresh, hdr, scale, output)

    def display_vrr(self, enabled):
        return super().display_vrr(enabled) if self.pc["vrr"] or not enabled else self._no("this screen has no variable refresh rate")

    # ---- an invented app in front: Rory's real tools for the screen run on its picture
    def _real(self, tool: str, *a, **k):
        from voicepilot.integrations import ui

        return getattr(ui, tool)(*a, **k)

    def _on_app(self) -> bool:
        return self.app is not None and self.focused == self.app.name

    def ui_look(self, question=""):
        return self._real("ui_look", question) if self._on_app() else super().ui_look(question)

    def ui_click(self, target, expect="", button="left"):
        return self._real("ui_click", target, expect, button) if self._on_app() else super().ui_click(target, expect, button)

    def ui_type(self, text="", field="", mode="type", submit=False):
        return self._real("ui_type", text, field, mode, submit) if self._on_app() else super().ui_type(text, field, mode, submit)

    def ui_key(self, keys):
        return self._real("ui_key", keys) if self._on_app() else super().ui_key(keys)

    def ui_scroll(self, direction, amount=5):
        return self._real("ui_scroll", direction, amount) if self._on_app() else super().ui_scroll(direction, amount)

    def text_edit(self, text="", mode="type", submit=False, field=""):
        if not self._on_app():
            return super().text_edit(text, mode, submit)
        from voicepilot.integrations import fields

        there = [c for c in self.app.controls() if c["kind"] == "field"]  # what the real tool gets from the accessibility bus
        rows = [fields.Field(n, c["label"], bool(fields._SEARCH.search(c["label"])), c["label"] == self.app.field,
                             w=c["box"][2] - c["box"][0]) for n, c in enumerate(there)]
        found, question = fields.choose(rows, field, submit)
        if found is None:
            return {"ok": False, "reason": question or "I can't find a text field here"}
        self.app.field = found.name
        return self.app.edit(text, mode, submit)

    def keyboard_type(self, text, submit=False):
        return self.app.edit(text, "type", submit) if self._on_app() else super().keyboard_type(text, submit)

    def keyboard_press(self, keys):
        if not self._on_app():
            return super().keyboard_press(keys)
        from voicepilot.integrations import input_tools

        pressed = [k for k in input_tools._keys(keys) if self.app.key(k)]
        return {"ok": bool(pressed), "pressed": pressed}

    def text_focused(self):
        return {"ok": True, "known": True, "text_field": bool(self.app.field), "password": False,
                "text": self.app.values.get(self.app.field, "")} if self._on_app() else super().text_focused()

    def screen_operate(self, goal):
        if not self._on_app():
            return super().screen_operate(goal)
        from voicepilot.skills import agent

        ok, message = agent.run(goal, None)
        return {"ok": bool(ok), "message": message}

    def game_change(self, goal, game=""):
        return self.screen_operate(goal) if self._on_app() else super().game_change(goal, game)

    def kwin_find_ui_elements(self, query="", **_more):
        """The accessibility tree of the app in front (KDE desktop)."""
        said = set(simworld._norm(query).split())
        rows = self.app.tree() if self._on_app() else []
        return {"ok": True, "elements": [r for r in rows if not said or said & set(simworld._norm(r["name"]).split())]}

    def _for_app(self) -> list:
        """The machine under the real screen tools: this app's picture and hands, a temporary folder, no web, no waiting."""
        if self.app is None:
            return []
        from voicepilot.core import config
        from voicepilot.integrations import input_tools

        clock = mock.MagicMock(sleep=lambda _s: None)
        app, tmp = self.app, self._tmp
        real_hints = os.path.join(tmp, "hints")
        return [mock.patch("voicepilot.perceive.screen.save", lambda path: (app.picture().save(path, "PNG"), path)[1]),
                mock.patch("voicepilot.perceive.screen.without_pill", lambda image: image),
                mock.patch("voicepilot.perceive.screen.session", lambda: self.session),
                mock.patch.object(config, "RUNTIME_DIR", tmp), mock.patch.object(config, "HINTS_DIR", real_hints),
                mock.patch("voicepilot.control.uinput.devices", app), mock.patch("voicepilot.skills.agent.devices", app),
                mock.patch("voicepilot.integrations.text_focus.text_edit", app.edit), mock.patch("voicepilot.integrations.ui.time", clock),
                mock.patch("voicepilot.integrations.ui._logical_size", lambda: (1920.0, 1080.0)),
                mock.patch("voicepilot.skills.agent.SETTLE_S", 0.0), mock.patch("voicepilot.core.tasks.CancelToken.sleep", lambda t, _s: t.check()),
                mock.patch("voicepilot.skills.agent._windows", lambda: f"* {self.focused}"), mock.patch("voicepilot.skills.agent._steam_page", lambda: ""),
                mock.patch("voicepilot.skills.agent._steam_controls", lambda: {}),
                mock.patch("voicepilot.skills.research.how_to", lambda *_a, **_k: {"steps": []}), mock.patch("voicepilot.core.llm.unload", lambda *_a: None),
                mock.patch.object(input_tools, "focused_window", lambda: {"cls": self.focused, "caption": self.focused})]

    def __enter__(self):
        super().__enter__()
        self._app_patches = self._for_app()
        for p in self._app_patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._app_patches):
            p.stop()
        try:
            super().__exit__(*exc)
        finally:
            self._end()

    def environment(self):
        return {**super().environment(), "apps": list(self.pc["apps"])}

    # ---- for the goals
    def key(self, key: str) -> str:
        """A setting's place and name on this PC. key = where the crawled Steam has it."""
        steam = self.pc["steam"]
        tab, name = _split(key)
        if key in steam["move"]:
            tab = steam["move"][key]
        return f"{tab}/{steam['rename'].get(key, name)}"

    def vals(self) -> dict:
        """Steam's settings that changed."""
        return {k: v for k, v in getattr(self, "values", {}).items() if v != self.values_before.get(k)}

    def tuned(self) -> dict:
        return {k: v for k, v in self.tune.items() if v != self.tune_before.get(k)}

    def _state(self) -> dict:
        out = super()._state()
        out.pop("app", None)
        if self.app is not None:
            out["app"] = {**self.app.changed(), **{f"sent {k}": v for k, v in self.app.submitted.items()}}
        return out


HIDDEN = frozenset({"pc", "app", "_pc_patches", "_app_patches", "tune_before", "values_before"})


class TvPc(_OnThisPc, GameModeWorld):
    not_state = GameModeWorld.not_state | HIDDEN

    def __init__(self, pc: str, app: str = "", **state):
        state = self._begin(pc, app, state)
        try:
            tune = state.pop("tune", {})
            settings = {self.key(k): v for k, v in (state.pop("settings", None) or {}).items()}
            super().__init__(before_tune=tune, settings=settings, **state)
            self.collections = copy.deepcopy(self.pc["collections"])
            self.notifications = [f"Your download of {self.pc['games'][1]} is paused", f"{self.pc['friends'][0]} sent you a message"]
            if self.app is not None:
                self.focused = self.app.name
                self.windows = ["Steam", self.app.name]
        except Exception:
            self._end()
            raise


class DesktopPc(_OnThisPc, SimWorld):
    not_state = SimWorld.not_state | HIDDEN

    def __init__(self, pc: str, app: str = "", **state):
        state = self._begin(pc, app, state)
        try:
            super().__init__(session="desktop", **{k: v for k, v in state.items() if k not in ("thread", "settings", "came_from", "focus")})
            self.thread = state.get("thread", ())
            self.values_before, self.tune_before = {}, dict(self.tune)
            if self.app is not None:
                self.windows.append(self.app.name)
                self.focused = self.app.name
        except Exception:
            self._end()
            raise

    def __enter__(self):
        super().__enter__()
        sim_steam.remember(self.thread)
        return self


def world(pc: str, **state):
    return (DesktopPc if PCS[pc]["session"] == "desktop" else TvPc)(pc, **state)


def roles(pc: str, n: int = 0) -> dict:
    """Words for "the headset", "a game" and so on, as this PC's owner would say them. n varies the choice."""
    p = PCS[pc]
    kind = {v: k for k, v in p["sinks"].items()}
    games = p["games"]
    out = {"game": games[n % len(games)], "other": games[(n + 2) % len(games)], "third": games[(n + 3) % len(games)],
           "friend": p["friends"][n % len(p["friends"])], "headset": kind.get(HEADSET, ""), "speakers": next((s for s, k in p["sinks"].items() if k.startswith("speaker")), ""),
           "screen": next(iter(p["sinks"])), "app": p["apps"][n % len(p["apps"])], "browser": p["apps"][0],
           "collection": list(p["collections"])[n % len(p["collections"])], "hz": min(p["hz"]), "network": p["network"]}
    out["pad"] = next((d for d in p["bt"] if any(w in d for w in ("Control", "8BitDo", "Dual", "Stick"))), "")
    return out
