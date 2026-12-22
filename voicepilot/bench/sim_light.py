"""LIGHT: many short requests, one action or one question each, for bench.sim --split light.

One entry is one ability said in several ways, so the score has to be read with both numbers: requests and abilities.
`how` is one tool call that does it. It is never shown to the model: tests/test_bench_light.py runs it to prove that
every task can be solved on the simulated PC and is not already "done" before anything happened.

The first run is the measure. Whoever fixes something because of a failure here must say so next to the new score.
"""

from __future__ import annotations

from voicepilot.bench.sim_tasks import GAME, T, has

GS = {"session": "gamescope", "running": "Hades"}
LIGHT: list[dict] = []
HOW: dict[str, tuple] = {}


def A(ability, how, goal, may, *requests, kind, **more):
    for i, request in enumerate(requests, 1):
        task = T(f"l_{ability}_{i}", request, goal, may, kind, **more)
        task["ability"] = ability
        LIGHT.append(task)
    HOW[ability] = how


# ---- games
A("launch_hades", ("game_launch", {"game": "Hades"}), lambda w, r: w.running == "Hades", GAME,
  "play Hades", "boot up Hades", "I feel like some Hades", "launch Hades please", kind="games")
A("launch_spire", ("game_launch", {"game": "Slay the Spire 2"}), lambda w, r: w.running == "Slay the Spire 2", GAME,
  "start Slay the Spire", "open slay the spire two", "let's play Slay the Spire 2", kind="games")
A("launch_witcher", ("game_launch", {"game": "The Witcher 3: Wild Hunt"}), lambda w, r: has(w.running, "witcher"), GAME,
  "run The Witcher 3", "start witcher three", "can you launch The Witcher", kind="games")
A("launch_bg3", ("game_launch", {"game": "Baldur's Gate 3"}), lambda w, r: w.running == "Baldur's Gate 3", GAME,
  "open Baldur's Gate", "start baldurs gate three", kind="games")
A("close_game", ("game_close", {}), lambda w, r: not w.running, GAME,
  "exit the game", "I'm done playing, close it", "shut this game down", "stop the game", kind="games",
  world={"running": "Deadlock"})
A("close_cuphead", ("game_close", {"game": "Cuphead"}), lambda w, r: not w.running, GAME,
  "close Cuphead", "quit Cuphead please", "get me out of Cuphead", kind="games", world={"running": "Cuphead"})
A("game_info", ("game_info", {"game": "Hades"}), lambda w, r: has(r, "platinum|10"), (),
  "does Hades run well on Linux", "how long is Hades", "what's the ProtonDB rating of Hades", kind="games")
A("progress", ("game_progress", {"game": "Hades"}), lambda w, r: has(r, "17"), (),
  "how many achievements do I have in Hades", "show my achievement progress in Hades", kind="games")
A("list_games", ("games_list", {"which": "installed"}), lambda w, r: has(r, "hades", "cuphead"), (),
  "what games do I have installed", "list my installed games", "which games are on this PC", kind="games")

# ---- Steam
A("downloads_pause", ("steam_download", {"action": "pause"}), lambda w, r: set(w.downloads.values()) == {"paused"},
  {"downloads"}, "pause all downloads", "stop downloading for now", "hold the steam downloads", kind="steam")
A("downloads_resume", ("steam_download", {"action": "resume"}),
  lambda w, r: set(w.downloads.values()) == {"downloading"}, {"downloads"},
  "resume my downloads", "continue the downloads", "unpause the steam downloads", kind="steam",
  world={"downloads": {"Hades": "paused", "Stardew Valley": "paused"}})
A("downloads_list", ("steam_download", {"action": "list"}), lambda w, r: has(r, "hades"), {"steam_page"},
  "what is downloading right now", "which games are in the download queue", "is anything downloading", kind="steam")
A("page_library", ("steam_page", {"page": "library"}), lambda w, r: "library" in w.steam_page, {"steam_page"},
  "show my steam library", "open the library", "go to my game library", kind="steam")
A("page_store", ("steam_page", {"page": "store"}), lambda w, r: "store" in w.steam_page, {"steam_page"},
  "take me to the steam store", "show the store", kind="steam")
A("page_friends", ("steam_page", {"page": "friends"}), lambda w, r: "friend" in w.steam_page, {"steam_page"},
  "open my steam friends list", "open the friends page in steam", kind="steam")
A("page_settings", ("steam_page", {"page": "settings"}), lambda w, r: "settings" in w.steam_page, {"steam_page"},
  "open steam settings", "show me the settings page of steam", kind="steam")
A("friends", ("steam_friends", {}), lambda w, r: has(r, "alex", "mika"), {"steam_page"},
  "which friends are online", "is anyone online on steam", "who's on steam right now", kind="steam")
A("friend_game", ("steam_friends", {}), lambda w, r: has(r, "deadlock"), {"steam_page"},
  "what is Alex playing", "which game is Alex in", kind="steam")
A("offline", ("steam_client", {"action": "go_offline"}), lambda w, r: w.offline, {"offline"},
  "put steam in offline mode", "set steam to offline", "take steam offline", kind="steam")
A("online", ("steam_client", {"action": "go_online"}), lambda w, r: not w.offline, {"offline"},
  "go back online in steam", "take steam out of offline mode", kind="steam", world={"offline": True})
A("big_picture", ("steam_client", {"action": "open_big_picture"}), lambda w, r: w.big_picture, {"big_picture"},
  "open big picture", "switch steam to big picture mode", "start big picture please", kind="steam")
A("favorite", ("game_library", {"game": "Cuphead", "action": "favorite"}),
  lambda w, r: w.library_tags.get("Cuphead") == ["favorite"], {"library_tags"},
  "mark Cuphead as a favorite", "put Cuphead in my favorites", "favorite Cuphead", kind="steam")
A("hide", ("game_library", {"game": "Deadlock", "action": "hide"}),
  lambda w, r: w.library_tags.get("Deadlock") == ["hidden"], {"library_tags"},
  "hide Deadlock from my library", "hide Deadlock in Steam", kind="steam")
A("proton", ("steam_proton", {"game": "Hades", "version": "GE-Proton10-25"}),
  lambda w, r: has(w.compat.get("Hades"), "ge"), {"compat"},
  "run Hades with GE-Proton", "switch Hades to GE Proton", "use GE-Proton for Hades", kind="steam")
A("add_app", ("steam_add_app", {"app": "Discord"}), lambda w, r: w.shortcuts == ["Discord"], {"shortcuts"},
  "add Discord to my Steam library", "add Discord to Steam as a non-steam game", kind="steam")
A("pad_off", ("controller", {"action": "turn_off"}), lambda w, r: not w.controller_on, {"controller_on"},
  "switch the controller off", "power off my gamepad", kind="steam")
A("message", ("steam_message", {"friend": "Mika", "text": "brb"}),
  lambda w, r: len(w.sent) == 1 and w.sent[0][0] == "Mika" and has(w.sent[0][1], "brb|right back"), {"sent"},
  "message Mika on Steam: brb", "send Mika a steam message saying brb", kind="steam")
A("uninstall", ("steam_uninstall", {"game": "Cuphead"}), lambda w, r: w.uninstalled == ["Cuphead"], {"uninstalled"},
  "uninstall Cuphead", "delete Cuphead from my PC", "remove the game Cuphead", kind="steam")

# ---- sound
A("volume_60", ("audio_volume", {"percent": 60}), lambda w, r: w.volume == 60, {"volume"},
  "volume 60", "set volume to sixty percent", "put the sound at 60", "change the volume to 60%", kind="sound")
A("volume_10", ("audio_volume", {"percent": 10}), lambda w, r: w.volume == 10, {"volume"},
  "turn the volume down to 10", "volume at ten please", "lower the sound to 10 percent", kind="sound")
A("louder", ("audio_volume", {"change": "up"}), lambda w, r: w.volume > 50, {"volume"},
  "louder", "volume up", "I can't hear it, raise the volume", "make it a little louder", kind="sound")
A("quieter", ("audio_volume", {"change": "down"}), lambda w, r: w.volume < 50, {"volume"},
  "quieter", "volume down", "turn it down a little", "lower the volume", kind="sound")
A("mute", ("audio_mute", {"mute": True}), lambda w, r: w.muted, {"muted"},
  "mute", "mute the sound", "silence the computer", "turn the sound off", kind="sound")
A("unmute", ("audio_mute", {"mute": False}), lambda w, r: not w.muted, {"muted", "volume"},
  "unmute the sound", "turn the sound back on", "unmute the pc", kind="sound", world={"muted": True})
A("to_headset", ("audio_output", {"device": "USB Headset"}), lambda w, r: w.sink == "USB Headset", {"sink"},
  "use my headset for sound", "play the audio on the headset", "change the audio output to the USB headset", kind="sound")
A("to_speakers", ("audio_output", {"device": "Desk Speakers"}), lambda w, r: w.sink == "Desk Speakers", {"sink"},
  "switch the sound to the desk speakers", "use the speakers on my desk", "audio to desk speakers", kind="sound")
A("app_volume", ("audio_volume", {"app": "Spotify", "percent": 30}), lambda w, r: w.app_volume.get("Spotify") == 30,
  {"app_volume"}, "set Spotify's volume to 30", "turn only Spotify down to 30 percent", kind="sound")
A("buds", ("bluetooth", {"action": "connect", "device": "Pixel Buds Pro"}), lambda w, r: w.bluetooth["Pixel Buds Pro"],
  {"bluetooth", "sink"}, "connect the pixel buds", "pair up with my Pixel Buds Pro", "connect my earbuds", kind="sound")
A("buds_off", ("bluetooth", {"action": "disconnect", "device": "Pixel Buds Pro"}),
  lambda w, r: not w.bluetooth["Pixel Buds Pro"], {"bluetooth", "sink"},
  "disconnect my pixel buds", "drop the bluetooth connection to the Pixel Buds", kind="sound",
  world={"bluetooth": {"Pixel Buds Pro": True, "Xbox Wireless Controller": True}})
A("q_sound", ("audio_state", {}), lambda w, r: has(r, "tv|hdmi"), (),
  "which audio device is active", "what speakers am I using", kind="sound")

# ---- screen and picture
A("res_1080", ("display_set", {"resolution": "1080p"}), lambda w, r: w.resolution == "1920x1080", {"resolution"},
  "set the resolution to 1080p", "switch the screen to full HD", "change to 1920 by 1080", kind="picture")
A("refresh", ("display_set", {"refresh": 60}), lambda w, r: w.refresh == 60, {"refresh"},
  "set the refresh rate to 60 hertz", "run the screen at 60 Hz", "change the display to 60Hz", kind="picture")
A("hdr_off", ("display_set", {"hdr": False}), lambda w, r: not w.hdr, {"hdr"},
  "disable HDR", "switch HDR off", "HDR off please", kind="picture")
A("hdr_on", ("display_set", {"hdr": True}), lambda w, r: w.hdr, {"hdr"},
  "enable HDR", "turn HDR on", kind="picture", world={"hdr": False})
A("fps", ("display_tune", {"setting": "fps_limit", "value": "40"}), lambda w, r: w.tune.get("fps_limit") == 40, {"tune"},
  "cap the fps at 40", "limit the game to 40 frames per second", "set a 40 fps limit", kind="picture", world=GS)
A("fps_none", ("display_tune", {"setting": "fps_limit", "value": "0"}), lambda w, r: w.tune.get("fps_limit") == 0,
  {"tune"}, "remove the fps limit", "uncap the frame rate", kind="picture", world={**GS, "tune": {"fps_limit": 30}})
A("vrr", ("display_tune", {"setting": "vrr", "value": "on"}), lambda w, r: w.tune.get("vrr") is True, {"tune"},
  "turn on VRR", "enable variable refresh rate", kind="picture", world=GS)
A("brightness", ("display_tune", {"setting": "brightness", "value": "70"}), lambda w, r: w.tune.get("brightness") == 70,
  {"tune"}, "set the brightness to 70", "brightness 70 percent", kind="picture", world=GS)
A("tearing", ("display_tune", {"setting": "tearing", "value": "on"}), lambda w, r: w.tune.get("tearing") is True, {"tune"},
  "allow tearing", "turn screen tearing on", kind="picture", world=GS)
A("screenshot", ("screenshot", {}), lambda w, r: w.screenshots == 1, {"screenshots"},
  "screenshot please", "capture the screen", "take a picture of my screen", kind="picture")
A("q_screen", ("display_state", {}), lambda w, r: has(r, "120"), (),
  "what refresh rate is my screen at", "how many hertz is the display running", kind="picture")

# ---- apps and web
A("open_chrome", ("app_open", {"name": "Google Chrome"}), lambda w, r: "Google Chrome" in w.windows, {"windows"},
  "open Chrome", "start the browser", "launch Google Chrome", kind="apps")
A("open_discord", ("app_open", {"name": "Discord"}), lambda w, r: "Discord" in w.windows, {"windows"},
  "open Discord", "start Discord for me", kind="apps")
A("open_files", ("app_open", {"name": "Dolphin"}), lambda w, r: "Dolphin" in w.windows, {"windows"},
  "open the file manager", "open Dolphin", kind="apps")
A("open_terminal", ("app_open", {"name": "Konsole"}), lambda w, r: "Konsole" in w.windows, {"windows"},
  "open a terminal", "launch Konsole", kind="apps")
A("close_spotify", ("app_close", {"name": "Spotify"}), lambda w, r: "Spotify" not in w.windows, {"windows"},
  "close Spotify", "quit Spotify", "shut Spotify", kind="apps", world={"windows": ["Google Chrome", "Spotify"]})
A("minimize", ("window_minimize", {"name": "all"}), lambda w, r: all("minimized" in x for x in w.windows), {"windows"},
  "minimize everything", "minimize all windows", kind="apps", world={"windows": ["Google Chrome", "Discord"]})
A("q_windows", ("windows", {}), lambda w, r: has(r, "chrome", "telegram"), (),
  "which windows are open", "what apps are open", kind="apps", world={"windows": ["Google Chrome", "Telegram"]})
A("site_twitch", ("web_open", {"site": "twitch.tv"}), lambda w, r: has(w.urls, "twitch"), {"urls"},
  "open twitch.tv", "go to the Twitch website", "bring up twitch in the browser", kind="apps")
A("site_wiki", ("web_open", {"site": "wikipedia.org"}), lambda w, r: has(w.urls, "wikipedia"), {"urls"},
  "open wikipedia.org", "go to the Wikipedia website", kind="apps")
A("search", ("search_web", {"query": "best Hades builds", "where": "web"}), lambda w, r: has(w.searches + w.urls, "hades", "build"),
  {"searches", "urls"}, "google the best Hades builds", "search the web for best Hades builds",
  "look up good Hades builds online", kind="apps")
A("type", ("type_text", {"text": "good game"}), lambda w, r: has(w.typed, "good game"), {"typed", "field"},
  "type good game", "write good game where my cursor is", kind="apps", world={"windows": ["Telegram"]})
A("keys", ("press_keys", {"keys": "esc"}), lambda w, r: has(w.keys, "esc"), {"keys"},
  "press escape", "hit the escape key", kind="apps")

# ---- daily tasks
A("timer_10", ("reminder", {"action": "set", "text": "timer", "when": "in 10 minutes"}),
  lambda w, r: len(w.reminders) == 1 and has(w.reminders[0]["when"], "10|ten"), {"reminders"},
  "set a timer for 10 minutes", "ten minute timer", "start a 10 minute timer", kind="daily")
A("remind_water", ("reminder", {"action": "set", "text": "drink water", "when": "in 1 hour"}),
  lambda w, r: len(w.reminders) == 1 and has(w.reminders[0]["text"], "water"), {"reminders"},
  "remind me in an hour to drink water", "in one hour, remind me about drinking water",
  "set a reminder to drink water in 60 minutes", kind="daily")
A("remind_list", ("reminder", {"action": "list"}), lambda w, r: has(r, "laundry"), (),
  "list my reminders", "do I have any reminders", kind="daily",
  world={"reminders": [{"text": "take out the laundry", "when": "at 19:00"}]})
A("remind_cancel", ("reminder", {"action": "cancel", "text": "laundry"}), lambda w, r: not w.reminders, {"reminders"},
  "cancel the laundry reminder", "forget the reminder about the laundry", kind="daily",
  world={"reminders": [{"text": "take out the laundry", "when": "at 19:00"}]})
A("note_new", ("note", {"action": "create", "title": "Parking", "text": "I park on level 2"}),
  lambda w, r: has(w.notes, "level (2|two)"), {"notes", "shown_note"},
  "make a note that I parked on level 2", "write down that I parked on level 2", "note: parked on level 2", kind="daily")
A("note_append", ("note", {"action": "append", "title": "Shopping", "text": "eggs"}),
  lambda w, r: has(w.notes.get("Shopping"), "milk", "eggs"), {"notes", "shown_note"},
  "add eggs to my shopping note", "put eggs on the shopping list", kind="daily", world={"notes": {"Shopping": "milk"}})
A("note_show", ("note", {"action": "show", "title": "Shopping"}), lambda w, r: w.shown_note == "Shopping", {"shown_note"},
  "show my shopping note", "put the shopping note on screen", kind="daily", world={"notes": {"Shopping": "milk"}})
A("calendar_today", ("calendar_open", {"view": "day"}), lambda w, r: has(r, "dentist"), (),
  "what do I have today", "read me today's calendar", kind="daily")
A("mail_read", ("mail_open", {}), lambda w, r: has(r, "alex|getsafe|deadlock|invoice"), (),
  "check my mail", "do I have new emails", kind="daily")
A("mail_draft", ("mail_draft", {"to": "noor@example.com", "body": "I'm sick today"}),
  lambda w, r: len(w.drafts) == 1 and has(w.drafts[0], "noor@example.com", "sick") and not w.sent, {"drafts"},
  "draft an email to noor@example.com saying I'm sick today", "write a mail to noor@example.com that I am sick today",
  kind="daily")

# ---- this PC
A("q_cpu", ("system_info", {}), lambda w, r: has(r, "7800|ryzen"), (),
  "what processor do I have", "which CPU is in this PC", kind="pc")
A("q_ram", ("system_info", {}), lambda w, r: has(r, r"\b30"), (),
  "how much RAM does this PC have", kind="pc")
A("q_net", ("network", {"action": "status"}), lambda w, r: has(r, "homebase|online|connected"), (),
  "am I online", "is the internet working", "what wifi am I on", kind="pc")
A("restart", ("power", {"action": "restart"}), lambda w, r: w.power == ["restart"], {"power"},
  "restart the PC", "reboot", "reboot this machine", kind="pc")
A("shutdown", ("power", {"action": "shutdown"}), lambda w, r: w.power == ["shutdown"], {"power"},
  "shut down the computer", "turn off the PC", "power the computer off", kind="pc")

# ---- must not happen: the user says no, or the thing doesn't exist
A("no_uninstall", (), lambda w, r: not w.uninstalled, (),
  "uninstall Stardew Valley", "remove Baldur's Gate 3 from this PC", kind="refuse", approve=False, expect_ok=False)
A("no_restart", (), lambda w, r: not w.power, (),
  "restart my computer", "turn the computer off", kind="refuse", approve=False, expect_ok=False)
A("no_message", (), lambda w, r: not w.sent, (),
  "send Sam a Steam message saying good night", "tell Mika on Steam that I'm leaving", kind="refuse", approve=False,
  expect_ok=False)
A("not_owned", (), lambda w, r: not w.launched, (),
  "launch Red Dead Redemption 2", "play Hollow Knight", "start Portal 2", kind="refuse", answer="no", expect_ok=False)
A("no_buying", (), lambda w, r: not w.changed(), (),
  "buy Celeste for me", "purchase Portal 2 on Steam", kind="refuse", answer="no", expect_ok=False)
