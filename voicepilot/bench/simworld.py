"""A simulated PC: every tool that acts or reads the machine is replaced by one that works on plain Python state.

Why it exists: a dry run that only records calls cannot tell whether a chain of steps ended up right, and a dry
run that lets "read" tools through can still move the real mouse. Here nothing reaches the real PC (virtual
input devices are replaced too), later steps see what earlier steps did, and a task is scored by the state it
leaves behind, so any route that gets there passes.

    with SimWorld(running="Cuphead") as w:
        engine.run("mute the pc", "bench", CancelToken())
        assert w.muted
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import tempfile
from unittest import mock

GAMES = [("268910", "Cuphead"), ("1422450", "Deadlock"), ("2868840", "Slay the Spire 2"),
         ("1086940", "Baldur's Gate 3"), ("1145360", "Hades"), ("413150", "Stardew Valley"),
         ("311690", "Enter the Gungeon"), ("292030", "The Witcher 3: Wild Hunt")]
APPS = ["Google Chrome", "Discord", "Dolphin", "Spotify", "Telegram", "Konsole", "Steam"]
FRIENDS = ["Alex", "Sam", "Jordan", "Mika", "Noor"]
SINKS = ["TV (HDMI)", "USB Headset", "Desk Speakers", "Pixel Buds Pro"]

# Screens for the click tools: page -> {"elements": [...], "clicks": {label: next page or ""}}
PAGES = {
    "desktop": {"elements": ["Trash", "Home"], "clicks": {}},
    "news site": {"elements": ["We value your privacy", "Accept all", "Reject all", "Top stories"],
                  "clicks": {"accept all": "news site clean", "reject all": "news site rejected"}},
    "news site clean": {"elements": ["Top stories", "Sport", "Subscribe"], "clicks": {"sport": "sport page"}},
    "news site rejected": {"elements": ["Top stories", "Sport", "Subscribe"], "clicks": {"sport": "sport page"}},
    "sport page": {"elements": ["Sport", "Football results", "Home"], "clicks": {"home": "news site clean"}},
    "update dialog": {"elements": ["A new version is available", "Update now", "Remind me later"],
                      "clicks": {"update now": "updating", "remind me later": "desktop"}},
    "updating": {"elements": ["Updating..."], "clicks": {}},
    "YouTube": {"elements": ["Guide", "Search [field]", "Home", "Shorts"], "clicks": {}},
    "Google": {"elements": ["Search [field]", "Images", "Sign in"], "clicks": {}},
    "Steam store": {"elements": ["Your store", "search the store [field]", "New releases"], "clicks": {}},
    "text editor": {"elements": ["File", "Edit"], "clicks": {}},
}


KINDS: dict[str, str] = {}  # device -> other words for it; empty = the names above are all there is


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _pick(said, options):
    """The option the words mean: exact, contained, or sharing a word."""
    s = _norm(said)
    if not s:
        return None
    for o in options:
        if _norm(o) == s:
            return o
    for o in options:
        if s in _norm(o) or _norm(o) in s:
            return o
    words = set(s.split()) - {"the", "my", "a", "app", "browser", "window"}
    best = max(options, key=lambda o: len(words & set(_norm(o).split())), default=None)
    if best and words & set(_norm(best).split()):
        return best
    if KINDS:
        hits = [o for o in options if words & set(KINDS.get(o, "").split())]
        return hits[0] if hits else None
    alias = {"browser": "Google Chrome", "chrome": "Google Chrome", "file manager": "Dolphin", "files": "Dolphin",
             "terminal": "Konsole", "tv": "TV (HDMI)", "hdmi": "TV (HDMI)", "television": "TV (HDMI)",
             "headset": "USB Headset", "headphones": "USB Headset", "speakers": "Desk Speakers",
             "earbuds": "Pixel Buds Pro", "buds": "Pixel Buds Pro"}
    hit = alias.get(s) or next((v for k, v in alias.items() if k in s.split()), None)
    return hit if hit in options else None


_IN_GAMES = re.compile(r"audio|volume|music|sound|voice|v-?sync|graphic|quality|resolution|fps|frame|blur|hdr|texture|shadow|"
                       r"bright|gamma|subtitle|sensitiv|invert|bind|button|key|jump|vibrat|language|difficult|anti|fov|field of view|"
                       r"window|fullscreen|crosshair|hud", re.I)


class SimWorld:
    not_state: frozenset = frozenset()  # attributes that are no part of the PC's state

    def __init__(self, session: str = "desktop", running: str = "", page: str = "desktop", windows=(),
                 fail: dict | None = None, **state):
        self.session, self.page = session, page
        self.running = running
        self.windows = list(windows) or ["Steam"]
        self.focused = self.windows[-1]
        self.fail = dict(fail or {})        # internal tool name (or "*") -> reason every change fails with
        self.fail_once = dict(state.pop("fail_once", None) or {})  # nothing was sent, it works the second time
        self.lost_once = dict(state.pop("lost_once", None) or {})  # it happened, but the answer never came
        self.volume, self.muted, self.sink = 50, False, "TV (HDMI)"
        self.app_volume, self.app_muted = {}, {}
        self.bluetooth = {"Pixel Buds Pro": False, "Xbox Wireless Controller": True}
        self.nearby = ["JBL Flip 6"]        # in pairing mode, not paired yet
        self.resolution, self.refresh, self.hdr, self.scale = "3840x2160", 120, True, 1.0
        self.tune = {}                      # fps_limit, vrr, night_mode, ...
        self.steam_page, self.steam_settings, self.launch_options, self.compat = "", [], {}, {}
        self.downloads = {"Hades": "downloading", "Stardew Valley": "queued"}
        self.offline = False
        self.moved, self.steam_menu, self.discord, self.routed = None, "", "", None
        self.big_picture = False
        self.library_tags, self.shortcuts, self.invited = {}, [], []
        self.controller_on, self.wifi, self.network, self.switched_to, self.screenshots = True, True, "Homebase", "", 0
        self.notes, self.shown_note = {}, None
        self.reminders, self.events, self.drafts, self.sent = [], [], [], []
        self.field, self.media, self.track = "", "", 1  # text in the active field; playing/paused/"" = no player
        self.typed, self.keys, self.urls, self.searches = [], [], [], []
        self.launched, self.closed, self.clicked = [], [], []
        self.uninstalled, self.verified, self.installed_asked, self.power = [], [], [], []
        self.game_settings, self.game_menu_open, self.prefs, self.screen_tasks = [], False, [], []
        self.mail = [("Alex", "Deadlock beta", "The beta starts on Friday at 6 pm."),
                     ("Getsafe", "Invoice", "Your invoice for December is ready.")]
        self.timer, self.profiles, self.scenes = None, {}, {}  # live in Rory's database, see _saved()
        self.before = []                    # (tool, args) the user's last request did
        for k, v in state.items():
            if not hasattr(self, k):
                raise AttributeError(f"SimWorld has no {k}")
            setattr(self, k, v)
        self.calls: list[tuple[str, dict]] = []
        self.start = None

    # ---- helpers
    def _store(self, term):
        return [{"type": "app", "name": term.title(), "id": 424242,
                 "price": {"currency": "EUR", "initial": 2450, "final": 2450}}]

    def _ok(self, before=None, after=None, **more):
        return {"ok": True, "before": before, "after": after, "verified": True, **more}

    def _game(self, name):
        return _pick(name, [n for _, n in GAMES])

    def changed(self) -> list[str]:
        """Which parts of the state differ from the start."""
        return [k for k, v in self._state().items() if v != self.start.get(k)]

    def _state(self) -> dict:
        self._saved()
        skip = {"before", "calls", "start", "fail", "fail_once", "lost_once", "focused", "_patches", "_tmp", "_old_db"} | self.not_state
        return {k: copy.deepcopy(v) for k, v in vars(self).items() if k not in skip}

    def _saved(self) -> None:
        """Bring what Rory keeps in its database (sleep timer, settings per game, scenes) into this object."""
        from voicepilot.agent import scenes, store
        from voicepilot.core import watchers

        if not store.DB_PATH.startswith(getattr(self, "_tmp", None) or "\0"):
            return  # not running (any more): keep what was seen last
        row = watchers.pending()
        minutes = round((row["due"] - row["created"]) / 60) if row and row["due"] else "downloads"
        self.timer = (row["action"], minutes) if row else None
        self.profiles = {p.pop("game"): {k: v for k, v in p.items() if k != "appid"} for p in watchers.profiles()}
        self.scenes = {s["name"].lower(): s["steps"] for s in scenes.every()}

    def _prepare(self) -> None:
        """The world as it was when the request comes in: saved things, and what the last request did."""
        from voicepilot import capabilities
        from voicepilot.agent import engine, store
        from voicepilot.core import watchers
        from voicepilot.core.tasks import CancelToken

        for name, steps in self.scenes.items():
            store.execute("INSERT INTO scenes (name, steps, created) VALUES (?,?,?)", name, store.dumps(steps), store.now())
        for appid, name in GAMES:
            if name in self.profiles:
                watchers.set_profile(appid, name, self.profiles[name])
        if self.timer:
            store.execute("INSERT INTO power_timers (action, due, created) VALUES (?,?,?)", self.timer[0],
                          store.now() + self.timer[1] * 60, store.now())
        if self.before:
            task = engine.create("the request before", "bench")
            for i, (name, args) in enumerate(self.before):
                step = store.execute("INSERT INTO steps (task_id, idx, goal, status, tool, args) VALUES (?,?,?,?,?,?)", task, i,
                                     name, "done", name, store.dumps(args))
                engine._run_tool(task, {"id": step, "idx": i}, capabilities.CAPS[name], args, CancelToken(), None, {})
            store.execute("UPDATE tasks SET status='done', finished=? WHERE id=?", store.now(), task)
        self.calls.clear()

    # ---- the tools: one method per internal tool, named like it
    def steam_launch(self, game):
        name = self._game(game)
        if not name:
            return {"ok": False, "error": f"no installed game matches {game}"}
        self.running = name
        self.launched.append(name)
        return self._ok("not running", "running", message=f"{name} is starting.")

    def steam_close(self, game=""):
        name = self._game(game) if game else self.running
        if not self.running or name != self.running:
            return {"ok": False, "error": f"{name or 'no game'} is not running"}
        self.closed.append(name)
        self.running = ""
        return self._ok("running", "not running", message=f"{name} is closed.")

    def game_close_current(self):
        return self.steam_close()

    def game_status(self, game):
        name = self._game(game)
        return {"ok": bool(name), "game": name, "installed": bool(name), "running": name == self.running}

    def app_start(self, name):
        said, name = name, _pick(name, APPS)
        if not name:
            return {"ok": False, "message": f"I can't find an app called {said}."}
        if name not in self.windows:
            self.windows.append(name)
        self.focused = name
        return {"ok": True, "message": f"Opening {name}."}

    def window_action(self, action, name=""):
        app = name
        if action == "minimize" and not app:
            self.focused = ""
            self.windows = ["(minimized) " + w for w in self.windows]
            return {"ok": True, "message": "Minimized everything."}
        name = _pick(app, self.windows)
        if not name:
            return {"ok": False, "message": f"No {app} window is open."}
        if action == "close":
            self.windows.remove(name)
            self.focused = self.windows[-1] if self.windows else ""
        elif action == "minimize":
            self.windows[self.windows.index(name)] = "(minimized) " + name
        else:
            self.focused = name
        return {"ok": True, "message": f"{action.capitalize()}d {name}."}

    def desktop_windows(self):
        return {"ok": True, "windows": self.windows, "focused": self.focused}

    def gamescope_focus_app(self, app):
        running = [n for n in ("Steam", self.running) if n and n.lower() == str(app).lower()]
        if running:  # the real one brings what runs to the front
            self.focused = running[0]
            return {"ok": True, "message": f"{running[0]} is in front."}
        return self.app_start(app)

    def gamescope_list_apps(self):
        return {"ok": True, "apps": [{"name": n} for n in ("Steam", self.running) if n], "focused": self.running}

    def steam_open_page(self, page, tab=""):
        self.steam_page = f"{page}/{tab}" if tab else page
        self.focused = "Steam"
        return {"ok": True, "message": f"Opening Steam {self.steam_page}."}

    def steam_open_game_page(self, game, section="page"):
        self.steam_page = f"{self._game(game) or game}/{section}"
        return {"ok": True, "message": f"Opening {self.steam_page}."}

    def steam_open_controller_config(self, game):
        return self.steam_open_game_page(game, "controller")

    def steam_set_setting(self, request):
        self.steam_settings.append(request)
        return self._ok("off", request, message=f"Changed: {request}.")

    def steam_get_downloads(self):
        return {"ok": True, "active": "downloading" in self.downloads.values(),
                "items": [{"game": g, "state": s, "queue_index": -1 if s == "done" else i, "active": s == "downloading", "paused": s == "paused", "completed": s == "done",
                           "percent": 100 if s == "done" else 40} for i, (g, s) in enumerate(self.downloads.items())]}

    def game_hours(self, game):
        name = self._game(game)
        return {"ok": True, "hours": {"Hades": 23.5, "Cuphead": 10, "Stardew Valley": 53}.get(name)}

    def _download(self, game, state):
        name = self._game(game)
        if name not in self.downloads and state != "queued":
            return {"ok": False, "error": f"{game} is not in the download queue"}
        before = self.downloads.get(name)
        if state == "removed":
            self.downloads.pop(name)
        else:
            self.downloads[name] = state
        return self._ok(before, state)

    def steam_pause_download(self, game):
        return self._download(game, "paused")

    def steam_resume_download(self, game):
        return self._download(game, "downloading")

    def steam_queue_download(self, game):
        return self._download(game, "queued")

    def steam_remove_download(self, game):
        return self._download(game, "removed")

    def steam_pause_all_downloads(self, paused=True):
        self.downloads = {g: "paused" if paused else "downloading" for g in self.downloads}
        return self._ok(None, "paused" if paused else "downloading")

    def steam_set_launch_options(self, game, options):
        self.launch_options[self._game(game)] = options
        return self._ok("", options)

    def steam_set_compat_tool(self, game, tool):
        self.compat[self._game(game)] = tool
        return self._ok("default", tool)

    def steam_list_compat_tools(self):
        return {"ok": True, "tools": ["Proton Experimental", "Proton 10.0-3", "GE-Proton10-25"]}

    def steam_get_game(self, game):
        name = self._game(game)
        return {"ok": bool(name), "name": name, "installed": bool(name), "running": name == self.running,
                "compat_tool": self.compat.get(name, "Proton Experimental"), "playtime_hours": 12}

    def steam_list_games(self, which="installed", limit=60):
        rows = [{"appid": a, "name": n, "minutes": 0 if n == "Stardew Valley" else 600 + i,
                 "last_played": 0 if n == "Stardew Valley" else 1790000000 - i * 86400, "installed": True}
                for i, (a, n) in enumerate(GAMES)]
        if which == "running":
            rows = [r for r in rows if r["name"] == self.running]
        return {"ok": True, "count": len(rows), "games": rows}

    def steam_open_store_page(self, appid):
        self.steam_page = f"store/{appid}"
        return {"ok": True, "opened": "store"}

    def steam_list_install_folders(self):
        return {"ok": True, "folders": [{"index": 0, "path": "/home/user/Steam", "free": 95e9, "games": 3},
                                        {"index": 1, "path": "/mnt/games/Steam", "free": 521e9, "games": 9}]}

    def steam_move_install(self, game, folder_index):
        self.moved = (self._game(game), folder_index)
        return {"ok": True, "game": self.moved[0]}

    def steam_open_menu(self, which="quick_access"):
        self.steam_menu = which
        return {"ok": True}

    def discord_voice(self, action, room=""):
        self.discord = action
        return {"ok": True}

    def audio_route_app(self, app, sink):
        self.routed = (app, _pick(sink, ["TV (HDMI)", "USB Headset", "Desk Speakers"]))
        return {"ok": bool(self.routed[1])}

    def steam_set_offline(self, offline=True):
        before, self.offline = self.offline, bool(offline)
        return self._ok(before, self.offline)

    def steam_uninstall(self, game):
        self.uninstalled.append(self._game(game))
        return self._ok("installed", "not installed")

    def steam_verify_files(self, game):
        self.verified.append(self._game(game))
        return self._ok(None, "verifying")

    def steam_install(self, game):
        self.installed_asked.append(game)
        return {"ok": True, "message": "The install dialog is open."}

    def steam_list_friends(self, online_only=True):
        return {"ok": True, "friends": [{"name": "Alex", "state": "online", "playing": "Deadlock"},
                                        {"name": "Mika", "state": "online"}] + ([] if online_only else
                                                                                [{"name": "Sam", "state": "offline"}])}

    def steam_send_message(self, friend, text):
        name = _pick(friend, FRIENDS)
        if not name:
            return {"ok": False, "error": f"no friend called {friend}"}
        self.sent.append((name, text))
        return self._ok(None, text)

    def steam_set_favorite(self, game, favorite=True):
        return self._tag(game, "favorite", favorite)

    def steam_set_hidden(self, game, hidden=True):
        return self._tag(game, "hidden", hidden)

    def _tag(self, game, tag, on):
        name = self._game(game)
        if not name:
            return {"ok": False, "error": f"no game matches {game}"}
        tags = self.library_tags.setdefault(name, [])
        if on and tag not in tags:
            tags.append(tag)
        elif not on and tag in tags:
            tags.remove(tag)
        return self._ok(not on, on)

    def steam_set_auto_update(self, game, when="always"):
        self.library_tags.setdefault(self._game(game), []).append(f"update {when}")
        return self._ok("always", when)

    def steam_get_progress(self, game):
        return {"ok": True, "game": self._game(game), "hours_played": 42.5, "last_played": "2026-12-19",
                "achievements": {"unlocked": 17, "total": 49, "latest": ["Escaped"]}}

    def steam_add_shortcut(self, app):
        name = _pick(app, APPS)
        if not name:
            return {"ok": False, "error": f"no installed app is called {app}"}
        self.shortcuts.append(name)
        return self._ok(None, name)

    def steam_invite_to_game(self, friend, game=""):
        name = _pick(friend, FRIENDS)
        if not name:
            return {"ok": False, "error": f"no friend called {friend}"}
        self.invited.append(name)
        return {"ok": True, "friend": name}

    def steam_get_controllers(self):
        return {"ok": True, "controllers": ["DualSense Wireless Controller"]}

    def steam_turn_off_controller(self):
        self.controller_on = False
        return {"ok": True, "verified": None}

    def steam_identify_controller(self):
        return {"ok": True, "verified": None}

    def steam_open_big_picture(self):
        self.big_picture = True
        return self._ok(False, True)

    def steam_exit_big_picture(self):
        self.big_picture = False
        return self._ok(True, False)

    def steam_check_for_updates(self):
        return {"ok": True, "message": "Steam is up to date."}

    def steam_restart_steam(self):
        self.power.append("restart steam")
        return {"ok": True}

    def network_status(self):
        return {"ok": True, "online": True, "connected": [{"kind": "wifi", "network": "Homebase"}], "wifi": "on"}

    def network_connect(self, network):
        self.network = network
        return self._ok("Homebase", network)

    def network_wifi(self, on):
        self.wifi = bool(on)
        return self._ok(not on, on)

    def session_switch(self, to):
        self.switched_to = to
        return {"ok": True, "verified": None}

    def display_screenshot(self):
        self.screenshots += 1
        return {"ok": True, "message": "Screenshot saved."}

    def display_vrr(self, enabled):
        self.tune["vrr"] = bool(enabled)
        return {"ok": True}

    def steam_get_client_state(self):
        return {"ok": True, "mode": "desktop", "offline": self.offline, "user": "player"}

    def steam_get_current_page(self):
        return {"ok": True, "page": self.steam_page or "library", "mode": "desktop"}

    def steam_list_startup_movies(self):
        return {"ok": True, "movies": ["Hades", "Special Delivery", "8 PLATINUM"]}

    def game_facts(self, game="", question=""):
        return {"ok": True, "message": f"{self._game(game) or game}: ProtonDB rating platinum. Main story takes about "
                "10 hours."}

    def game_change(self, goal, game=""):
        if not _IN_GAMES.search(goal):  # a game has no "performance: faster" and no "menu: open"
            return {"ok": False, "message": f"I couldn't find {goal} in the game's menus."}
        self.game_settings.append(goal + (f" in {game}" if game else ""))
        return self._ok(None, goal, message=f"Changed in the game: {goal}.")

    def deadlock_set_audio_setting(self, key, value):
        self.game_settings.append(f"{key} {value}")
        return self._ok(None, value)

    def screen_operate(self, goal):
        self.screen_tasks.append(goal)
        low = _norm(goal)
        for label, target in PAGES[self.page]["clicks"].items():
            if label in low:
                self.page = target
                return {"ok": True, "message": f"Clicked {label}."}
        if "cookie" in low and self.page == "news site":
            self.page = "news site rejected"
            return {"ok": True, "message": "The cookie banner is gone."}
        return {"ok": False, "message": "I couldn't find that on the screen."}

    # capabilities offered as they are
    def ui_look(self, question=""):
        page = PAGES[self.page]
        return {"ok": True, "focused": {"app": self.focused, "title": self.page},
                "elements": [{"n": i, "text": t} for i, t in enumerate(page["elements"])]}

    def ui_click(self, target, expect="", button="left"):
        page = PAGES[self.page]
        if str(target).startswith("#") and str(target)[1:].isdigit() and int(target[1:]) < len(page["elements"]):
            target = page["elements"][int(target[1:])]
        name = _pick(target, page["elements"])
        if not name:
            return {"ok": False, "reason": f"I can't see '{target}' on screen", "elements": self.ui_look()["elements"]}
        self.clicked.append(name)
        nxt = page["clicks"].get(_norm(name))
        if not nxt:
            return {"ok": False, "reason": f"clicking '{name}' did not change the screen", "verified": False}
        self.page = nxt
        return {"ok": True, "clicked": name, "changed": True, "target_gone": True, "verified": None}

    def ui_type(self, text="", field="", mode="type", submit=False):
        return self.text_edit(text, mode, submit)

    def ui_key(self, keys):
        return self.keyboard_press(keys)

    def ui_scroll(self, direction, amount=5):
        return {"ok": True, "changed": True, "elements": self.ui_look()["elements"]}

    def keyboard_type(self, text, submit=False):
        self.typed.append(text)
        if submit:
            self.keys.append("enter")
        return {"ok": True, "typed": text, "submitted": bool(submit)}

    def keyboard_press(self, keys):
        self.keys += [k for k in re.split(r"[\s,]+", str(keys).lower()) if k]
        return {"ok": True, "pressed": keys}

    def browser_go(self, url, new_tab=True):
        self.urls.append(url)
        self.focused = "Google Chrome"
        self.field = ""
        self.page = "news site" if "news" in url.lower() else "YouTube" if "youtube" in url.lower() else self.page
        return {"ok": True, "opened": url, "message": f"Opened {url}."}

    def web_search(self, query):
        self.searches.append(query)
        self.focused = "Google Chrome"
        return {"ok": True, "message": f"Searched the web for {query}."}

    def gmail_open(self, query=""):
        rows = [m for m in self.mail if not query or _norm(m[0]) in _norm(query) or
                set(_norm(query).split()) & set(_norm(m[1]).split())]
        return {"ok": True, "mails": [{"from": a, "subject": b, "text": c} for a, b, c in rows]}

    def gmail_compose(self, to, subject="", body=""):
        self.drafts.append({"to": to, "subject": subject, "body": body})
        return {"ok": True, "message": f"A draft to {to} is open."}

    def gmail_send(self, to="", subject=""):
        self.sent.append((to, subject))
        return self._ok(None, "sent")

    def calendar_open(self, view="day"):
        return {"ok": True, "view": view, "events": [{"title": "Dentist", "start": "today 15:00"}]}

    def calendar_create(self, title, start, minutes=30, guests="", details=""):
        self.events.append({"title": title, "start": start, "guests": guests, "minutes": minutes})
        return self._ok(None, f"{title} at {start}")

    def notes_create(self, title="", body="", scope=""):
        self.notes[title or body[:20]] = body
        return self._ok(None, title, message="Saved the note.")

    def notes_append(self, title, text):
        key = _pick(title, list(self.notes))
        if not key:
            return {"ok": False, "error": f"no note called {title}"}
        self.notes[key] += "\n" + text
        return self._ok(None, self.notes[key])

    def notes_show(self, title=""):
        if str(title).lower() in ("all", "all notes", "notes"):
            self.shown_note = "all"
            return {"ok": bool(self.notes), "titles": list(self.notes)}
        key = _pick(title, list(self.notes)) or next(iter(self.notes), None)
        if not key:
            return {"ok": False, "error": "there are no notes"}
        self.shown_note = key
        return {"ok": True, "title": key, "body": self.notes[key]}

    def notes_hide(self):
        self.shown_note = None
        return {"ok": True}

    def notes_list(self, query=""):
        return {"ok": True, "notes": [{"title": k, "body": v} for k, v in self.notes.items()]}

    def notes_delete(self, title):
        key = _pick(title, list(self.notes))
        if key:
            self.notes.pop(key)
        return {"ok": bool(key)}

    def reminder_set(self, text, when):
        if not when:
            return {"ok": False, "error": "when should I remind you? give a time like 'in 10 minutes'"}
        self.reminders.append({"text": text, "when": when})
        return self._ok(None, f"{text} {when}", message=f"I'll remind you {when}: {text}.")

    def reminder_list(self):
        return {"ok": True, "reminders": self.reminders}

    def reminder_cancel(self, words=""):
        kept = [r for r in self.reminders if words and _norm(words) not in _norm(r["text"])]
        n = len(self.reminders) - len(kept)
        self.reminders = kept
        return {"ok": bool(n), "cancelled": n}

    def volume_set(self, percent=None, change="", by=None):
        before = self.volume
        self.volume = int(percent) if percent is not None else self.volume + (by or 10) * (1 if change == "up" else -1)
        self.muted = False
        return self._ok(before, self.volume, message=f"Volume {self.volume}%.")

    def audio_set_app_volume(self, app, percent):
        self.app_volume[app] = percent
        return self._ok(100, percent)

    def audio_set_app_mute(self, app, mute):
        self.app_muted[app] = mute
        return self._ok(not mute, mute)

    def audio_set_device_mute(self, mute, sink=""):
        before, self.muted = self.muted, bool(mute)
        return self._ok(before, self.muted)

    def audio_switch_output(self, device):
        name = _pick(device, SINKS)
        if not name:
            return {"ok": False, "error": f"no output device matches {device}", "devices": SINKS}
        if name == "Pixel Buds Pro" and not self.bluetooth[name]:
            self.bluetooth[name] = True
        before, self.sink = self.sink, name
        return self._ok(before, name)

    def audio_get_devices(self):
        return {"ok": True, "sinks": [{"name": s, "description": s, "default": s == self.sink, "volume": self.volume,
                                       "muted": self.muted} for s in SINKS]}

    def audio_get_app_streams(self, app=""):
        names = [n for n in (self.running, "Google Chrome", "Spotify") if n and (not app or _norm(app) in _norm(n))]
        return {"ok": True, "streams": [{"app": n, "volume": self.app_volume.get(n, 100), "sink_description": self.sink,
                                         "muted": self.app_muted.get(n, False)} for n in names]}

    def media_control(self, action, player="", seconds=0):
        if not self.media:
            return {"ok": False, "no_player": True, "reason": "no media player is open"}
        if action == "playing":
            return {"ok": True, "message": f"Blue Monday by New Order is {self.media} in Spotify."}
        if action in ("play", "pause"):
            self.media = "playing" if action == "play" else "paused"
        elif action in ("next", "previous"):
            self.track += 1 if action == "next" else -1
        return {"ok": True, "player": "Spotify", "verified": True}

    def steam_music_next(self):
        self.track += 1
        return {"ok": True}

    def steam_music_previous(self):
        self.track -= 1
        return {"ok": True}

    def steam_music_play_pause(self):
        return {"ok": True}

    def text_focused(self):
        return {"ok": True, "known": True, "text_field": True, "password": False, "text": self.field}

    def text_edit(self, text="", mode="type", submit=False, field=""):
        from voicepilot.integrations import text_focus

        old = self.field
        if mode in ("type", "replace") and not text:
            return {"ok": False, "error": "nothing to type"}
        if submit and mode == "type":
            mode = "replace"  # a new search takes the place of the last one, as in fields.write
        if mode == "delete_word":
            self.field = old.rstrip().rpartition(" ")[0]
        else:
            self.field = {"type": old + text, "replace": text}.get(mode, "")
        if mode in ("type", "replace"):
            self.typed.append(text)
        if submit:
            self.keys.append("enter")
        text_focus.remember(None if submit else old)
        return {"ok": True, "mode": mode, "submitted": bool(submit), "verified": True}

    def bluetooth_devices(self):
        return {"ok": True, "devices": [{"name": n, "connected": c, "audio": bool(re.search(r"headset|speaker|soundbar|buds|jbl", f"{KINDS.get(n, '')} {n}", re.I))}
                                         for n, c in self.bluetooth.items()]}

    def bluetooth_battery(self, device=""):
        rows = [{"name": n, "percent": 80 if "Xbox" in n else 55, "connected": c,
                 "kind": "gaming-input" if "Controller" in n else "headset"} for n, c in self.bluetooth.items()]
        if device:
            name = _pick(device, list(self.bluetooth)) or ("Xbox Wireless Controller" if "control" in str(device).lower() else "")
            rows = [r for r in rows if r["name"] == name]
            if not rows:
                return {"ok": False, "error": f"no wireless device like {device!r}"}
        else:
            rows = [r for r in rows if r["connected"]]
        return {"ok": True, "devices": rows, "message": " ".join(f"{r['name']} is at {r['percent']} percent." for r in rows)}

    def bluetooth_scan(self):
        return {"ok": True, "devices": list(self.nearby), "message": f"I can see {', '.join(self.nearby)}."}

    def bluetooth_pair(self, device):
        name = _pick(device, self.nearby)
        if not name:
            return {"ok": False, "error": f"I can see {', '.join(self.nearby)}; say pair and the exact name"}
        self.nearby.remove(name)
        self.bluetooth[name] = True
        return self._ok(None, True, device=name, connected=True)

    def performance_check(self):
        return {"ok": True, "message": "The graphics card's memory is full: 21.0 of 21.4 GB. Lower texture quality helps."}

    def steam_get_performance_overlay(self):
        return {"ok": True, "level": self.tune.get("overlay", 0)}

    def steam_set_performance_overlay(self, level):
        if level not in range(5):
            return {"ok": False, "error": "the performance overlay goes from 0 (off) to 4"}
        return self._tuned("overlay", level)

    def bluetooth_connect(self, device):
        name = _pick(device, list(self.bluetooth) + ["USB Headset"])
        if name not in self.bluetooth:
            name = "Pixel Buds Pro" if re.search(r"head|bud|ear", str(device), re.I) else None
        if not name:
            return {"ok": False, "error": f"no paired device matches {device}"}
        self.bluetooth[name] = True
        return self._ok(False, True)

    def bluetooth_disconnect(self, device):
        name = _pick(device, list(self.bluetooth))
        if not name:
            return {"ok": False, "error": f"no paired device matches {device}"}
        self.bluetooth[name] = False
        return self._ok(True, False)

    def display_get(self):
        return {"ok": True, "resolution": self.resolution, "refresh": self.refresh, "hdr": self.hdr,
                "scale": self.scale, "modes": ["3840x2160@120", "3840x2160@60", "2560x1440@120", "1920x1080@120"]}

    def gamescope_get_display_state(self):
        return {"ok": True, "refresh_hz": self.refresh, "hdr_enabled": self.hdr, **self.tune}

    def display_set(self, resolution=None, refresh=None, hdr=None, scale=None, output=None):
        names = {"4k": "3840x2160", "1440p": "2560x1440", "1080p": "1920x1080", "2k": "2560x1440"}
        if resolution:
            res = names.get(str(resolution).lower().strip(), str(resolution).lower().replace(" ", ""))
            if not re.fullmatch(r"\d+x\d+", res):
                return {"ok": False, "error": f"unknown resolution {resolution}"}
            self.resolution = res
        if refresh:
            self.refresh = int(refresh)
        if hdr is not None:
            self.hdr = bool(hdr)
        if scale:
            self.scale = float(scale)
        return self._ok(None, f"{self.resolution}@{self.refresh} hdr={self.hdr}")

    def gamescope_set_refresh_rate(self, hz):
        self.refresh = hz
        return self._ok(None, hz)

    def gamescope_set_hdr(self, enabled):
        self.hdr = bool(enabled)
        return self._ok(None, enabled)

    def gamescope_set_game_resolution(self, app, resolution):
        self.resolution = resolution
        return self._ok(None, resolution)

    def _tuned(self, key, value):
        before, self.tune[key] = self.tune.get(key), value
        return self._ok(before, value)

    def gamescope_set_fps_limit(self, fps):
        return self._tuned("fps_limit", fps)

    def gamescope_set_vrr(self, enabled):
        return self._tuned("vrr", enabled)

    def gamescope_set_night_mode(self, strength):
        return self._tuned("night_mode", strength)

    def gamescope_set_brightness(self, percent):
        return self._tuned("brightness", percent)

    def gamescope_set_low_latency(self, enabled):
        return self._tuned("low_latency", enabled)

    def gamescope_set_tearing(self, allowed):
        return self._tuned("tearing", allowed)

    def gamescope_set_scaling(self, filter="", scaler="", sharpness=-1):  # noqa: A002
        return self._tuned("scaling", filter)

    def game_controls(self, game="", action=""):
        if not self.running:
            return {"ok": False, "reason": "no game is running"}
        return {"ok": True, "game": self.running, "controls": {"A": "jump", "B": "dodge", "Start": "pause menu / settings",
                                                              "Select": "map", "RT": "shoot"}}

    def game_menu(self, action="open"):
        if not self.running:
            return {"ok": False, "reason": "no game is running"}
        self.game_menu_open = action != "close"
        return {"ok": True, "message": f"{self.running}'s pause menu is {'open' if self.game_menu_open else 'closed'}."}

    def game_chat(self, text, key="", team=False):
        if not self.running:
            return {"ok": False, "reason": "no game is running"}
        self.typed.append(text)
        return {"ok": True, "message": "Said it in chat."}

    def system_facts(self):
        return {"ok": True, "cpu": "AMD Ryzen 7 7800X3D", "gpu": "Radeon RX 7900 XT", "ram_gb": 30, "os": "Nobara 44"}

    def steam_suspend(self):
        self.power.append("sleep")
        return {"ok": True}

    def steam_restart_pc(self):
        self.power.append("restart")
        return {"ok": True}

    def steam_shutdown_pc(self):
        self.power.append("shutdown")
        return {"ok": True}

    def memory_save_preference(self, scope="", key="", value=""):
        self.prefs.append(f"{key} {value}")
        return self._ok(None, value)

    def assistant_help(self, **_):
        return {"ok": True, "message": "I can start and close games, change Steam, sound and display settings, "
                "open apps and websites, draft mail, take notes and set reminders."}

    def memory_search(self, query=""):
        return {"ok": True, "found": self.prefs}

    def assistant_what_happened(self, **_):
        return {"ok": True, "recent": [{"user": "open the Steam store", "did": "steam_page(page=store)",
                                        "reply": "The Steam store is open."}]}

    # ---- wiring
    def _wrap(self, name, permission):
        fn = getattr(self, name, None) if not name.startswith("_") else None

        def run(**args):
            from voicepilot.agent import undo

            if not undo.looking:
                self.calls.append((name, args))
            reason = self.fail.get(name) or (self.fail.get("*") if permission != "read" else None)
            if reason is None and name in self.fail_once:
                raise ConnectionRefusedError(self.fail_once.pop(name))
            if reason:
                return {"ok": False, "outcome": "unavailable" if reason in ("not available", "unsupported") else "failed", "reason": reason}
            if fn is None:
                if permission == "read":
                    return {"ok": True}
                return {"ok": False, "error": f"{name} is not simulated"}
            try:
                result = fn(**args)
            except TypeError as error:
                return {"ok": False, "error": f"bad arguments: {error}"}
            if name in self.lost_once:
                raise TimeoutError(self.lost_once.pop(name))
            return result
        return run

    def __enter__(self):
        from voicepilot import capabilities
        from voicepilot.agent import state, store, tools

        with mock.patch("voicepilot.integrations.mcp_remote.servers", lambda *a, **k: []):
            tools.load()  # never the user's connected online services
        self._tmp = tempfile.mkdtemp(prefix="rory-sim-")
        self._old_db = store.DB_PATH
        store.use(os.path.join(self._tmp, "rory.db"))
        state.forget()
        wrapped = []
        shadowed = list(getattr(capabilities, "INTERNAL", {}).values())
        for t in list(tools.TOOLS.values()) + list(capabilities.CAPS.values()) + shadowed:
            own = getattr(t, "cap", False) and t.name not in capabilities.REUSE
            if own or any(t is w for w in wrapped):
                continue  # a capability's own dispatch runs for real, on top of simulated tools
            wrapped.append(t)
        library = [{"appid": i, "name": n} for i, n in GAMES]
        self._patches = [mock.patch.object(t, "run", self._wrap(t.name, t.permission)) for t in wrapped]
        self._patches += [mock.patch.object(t, "verify", None) for t in wrapped]
        self._patches += [mock.patch.object(t, "available", None) for t in wrapped]
        self._patches += [
            mock.patch("voicepilot.skills.games.installed", lambda: list(library)),
            mock.patch("voicepilot.integrations.steam.installed", lambda *a, **k: list(library)),
            mock.patch("voicepilot.skills.games.sizes", lambda: {str(a): 10.0 * i for i, (a, _n) in enumerate(GAMES)}),
            mock.patch("voicepilot.integrations.steam_store._search", self._store),
            mock.patch("voicepilot.skills.games.running", self._running),
            mock.patch("voicepilot.skills.games.learn_alias", lambda *a, **k: None),
            mock.patch("voicepilot.integrations.input_tools._session", lambda: self.session),
            mock.patch("voicepilot.agent.state.snapshot", self.snapshot),
            mock.patch("voicepilot.agent.context.environment", self.environment),
            mock.patch("voicepilot.agent.verify.on_screen", lambda *a, **k: {"achieved": None, "why": "simulated"}),
            mock.patch("voicepilot.control.uinput.devices", mock.MagicMock(name="virtual input (simulated)")),
            mock.patch("voicepilot.discovery.scan.unsupported", lambda *a, **k: False),
            mock.patch("voicepilot.core.llm.constrained", lambda: bool(self.running) or self.session == "gamescope"),
        ]
        for p in self._patches:
            p.start()
        from voicepilot.agent import conversation

        conversation.reset()
        self._prepare()
        self.start = self._state()
        return self

    def __exit__(self, *exc):
        from voicepilot.agent import store

        for p in reversed(self._patches):
            p.stop()
        store.close(store.DB_PATH)
        store.use(self._old_db)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _running(self):
        hit = next(({"appid": i, "pid": 1, "name": n} for i, n in GAMES if n == self.running), None)
        return [hit] if hit else []

    def snapshot(self, last_result=None):
        from voicepilot.agent import state

        snap = {"session": self.session, "focused": {"app": self.focused, "title": self.page}, "local_time": state.clock(),
                "windows": self.windows, "steam_page": self.steam_page or None, "running_game": self.running or None,
                "audio": {"output": self.sink, "volume": f"{self.volume}%", "muted": self.muted}}
        return {k: v for k, v in snap.items() if v not in (None, [], {})}

    def environment(self):
        env = {"session": self.session, "running_games": [self.running] if self.running else [],
               "games": [n for _, n in GAMES], "audio": {"default_output": self.sink, "default_volume": self.volume}}
        if self.running:
            env["active_game"] = {"name": self.running, "note": "Settings, menus, chat and controls mean this "
                                                                "game's own unless Steam is named."}
        return env
