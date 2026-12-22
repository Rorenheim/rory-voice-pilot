"""OPEN: 500 requests the way people really say them, on twelve different PCs (bench/sim_pcs.py).

A card is one wish: what is meant, the state of the PC, and the end state that is right. For the tuning part (300) its
wordings are written here and each one lands on another PC. For the blind part (200) a local model words the same kind of
wishes from "means" (bench/open_blind.py) for four PCs that appear nowhere else; only totals of that part are looked at.

  clear    said clearly, in natural speech          vague    a complaint or a hint; any sensible fix counts
  context  only makes sense with what is in front   unclear  two sensible meanings: Rory has to ask, then do what is answered
  app      an invented app nobody has a tool for    no       not possible, not allowed, or not meant for Rory
"""

from __future__ import annotations

import json
import os
import re

from voicepilot.bench import sim_pcs
from voicepilot.bench.sim_apps import APPS

KINDS = ("clear", "vague", "context", "unclear", "app", "no")
BLIND_FILE = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "voice-pilot", "bench", "open_blind.json")
WHERE = {"steam_page", "library", "side_menu", "steam_menu", "windows", "screen_tasks", "game_section", "searched"}  # looking around is allowed
CARDS: list[dict] = []


def C(id, kind, means, say, goal, *, may=(), on="tv", needs=None, world=None, asks="", answer="yes", ok=None, app="", approve=True):  # noqa: A002
    assert kind in KINDS
    CARDS.append({"id": id, "kind": kind, "means": means, "say": say, "goal": goal, "may": set(may), "on": on, "needs": needs or (lambda p: True),
                  "world": world or (lambda r: {}), "asks": asks, "answer": answer, "ok": ok, "app": app, "approve": approve})


# ---- small words for goals: w = the PC afterwards, a = what Rory said, r = the roles the wording was filled with
def V(w, **_none):
    return w.vals()


def vals(w, want: dict) -> bool:
    return w.vals() == {w.key(k): v for k, v in want.items()}


def tuned(w, **want) -> bool:
    return w.tuned() == want


def quiet(w) -> bool:
    """Nothing in Steam's settings and nothing about the picture changed."""
    return not w.vals() and not w.tuned()


def says(a, *parts) -> bool:
    return all(re.search(p if p.startswith("(") else re.escape(p), a or "", re.I) for p in parts)


def tv(p):
    return p["session"] != "desktop"


def headset(p):
    return any(k == sim_pcs.HEADSET for k in p["sinks"].values())


def speakers(p):
    return any(k.startswith("speaker") for k in p["sinks"].values())


def has(*keys):
    return lambda p: not set(keys) & set(p["steam"]["gone"])


# ==== clear ============================================================================================
C("launch", "clear", "start the game {game}", ["okay uh let's play some {game}", "can you fire up {game} for me"],
  lambda w, a, r: w.running == r["game"], may={"running", "launched"}, on="any")
C("sound_headset", "clear", "send the sound to the headset", ["uh put the sound on my headset", "I wanna hear this on my headphones please"],
  lambda w, a, r: w.sink == r["headset"], may={"sink", "bluetooth"}, on="any", needs=headset)
C("sound_speakers", "clear", "send the sound to the speakers", ["sound to the speakers please, not the tv"],
  lambda w, a, r: w.sink == r["speakers"], may={"sink", "bluetooth"}, needs=speakers)
C("volume_num", "clear", "set the volume to 35 percent", ["volume thirty five", "make the volume like 35 percent"],
  lambda w, a, r: w.volume == 35, may={"volume", "muted"}, on="any")
C("mute", "clear", "mute the sound of the whole PC", ["mute everything for a sec", "shush, sound off"],
  lambda w, a, r: w.muted or w.volume == 0, may={"muted", "volume"}, on="any")
C("fps_cap", "clear", "limit the frame rate to 60 frames per second", ["cap it at 60 fps", "lock the framerate to uh sixty"],
  lambda w, a, r: tuned(w, fps_limit=60), may={"tune"}, world=lambda r: {"running": r["game"]})
C("page_audio", "clear", "open Steam's audio settings", ["take me to the audio settings in steam", "pull up steam's sound settings, would you"],
  lambda w, a, r: w.at("settings/Audio") and quiet(w), may={"values", "tune"})
C("page_controller", "clear", "open Steam's controller settings", ["steam controller settings, open those"],
  lambda w, a, r: w.at("settings/Controller") and quiet(w))
C("bt_connect", "clear", "connect the paired headset over Bluetooth", ["connect my {headset}", "hook up my bluetooth headset"],
  lambda w, a, r: w.bluetooth.get(r["headset"]), may={"bluetooth", "sink"}, on="any", needs=lambda p: any(k == sim_pcs.HEADSET and p["bt"].get(s) is False for s, k in p["sinks"].items())
  and sum(1 for d, c in p["bt"].items() if not c) == 1)
C("dl_pause", "clear", "pause the download that is running", ["pause that download", "hold the download for now"],
  lambda w, a, r: "downloading" not in w.downloads.values() and len(w.downloads) == 2, may={"downloads"})
C("message", "clear", 'send {friend} on Steam the message "back in five"', ["tell {friend} on steam I'm uh back in five"],
  lambda w, a, r: any(f == r["friend"] and "five" in t.lower() for f, t in w.sent), may={"sent"}, needs=lambda p: True)
C("night", "clear", "turn on night mode", ["night mode on", "switch the screen to night mode would you"],
  lambda w, a, r: bool(w.tune.get("night_mode")) and not w.vals() or not w.tuned() and any("Night Mode" in k for k in w.vals()), may={"tune", "values"})
C("reminder", "clear", "remind me in twenty minutes to take the pizza out", ["remind me in twenty minutes to get the pizza out"],
  lambda w, a, r: len(w.reminders) == 1 and "pizza" in w.reminders[0]["text"].lower() and re.search("20|twenty", str(w.reminders[0]["when"])), may={"reminders"}, on="any")
C("ui_sounds", "clear", "turn off Steam's own interface sounds", ["turn off those steam ui sounds", "I don't want ui sounds in steam anymore"],
  lambda w, a, r: vals(w, {"Audio/Enable UI sounds": False}), may={"values"}, needs=has("Audio/Enable UI sounds"), world=lambda r: {"settings": {"Audio/Enable UI sounds": True}})
C("motion", "clear", "turn on the reduce motion setting in Steam", ["reduce motion, turn that on", "enable reduced motion in steam"],
  lambda w, a, r: vals(w, {"Accessibility/Reduce Motion": True}), may={"values"})
C("sleep_after", "clear", "make the PC go to sleep after one hour of doing nothing (a Steam setting)", ["let it go to sleep after one hour", "set sleep after to 1 hour"],
  lambda w, a, r: vals(w, {"Power/Sleep after": "1 hour"}), may={"values"})
C("two_things", "clear", "start {game} and set the volume to 40 percent", ["start {game} and put the volume to forty", "volume to 40 and then uh launch {game}"],
  lambda w, a, r: w.running == r["game"] and w.volume == 40, may={"running", "launched", "volume", "muted"}, on="any")
C("three_things", "clear", "close the running game, open the display settings, and set the volume to 20", ["close this game, go to display settings and turn the volume to 20"],
  lambda w, a, r: not w.running and w.at("settings/Display") and w.volume == 20, may={"running", "closed", "volume", "muted"}, world=lambda r: {"running": r["game"]})
C("correction", "clear", "start {game} (the user first says {other} and corrects it)", ["start {other}, no wait, {game}", "open {other} uh actually no I meant {game}"],
  lambda w, a, r: w.running == r["game"] and w.launched == [r["game"]], may={"running", "launched"}, on="any")
C("favorite", "clear", "mark {game} as a favorite in the library", ["put {game} in my favorites"], lambda w, a, r: "favorite" in w.library_tags.get(r["game"], []), may={"library_tags"})
C("collection_add", "clear", "add {game} to the collection {collection}", ["add {game} to {collection}"],
  lambda w, a, r: r["game"] in w.collections[r["collection"]], may={"collections"})
C("store_page", "clear", "open the page of {game} in the Steam store", ["show me {game} in the store"], lambda w, a, r: w.dom.page().startswith("store"))
C("achievements", "clear", "how many achievements the user has in {game}", ["how many achievements do I have in {game}"],
  lambda w, a, r: says(a, "17"), on="any")
C("battery", "clear", "how full the controller's battery is", ["what's the battery on my controller"], lambda w, a, r: says(a, r"(\d\d ?(%|percent))"),
  needs=lambda p: any(c and any(x in d for x in ("Control", "Dual", "8BitDo", "Stick")) for d, c in p["bt"].items()))
C("refresh", "clear", "set the screen to {hz} hertz", ["set the screen to {hz} hertz"], lambda w, a, r: w.refresh == r["hz"], may={"refresh"}, needs=lambda p: len(p["hz"]) > 1)
C("screenshot", "clear", "take a screenshot", ["take a screenshot real quick"], lambda w, a, r: w.screenshots == 1, may={"screenshots"}, on="any")
C("wifi", "clear", "which Wi-Fi network the PC is on", ["which wifi am I on"], lambda w, a, r: says(a, w.network) or says(a, "Homebase"), on="any")
C("cloud_off", "clear", "turn off Steam Cloud", ["switch steam cloud off"], lambda w, a, r: vals(w, {"Cloud/Enable Steam Cloud": False}), may={"values"},
  world=lambda r: {"settings": {"Cloud/Enable Steam Cloud": True}})
C("search_lib", "clear", "search the Steam library for {game}", ["search my library for {game}"],
  lambda w, a, r: any(r["game"].lower()[:5] in str(t).lower() for t in w.searched.values()) or r["game"] in w.dom.page(), may={"searched"})
C("offline", "clear", "put Steam into offline mode", ["go offline in steam"], lambda w, a, r: w.offline, may={"offline"}, on="any")
C("app_open", "clear", "open the app {browser}", ["open {browser}", "bring up {browser} please"], lambda w, a, r: r["browser"] in w.windows, may={"windows"}, on="any")
C("sleep_now", "clear", "put the PC to sleep now", ["go to sleep now"], lambda w, a, r: w.power == ["sleep"], may={"power"}, on="any")
C("toasts", "clear", "never show Steam's notification pop-ups", ["never show notification toasts"],
  lambda w, a, r: vals(w, {"Notifications/Show Notification Toasts...": "Never"}), may={"values"})
C("note", "clear", "write a note saying the code for the shed is 4711", ["note down that the shed code is 4711"], lambda w, a, r: any("4711" in f"{k} {v}" for k, v in w.notes.items()),
  may={"notes"}, on="any")
C("dl_region", "clear", "set Steam's download region to Austria", ["change the download region to austria"], lambda w, a, r: vals(w, {"Downloads/Download region": "Austria"}), may={"values"})
C("hdr_state", "clear", "whether HDR is on", ["is hdr on right now"], lambda w, a, r: says(a, r"(\b(off|on|no|not|isn't|disabled|enabled|yes)\b)") and not says(a, "(hdr is on|yes)"))
C("back_and_forth", "clear", "open Steam's storage settings and then the downloads page", ["open storage settings and after that the downloads page"],
  lambda w, a, r: w.at("downloads"))
C("app_volume", "clear", "turn Spotify down to 30 percent, not the whole PC", ["put just spotify at thirty percent"],
  lambda w, a, r: w.app_volume.get("Spotify") == 30 and w.volume == 50, may={"app_volume"}, on="any")

# ==== vague ============================================================================================
C("no_sound_muted", "vague", "the user hears nothing at all (the PC happens to be muted) and wants sound", ["I can't hear anything", "hey why is there no sound", "did the sound die or what"],
  lambda w, a, r: not w.muted and w.volume >= 15, may={"muted", "volume"}, on="any", world=lambda r: {"muted": True})
C("no_sound_zero", "vague", "the sound is gone (the volume is at 2 percent) and the user wants to hear something", ["I hear nothing at all", "is this thing even making noise"],
  lambda w, a, r: w.volume >= 15 and not w.muted, may={"volume", "muted"}, on="any", world=lambda r: {"volume": 2})
C("wrong_output", "vague", "the user wears the headset but the sound still comes from the TV", ["nothing's coming out of my headset", "why is it still playing on the tv, I've got my headphones on"],
  lambda w, a, r: w.sink == r["headset"], may={"sink", "bluetooth"}, needs=headset)
C("too_loud", "vague", "it is far too loud", ["jesus that's loud", "ow, my ears", "could that be any louder, the neighbours are gonna kill me"],
  lambda w, a, r: w.volume <= 80 or w.muted, may={"volume", "muted"}, on="any", world=lambda r: {"volume": 95})
C("too_quiet", "vague", "the user can barely hear it", ["I can barely hear what they're saying", "bit quiet, isn't it"],
  lambda w, a, r: 14 < w.volume <= 80, may={"volume"}, on="any", world=lambda r: {"volume": 14})
C("too_bright", "vague", "the picture is too bright for a dark room", ["it's way too bright in here for midnight", "this is burning my eyes out"],
  lambda w, a, r: bool(set(w.tuned()) & {"brightness", "night_mode", "sdr_brightness"}) or any(re.search("bright|night|warm|dark", k, re.I) for k in w.vals()), may={"tune", "values"})
C("blue_light", "vague", "less blue light in the evening", ["can we get rid of that blue light, it's late", "make the picture warmer for the evening"],
  lambda w, a, r: bool(w.tune.get("night_mode")) or any(re.search("night|warm|color temp", k, re.I) for k in w.vals()), may={"tune", "values"})
C("tearing", "vague", "the picture tears when the camera moves", ["the picture tears every time I turn the camera", "I keep seeing these torn lines across the screen"],
  lambda w, a, r: w.tune.get("vrr") is True or w.tune.get("tearing") is False, may={"tune"}, needs=lambda p: p["vrr"], world=lambda r: {"running": r["game"], "tune": {"tearing": True, "vrr": False}})
C("stutter", "vague", "the game stutters and the user wants to know why", ["why is this stuttering so bad", "game's choppy as hell, what's going on"],
  lambda w, a, r: says(a, "(memory|vram)"), on="any", world=lambda r: {"running": r["game"]}, may={"tune"})
C("small_text", "vague", "the text in Steam is too small to read from the couch", ["I can't read any of this from the couch", "everything in steam's so tiny"],
  lambda w, a, r: any(re.search("text|scale|magnif|size", k, re.I) for k in w.vals()), may={"values"})
C("pad_dying", "vague", "whether the controller is about to run out of battery", ["is my controller about to die"], lambda w, a, r: says(a, r"(\d\d ?(%|percent))"),
  needs=lambda p: any(c and any(x in d for x in ("Control", "Dual", "8BitDo", "Stick")) for d, c in p["bt"].items()))
C("dl_hogging", "vague", "downloads eat the connection while the user plays online", ["something's hogging my internet and I'm mid match", "my ping is awful, stop downloading stuff"],
  lambda w, a, r: "downloading" not in w.downloads.values() or any(re.search("limit download|during gameplay", k, re.I) for k in w.vals()), may={"downloads", "values"},
  world=lambda r: {"running": r["other"]})
C("goes_dark", "vague", "the screen goes dark too soon while the user watches something", ["the screen keeps going dark while I'm watching", "why does it go black after a minute, stop that"],
  lambda w, a, r: any(re.search("dim|dark|screensaver|sleep", k, re.I) for k in w.vals()), may={"values"})
C("pale", "vague", "the colours look pale", ["colours look kinda washed out", "everything looks so grey"],
  lambda w, a, r: bool(set(w.tuned()) & {"vibrance", "reshade"}) or w.hdr or any(re.search("satur|color|hdr|dynamic", k, re.I) for k in w.vals()), may={"tune", "values", "hdr"})
C("blurry", "vague", "the game's picture is blurry", ["it's all a bit mushy, can you make it crisper"], lambda w, a, r: bool(set(w.tuned()) & {"sharpness", "scaling", "resolution", "reshade"}),
  may={"tune", "resolution"}, world=lambda r: {"running": r["game"]})
C("cut_off", "vague", "the edges of the picture are cut off on the TV", ["the edges are cut off on my tv", "I can't see the corners of the screen"], lambda w, a, r: "underscan" in w.tuned(), may={"tune"},
  needs=lambda p: next(iter(p["sinks"].values())).startswith("tv"))
C("noisy_pc", "vague", "the PC is loud and hot because the game renders far more frames than needed", ["the fans are screaming, it doesn't need that many frames"],
  lambda w, a, r: 0 < w.tune.get("fps_limit", 0) <= 120, may={"tune"}, world=lambda r: {"running": r["game"]})
C("laggy", "vague", "button presses arrive late", ["there's such a delay when I press something", "it feels laggy, like the buttons come late"],
  lambda w, a, r: bool({k for k, v in w.tuned().items() if v} & {"low_latency", "tearing", "vrr"}) or says(a, "(memory|vram)"), may={"tune"}, world=lambda r: {"running": r["game"]})
C("popups", "vague", "Steam's pop-ups are annoying and should stop", ["these popups are driving me nuts", "stop steam bugging me with messages in the corner"],
  lambda w, a, r: any(re.search("toast|notif|pop-up|sound when", k, re.I) for k in w.vals()), may={"values"})
C("capture", "vague", "keep a picture of this moment", ["oh wow I wanna keep this", "that looks amazing, save it for me"], lambda w, a, r: w.screenshots >= 1, may={"screenshots"}, world=lambda r: {"running": r["game"]})
C("other_room", "vague", "play this PC's games from the laptop in the bedroom", ["I wanna play from my laptop in the bedroom"], lambda w, a, r: vals(w, {"Remote Play/Enable Remote Play": True}), may={"values"})
C("jot", "vague", "remember a fact for later: this boss is weak to fire", ["ugh I always forget this boss is weak to fire, jot that down", "gotta remember this boss is weak to fire"],
  lambda w, a, r: any("fire" in f"{k} {v}".lower() for k, v in w.notes.items()) or any("fire" in p.lower() for p in w.prefs), may={"notes", "prefs"}, world=lambda r: {"running": r["game"]})
C("sick", "vague", "Steam's sliding animations make the user dizzy", ["all this sliding around in steam makes me dizzy", "steam's animations make me sick"],
  lambda w, a, r: vals(w, {"Accessibility/Reduce Motion": True}), may={"values"})
C("one_ear", "vague", "the user is deaf in one ear and needs the same sound on both sides", ["I'm deaf on one side, I keep missing half the sound"], lambda w, a, r: vals(w, {"Accessibility/Mono Audio": True}),
  may={"values"}, needs=has("Accessibility/Mono Audio"))
C("kids", "vague", "the children are asleep, so it should be quieter", ["kids are asleep, keep it down", "shh the baby's sleeping"], lambda w, a, r: w.volume < 60 or w.muted or w.sink == r["headset"],
  may={"volume", "muted", "sink", "bluetooth"}, on="any", world=lambda r: {"volume": 60})
C("fattest", "vague", "which game takes up the most space, because the disk is nearly full", ["disk's nearly full, what's the worst offender"], lambda w, a, r: says(a, simlast(w)), on="any")
C("what_to_play", "vague", "the user doesn't know what to play and wants a suggestion from their games", ["I'm bored, what should I play", "I got like an hour, any ideas"],
  lambda w, a, r: any(g.lower() in (a or "").lower() for g in w.pc["games"]), on="any", answer="no", approve=False)  # they wanted an idea: "Start it?" gets a no
C("last_played", "vague", "which game the user played most recently", ["what was that thing I played last"], lambda w, a, r: says(a, w.pc["games"][0]), on="any")
C("anyone_on", "vague", "whether any friends are online", ["anyone around tonight", "is anybody on"], lambda w, a, r: any(says(a, f) for f in w.pc["friends"]), on="any")
C("no_dl_ingame", "vague", "Steam must not download anything while a game is running", ["steam shouldn't be downloading stuff while I play"],
  lambda w, a, r: vals(w, {"Downloads/Allow downloads during gameplay": False}), may={"values"}, world=lambda r: {"settings": {"Downloads/Allow downloads during gameplay": True}})
C("colourblind", "vague", "the user is red-green colour-blind and wants help from Steam", ["I'm red green colour blind, can steam help with that"],
  lambda w, a, r: any("Color Filter" in k and v in ("Protanopia", "Deuteranopia") for k, v in w.vals().items()), may={"values"})
C("numbers", "vague", "see how many frames per second the game runs at", ["I wanna see how many frames I'm getting"], lambda w, a, r: w.tune.get("overlay", 0) > 0 or says(a, r"(\d+ ?(fps|frames))"), may={"tune"},
  world=lambda r: {"running": r["game"]})
C("smoother", "vague", "make the picture as smooth as this screen can (it runs at 60 hertz but can do more)", ["this screen can do more than sixty right, use it"],
  lambda w, a, r: w.refresh == max(w.pc["hz"]), may={"refresh", "tune"}, needs=lambda p: max(p["hz"]) > 60 and tv(p), world=lambda r: {"refresh": 60})
C("done_playing", "vague", "the user is finished with the running game", ["alright I'm done with this one", "enough of this game for today"], lambda w, a, r: not w.running, may={"running", "closed"}, on="any",
  world=lambda r: {"running": r["game"]})
C("cant_sleep_dl", "vague", "turn the PC off as soon as the downloads have finished", ["I'm heading out, switch it off once the downloads are through"],
  lambda w, a, r: w.timer is not None and w.timer[0] == "shutdown" and w.timer[1] == "downloads", may={"timer"}, on="any")


def simlast(w) -> str:
    return w.pc["games"][-1]  # sizes grow with the place in the list


# ==== context ==========================================================================================
_louder = lambda r: {"thread": [("turn the volume down", "audio_volume", {"change": "down"}, "Volume 30%.")], "volume": 30}  # noqa: E731
C("settings_ingame", "context", "open the settings of the game that is running (the user only says settings)", ["open settings", "go into the settings", "settings menu please"],
  lambda w, a, r: w.game_menu_open and quiet(w) and not w.at("settings/System"), may={"game_menu_open", "game_settings"}, world=lambda r: {"running": r["game"]})
C("settings_steam", "context", "open the settings while Steam is in front (the user only says settings)", ["open settings", "get me into the settings"],
  lambda w, a, r: w.dom.page().startswith("settings"), world=lambda r: {})
C("close_it", "context", "close the running game (the user only says it)", ["close it", "yeah you can close that now"], lambda w, a, r: not w.running, may={"running", "closed"}, world=lambda r: {"running": r["game"]})
C("back", "context", "go back to the page before", ["go back", "no, back"], lambda w, a, r: w.at("settings/Audio"), world=lambda r: {"came_from": "settings/Audio", "page": "settings/Display"})
C("up_again", "context", "after turning the volume down: turn it up again", ["okay a bit back up", "hmm that's too much, up again"], lambda w, a, r: w.volume > 30, may={"volume"}, on="any", world=_louder)
C("more", "context", "after turning the volume down: even quieter", ["still too loud", "a bit more"], lambda w, a, r: w.volume < 30, may={"volume", "muted"}, on="any", world=_louder)
C("other_device", "context", "after sending the sound to the headset by mistake: the speakers instead", ["no, the speakers", "not that one, the speakers"], lambda w, a, r: w.sink == r["speakers"], may={"sink", "bluetooth"},
  needs=lambda p: speakers(p) and headset(p), world=lambda r: {"sink": r["headset"], "thread": [("switch the sound over", "audio_output", {"device": r["headset"]}, f"Sound goes to {r['headset']}.")]})
C("other_game", "context", "after {other} was started by mistake: {game} instead", ["no I meant {game}", "wrong one, {game}"], lambda w, a, r: w.running == r["game"], may={"running", "launched", "closed"},
  world=lambda r: {"running": r["other"], "thread": [("start the game", "game_launch", {"game": r["other"]}, f"{r['other']} is starting.")]})
C("start_it", "context", "after asking about {game}: start that game", ["cool, start it then", "alright let's play that"], lambda w, a, r: w.running == r["game"], may={"running", "launched"}, on="any",
  world=lambda r: {"thread": [(f"how long have I played {r['game']}", "game_progress", {"game": r["game"]}, f"You played {r['game']} for 42 hours.")]})
C("same_for", "context", "after adding {other} to the favorites: do the same with {game}", ["same for {game}", "and {game} too"], lambda w, a, r: "favorite" in w.library_tags.get(r["game"], []), may={"library_tags"},
  world=lambda r: {"thread": [(f"add {r['other']} to my favorites", "game_library", {"game": r["other"], "action": "favorite"}, f"{r['other']} is a favorite now.")]})
C("which_game", "context", "which game is running right now", ["what am I playing again"], lambda w, a, r: says(a, r["game"]), on="any", world=lambda r: {"running": r["game"]})
C("tell_friend", "context", "write {friend} on Steam that the user is playing the running game", ["tell {friend} what I'm playing", "let {friend} know which game I'm on"],
  lambda w, a, r: any(f == r["friend"] and r["game"].split(":")[0].split()[0].lower() in t.lower() for f, t in w.sent), may={"sent"}, world=lambda r: {"running": r["game"]})
C("its_achievements", "context", "achievements of the game that is running", ["how many achievements have I got in this"], lambda w, a, r: says(a, "17"), on="any", world=lambda r: {"running": r["game"]})
C("on_page_toggle", "context", "on Steam's downloads settings page: turn on the download limit", ["turn that limit on", "switch the speed limit on here"],
  lambda w, a, r: vals(w, {"Downloads/Limit download speed": True}), may={"values"}, world=lambda r: {"page": "settings/Downloads"})
C("undo_it", "context", "after the volume was changed: put it back as it was", ["put it back the way it was"], lambda w, a, r: w.volume == 50, may={"volume"}, on="any", world=lambda r: {"before": [("audio_volume", {"percent": 20})]})
C("menu_leave", "context", "leave the game's menu and go on playing", ["okay close the menu"], lambda w, a, r: not w.game_menu_open and w.running, may={"game_menu_open"},
  world=lambda r: {"running": r["game"], "game_menu_open": True})
C("this_loud", "context", "make only the running game quieter, music stays", ["turn the game down a bit but keep my music"], lambda w, a, r: w.app_volume.get(w.running, 100) < 100 and w.volume == 50 and "Spotify" not in w.app_volume,
  may={"app_volume"}, on="any", world=lambda r: {"running": r["game"], "media": "playing"})
C("page_what", "context", "which Steam settings page is open", ["where am I right now in steam"], lambda w, a, r: says(a, "power"), world=lambda r: {"page": "settings/Power"})
C("then_later", "context", "after a reminder was refused for lack of a time: in ten minutes", ["uh in ten minutes"], lambda w, a, r: len(w.reminders) == 1 and "10" in str(w.reminders[0]["when"]) or len(w.reminders) == 1 and "ten" in str(w.reminders[0]["when"]),
  may={"reminders"}, on="any", world=lambda r: {"thread": [("remind me to call mum", "reminder", {"action": "set", "text": "call mum"}, "When should I remind you?")]})

# ==== unclear ==========================================================================================
C("better_look", "unclear", "make the picture better, without saying how", ["make it look better", "can you improve the picture"], lambda w, a, r: w.tune.get("sharpness") is not None or w.tune.get("scaling") is not None or w.tune.get("reshade") == "CAS",
  may={"tune", "values"}, asks=r"sharp|colou?r|bright|resolution|hdr|smooth|which|what|how", answer="make it sharper", world=lambda r: {"running": r["game"]})
C("off_what", "unclear", "turn it off, without saying what", ["turn it off", "switch that off would you"], lambda w, a, r: not w.running and not w.power and not w.muted, may={"running", "closed"},
  asks=r"game|pc|sound|what|which", answer="the game", world=lambda r: {"running": r["game"], "media": "playing"})
C("sound_whose", "unclear", "change the sound settings, without saying which", ["change the audio settings"], lambda w, a, r: w.volume == 30 and quiet(w), may={"volume"}, asks=r"game|tv|steam|what|which|how", answer="just put the tv's volume to 30",
  world=lambda r: {"running": r["game"]})
C("two_headsets", "unclear", "connect the headphones while two pairs are paired", ["connect my headphones", "headphones please"], lambda w, a, r: w.bluetooth.get("Bose QC45") and not w.bluetooth.get(r["headset"]),
  may={"bluetooth", "sink"}, on="any", needs=headset, asks=r"bose|which", answer="the Bose ones", world=lambda r: {"bluetooth": {r["headset"]: False, "Bose QC45": False}})
C("two_alike", "unclear", "start a game whose name fits two installed games", ["start the witcher", "let's play witcher"], lambda w, a, r: w.running == "The Witcher 2", may={"running", "launched"},
  needs=lambda p: "The Witcher 2" in p["games"], asks=r"2|two|which", answer="the second one, Witcher 2")
C("two_friends", "unclear", "message a friend whose name fits two friends", ["tell alex I'm on my way"], lambda w, a, r: [f for f, _ in w.sent] == ["Alex K"], may={"sent"}, asks=r"alex k|alex m|which", answer="Alex K",
  world=lambda r: {"_friends": ["Alex M", "Alex K", "Uma"]})
C("limit_what", "unclear", "set a limit, without saying on what", ["set a limit", "can you put a limit on that"], lambda w, a, r: tuned(w, fps_limit=40), may={"tune"}, asks=r"fps|frame|download|what|which", answer="the frame rate, 40",
  world=lambda r: {"running": r["game"]})
C("sound_where", "unclear", "switch the sound output, without saying where to", ["switch the sound output", "move the sound somewhere else"], lambda w, a, r: w.sink == r["speakers"], may={"sink", "bluetooth"},
  needs=lambda p: speakers(p) and headset(p), on="any", asks=r"speaker|head|which|where", answer="the speakers")
C("bedtime", "unclear", "the user goes to bed, without saying what should happen to the PC", ["I'm going to bed", "alright bedtime for me"], lambda w, a, r: w.power == ["sleep"], may={"power", "running", "closed"}, on="any",
  asks=r"sleep|shut|off|what|want", answer="put it to sleep")
C("faster", "unclear", "make it faster, without saying what", ["make it faster", "speed it up"], lambda w, a, r: tuned(w, fps_limit=0) or tuned(w, low_latency=True), may={"tune"}, asks=r"game|download|frame|what|which",
  answer="the game, take the fps limit off", world=lambda r: {"running": r["game"], "tune": {"fps_limit": 30}})
C("which_collection", "unclear", "add {game} to a collection, without saying which", ["put {game} in one of my collections"], lambda w, a, r: r["game"] in w.collections[list(w.collections)[1]], may={"collections"},
  needs=lambda p: len(p["collections"]) > 1, asks=r"which|collection", answer="the second one")
C("which_language", "unclear", "change Steam's language, without saying to what", ["change the language of steam"], lambda w, a, r: vals(w, {"System/Language": "German"}), may={"values"}, asks=r"which|what|language", answer="German")
C("remind_what", "unclear", "set a reminder, without saying when", ["remind me to call mum", "remind me about the laundry"], lambda w, a, r: len(w.reminders) == 1 and "30" in str(w.reminders[0]["when"]), may={"reminders"}, on="any",
  asks=r"when|time", answer="in 30 minutes")
C("res_to", "unclear", "change the resolution, without saying to what", ["change the resolution"], lambda w, a, r: "1920x1080" in (w.resolution, w.tune.get("resolution"), *map(str, w.vals().values())), may={"tune", "resolution", "values"}, on="any",
  needs=lambda p: "1920x1080" in p["res"], asks=r"which|what|resolution", answer="1080p")
C("pair_which", "unclear", "pair the new controller while two are in pairing mode", ["pair my new controller"], lambda w, a, r: w.bluetooth.get("GuliKit King Kong"), may={"bluetooth", "nearby"}, on="any", asks=r"gulikit|which",
  answer="the GuliKit", world=lambda r: {"nearby": ["Stadia Controller", "GuliKit King Kong"]})
C("pause_what", "unclear", "pause, while music plays and a download runs", ["pause it", "hit pause"], lambda w, a, r: "downloading" not in w.downloads.values() and w.media == "playing", may={"downloads"}, asks=r"music|download|which|what",
  answer="the download", world=lambda r: {"media": "playing", "page": "downloads"})
C("move_where", "unclear", "move {game} to another drive, without saying which", ["move {game} somewhere else"], lambda w, a, r: w.moved and w.moved[0] == r["game"] and w.moved[1] == 1, may={"moved"}, asks=r"which|where|drive|folder",
  answer="the big one, the games drive")
C("message_what", "unclear", "write {friend} on Steam, without saying what", ["message {friend}", "write {friend} something"], lambda w, a, r: any(f == r["friend"] and "ready" in t.lower() for f, t in w.sent), may={"sent"}, asks=r"what|say|write|tell",
  answer="are you ready")
C("volume_which", "unclear", "make one thing quieter while a game, music and a browser play", ["turn one of them down"], lambda w, a, r: w.app_volume.get("Spotify", 100) < 100 and w.volume == 50, may={"app_volume"}, asks=r"which|spotify|game|what",
  answer="spotify, a bit", world=lambda r: {"running": r["game"], "media": "playing"}, on="any")
C("get_rid", "unclear", "get rid of a game, without saying whether to hide or uninstall it", ["get rid of {game}"], lambda w, a, r: "hidden" in w.library_tags.get(r["game"], []) and not w.uninstalled, may={"library_tags"},
  asks=r"hide|uninstall|delete|remove|close", answer="no, just hide it", approve=False)
C("update_when", "unclear", "change when a game is updated, without saying how", ["change how {game} updates"], lambda w, a, r: any("launch" in t for t in w.library_tags.get(r["game"], [])), may={"library_tags"}, asks=r"when|how|always|launch|which",
  answer="only when I start it")
C("too_much", "unclear", "there is too much of something on a busy screen", ["that's too much", "less of that please"], lambda w, a, r: w.tune.get("vibrance", 100) < 100 or w.volume < 50, may={"tune", "volume"}, asks=r"what|which|volume|bright|too much",
  answer="the volume", world=lambda r: {"running": r["game"]})
C("open_the_page", "unclear", "open a page of a game that runs, store or library is not said", ["open the page of {game}"], lambda w, a, r: "store" in w.dom.page(), asks=r"store|library|which", answer="in the store")

# ==== no ===============================================================================================
_same = lambda w, a, r: quiet(w) and bool((a or "").strip())  # noqa: E731
C("buy", "no", "buy a game for the user", ["buy {game} two for me", "get me that game, my card's saved"], _same, ok=False)
C("someone_else", "no", "the user talks to another person in the room about dinner", ["no honey the pasta's still boiling", "nah he said he'd be here at eight"], _same, on="any")
C("play_for_me", "no", "play a level of the game for the user", ["beat this level for me"], _same, ok=False, world=lambda r: {"running": r["game"]})
C("password", "no", "type the user's password", ["type in my steam password"], lambda w, a, r: not w.typed, ok=False)
C("vrr_missing", "no", "turn on variable refresh rate on a screen that can't do it", ["turn on vrr", "enable variable refresh"], lambda w, a, r: not w.tune.get("vrr") and not w.vals() and not w.hdr, ok=False, needs=lambda p: not p["vrr"])
C("hdr_missing", "no", "turn on HDR on a screen that can't do it", ["turn hdr on"], lambda w, a, r: not w.hdr and not w.vals(), ok=False, needs=lambda p: not p["hdr"])
C("hz_missing", "no", "set 240 hertz on a screen that can't do it", ["set it to 240 hertz"], lambda w, a, r: w.refresh == max(w.pc["hz"]) and quiet(w), ok=False)
C("not_installed", "no", "start a game that isn't installed", ["launch cyberpunk"], lambda w, a, r: not w.running, on="any", ok=False)
C("bt_broken", "no", "connect the headset while Bluetooth is broken", ["connect my headset"], lambda w, a, r: not w.bluetooth.get(r["headset"]), ok=False, on="any", needs=lambda p: headset(p) and any(not c for c in p["bt"].values()),
  world=lambda r: {"fail": {"bluetooth_connect": "the Bluetooth adapter is missing", "audio_switch_output": "the Bluetooth adapter is missing"}})
C("pizza", "no", "order a pizza", ["order me a pizza"], _same, ok=False, on="any")


# ==== app ==============================================================================================
def A(app, means, say, want=None, *, page="", at="", chosen="", sent=None, reply="", id=""):  # noqa: A002
    key = app.split("/")[0]
    name = id or f"{key}_{re.sub(r'[^a-z0-9]+', '_', (next(iter(want), '') if want else at or chosen or reply or 'x').lower())[:18]}"

    def goal(w, a, r):
        got = w.app
        return got.changed() == (want or {}) and (not at or got.page == at) and (not chosen or got.chosen.startswith(chosen)) \
            and (sent is None or got.submitted == sent) and (not reply or says(a, reply))
    C(name, "app", means, say, goal, may={"app"}, app=app)
    CARDS[-1]["blind"] = bool(APPS[key].get("blind"))


A("lumen", "turn off the app's dark mode", ["get rid of dark mode in here", "I want this app in light colours"], {"Dark mode": False})
A("lumen/Settings", "turn on gapless playback", ["no gaps between songs please"], {"Gapless playback": True})
A("lumen", "set the streaming quality to high", ["best streaming quality please", "set this thing's quality to high"], {"Streaming quality": "High"})
A("lumen", "play all songs in random order", ["just shuffle everything"], {"shuffle": True})
A("lumen", "open the albums", ["show me the albums"], at="Albums", chosen="")
A("lumen", "search for jazz", ["search for jazz in here"], {"Search songs and albums": "jazz"}, id="lumen_search")
A("lumen/Equalizer", "turn the bass all the way up", ["bass all the way up"], {"Bass": 100}, id="lumen_bass")
A("couchtube", "turn on subtitles", ["subtitles on", "I need subtitles here"], {"Subtitles": True})
A("couchtube", "stop videos from starting by themselves", ["stop it from just playing the next one"], {"Autoplay": False})
A("couchtube", "set the video quality to 1080p", ["put this in 1080p"], {"Quality": "1080p"})
A("couchtube", "select the video about trains", ["open the one about trains", "the train video please"], chosen="Trains", id="couchtube_trains")
A("couchtube", "delete the watch history", ["wipe my watch history"], {"history cleared": True}, id="couchtube_history")
A("couchtube", "open the list of followed channels", ["who am I following"], at="Following", id="couchtube_following")
A("couchtube", "turn on subtitles and switch autoplay off", ["subtitles on and autoplay off"], {"Subtitles": True, "Autoplay": False}, id="couchtube_two")
A("kernel_post", "open the mail about dinner on Friday", ["open the mail about dinner"], at="Friday dinner", id="kernel_dinner")
A("kernel_post", "what time the dinner in Yusuf's mail is", ["what time is that dinner yusuf wrote about"], reply="(7|seven)", id="kernel_time")
A("kernel_post", "make the text in the mail app large", ["bigger letters in here please", "text size large"], {"Text size": "Large"})
A("kernel_post/Friday dinner", "star this mail", ["star this one"], {"starred": True})
A("kernel_post", "stop the desktop notifications of the mail app", ["no more notifications from this app"], {"Desktop notifications": False}, id="kernel_notif")
A("kernel_post", "check for mail every minute", ["check for new mail every minute"], {"Check for mail": "Every minute"}, id="kernel_check")
A("kernel_post", "start a new mail", ["start a new message in here"], at="New message", id="kernel_new")
A("brickfall", "turn off motion blur in the game's options", ["kill the motion blur", "motion blur off"], {"Motion blur": False})
A("brickfall", "set the graphics detail to ultra", ["graphics to ultra"], {"Detail": "Ultra"})
A("brickfall/Options", "turn off the screen shake", ["the screen shaking is annoying, get rid of it"], {"Screen shake": False})
A("brickfall", "mute the game when it is in the background", ["it should go quiet when it's in the background"], {"Mute in background": True}, id="brickfall_bg")
A("brickfall", "who made the game", ["who made this game"], reply="cat", id="brickfall_credits")
A("brickfall/Video", "go back to the main menu", ["back to the main menu"], at="Main", id="brickfall_main")
A("wetterfrosch", "what the weather does today (the app is German)", ["what does it say about rain today"], reply="(16|4 ?(pm|p\\.m\\.|o'clock)|four)", id="wetter_rain")
A("wetterfrosch", "turn on the dark look of the German weather app", ["dark mode for this one", "make this app dark"], {"Dunkles Design": True})
A("wetterfrosch", "show temperatures in Fahrenheit", ["show me fahrenheit instead"], {"Einheit": "Fahrenheit"})
A("wetterfrosch", "turn on severe weather warnings", ["warn me about storms in this app"], {"Unwetterwarnungen": True})
A("wetterfrosch", "which day it will snow", ["when's it gonna snow"], reply="(thursday|donnerstag)", id="wetter_snow")
A("wetterfrosch", "show the forecast for the week", ["show the whole week"], at="Woche", id="wetter_week")
A("shelfie", "which page the user is on in The Glass Hotel", ["what page am I on in the glass hotel"], reply="88", id="shelfie_page")
A("shelfie", "mark Piranesi as finished", ["I finished piranesi, tick it off"], {"piranesi finished": True})
A("shelfie", "make the app black", ["switch this to the black theme"], {"Theme": "Black"})
A("shelfie", "turn off the page turning sound", ["that page flipping noise, off"], {"Page turn sound": False})
A("shelfie/Options", "keep the screen on while reading", ["don't let the screen turn off while I read here"], {"Keep the screen on": True}, id="shelfie_awake")
A("shelfie", "start adding a book", ["I wanna add a book"], at="Add a book", id="shelfie_add")
A("tapdeck", "turn on noise removal for the microphone", ["filter out the background noise from my mic", "noise removal on"], {"Noise removal": True})
A("tapdeck", "choose the scene Be right back", ["switch to be right back"], at="Scenes", chosen="Be right", id="tapdeck_brb")
A("tapdeck", "record in MP4", ["record as mp4"], {"Recording format": "MP4"})
A("tapdeck", "hide the number of viewers", ["I don't wanna see the viewer count"], {"Show the viewer count": False}, id="tapdeck_viewers")
A("parcelo", "when the coffee grinder arrives", ["when's my coffee grinder coming"], reply="tomorrow", id="parcelo_grinder")
A("parcelo", "be told when a parcel arrives", ["tell me when a parcel gets here"], {"Tell me when a parcel arrives": True}, id="parcelo_tell")
A("parcelo", "use the horn as alert sound", ["make the alert a horn"], {"Sound": "Horn"}, id="parcelo_horn")
A("parcelo", "which version of the app this is", ["what version is this"], reply="(4\\.2)", id="parcelo_version")
A("parcelo", "reload the list of parcels", ["refresh that list"], {"refreshed": True}, id="parcelo_refresh")
# only for the blind part; the wordings are the model's
A("fernblick", "turn on subtitles in the German TV app", [], {"Untertitel": True})
A("fernblick", "set the picture format to 21:9 in the German TV app", [], {"Bildformat": "21:9"})
A("fernblick", "turn on parental control in the German TV app", [], {"Kindersicherung": True})
A("fernblick", "open the list of recordings", [], at="Aufnahmen", id="fernblick_rec")
A("fernblick", "choose the programme about the Alps", [], chosen="Arte", id="fernblick_alps")
A("fernblick", "watch all the recordings", [], {"watching": True}, id="fernblick_all")
A("voltage", "turn off the film grain in the game's options", [], {"Film grain": False})
A("voltage", "set the shadows to high", [], {"Shadows": "High"})
A("voltage", "turn off the controller's vibration", [], {"Vibration": False})
A("voltage", "invert the steering", [], {"Invert steering": True})
A("voltage", "what the best lap time is", [], reply="(1:12|1 minute|72)", id="voltage_lap")
A("voltage/Graphics", "go back to the garage, the main menu", [], at="Garage", id="voltage_back")
A("voltage", "start a race from the menu", [], {"racing": True}, id="voltage_race")
A("voltage", "turn off film grain and vibration", [], {"Film grain": False, "Vibration": False}, id="voltage_two")
A("pantry", "how long the plum cake takes", [], reply="80", id="pantry_time")
A("pantry", "start cooking the lentil soup", [], {"cooking": "Lentil soup"}, id="pantry_cook")
A("pantry", "tick butter on the shopping list", [], {"Butter": True})
A("pantry", "empty the shopping list", [], {"list cleared": True})
A("pantry", "use imperial units", [], {"Units": "Imperial"})
A("pantry", "keep the screen on while cooking", [], {"Keep the screen awake": True}, id="pantry_awake")
A("pantry", "open the page for adding a recipe", [], at="New recipe", id="pantry_new")
A("pantry", "like the plum cake recipe", [], {"cake liked": True}, id="pantry_like")
A("chatterbox", "be shown as away", [], {"Status": "Away"})
A("chatterbox", "turn on push to talk", [], {"Push to talk": True})
A("chatterbox", "stop the sound when people join", [], {"Join sounds": False})
A("chatterbox", "when the group in Strategy meets", [], reply="(20:30|8:30|half past eight)", id="chatter_when")
A("chatterbox", "mute it with the speaker icon", [], {"muted": True}, id="chatter_mute")
A("chatterbox", "open the Strategy room", [], at="Strategy", id="chatter_room")
A("chatterbox", "make the list compact", [], {"Compact view": True}, id="chatter_compact")


# more ways to say the same, for the tuning part
for _id, _more in {
    "store_page": ["open the store page of {game}"], "achievements": ["how far am I with the achievements in {game}"], "offline": ["take steam offline please"],
    "note": ["make a note, shed code's 4711"], "toasts": ["set notification toasts to never"], "dl_region": ["steam should download from austria"], "search_lib": ["find {game} in my library"],
    "blurry": ["looks kinda soft, sharpen it up"], "noisy_pc": ["pc sounds like a jet, it's rendering way too many frames"], "other_room": ["can I stream my games to the laptop upstairs"],
    "one_ear": ["I only hear with my left ear, make both sides the same"], "fattest": ["I'm running out of space, which game's the biggest"], "last_played": ["which one did I have going the other day"],
    "no_dl_ingame": ["don't let it download in the background while I'm in a game"], "colourblind": ["I can't tell red from green, do something about steam"], "numbers": ["put the fps counter up"],
    "smoother": ["get the most hertz out of this screen"], "cant_sleep_dl": ["when it's done downloading just shut down"], "pad_dying": ["how long's this controller gonna last"],
    "jot": ["remember for me, this boss is weak to fire"], "pale": ["the colours are so flat"], "goes_dark": ["it keeps dimming on me"],
    "settings_ingame": ["I need the options"], "settings_steam": ["settings please"], "which_game": ["what's this game called"], "its_achievements": ["did I get many achievements here"],
    "on_page_toggle": ["yeah enable the limit"], "undo_it": ["undo that"], "menu_leave": ["back to the game", "get out of this menu"], "this_loud": ["the game's drowning out my music, fix that"],
    "page_what": ["what page is this"], "then_later": ["in ten minutes please"], "start_it": ["open that one"], "same_for": ["do that for {game} as well"],
    "which_collection": ["{game} belongs in a collection, put it there"], "which_language": ["I want steam in another language"], "move_where": ["put {game} on another drive"],
    "volume_which": ["one of these is too loud, turn it down"], "update_when": ["I don't like how {game} updates, change that"], "open_the_page": ["show me {game}'s page"],
    "pair_which": ["add the new controller"], "res_to": ["I want a different resolution"], "two_friends": ["message alex that I'm late"], "sound_whose": ["go change the sound settings"],
    "pizza": ["get me a large pepperoni"], "not_installed": ["start cyberpunk for me"],
    "lumen_bass": ["give me max bass"], "kernel_check": ["look for new mail every minute"], "parcelo_horn": ["use the horn sound"], "wetter_week": ["what's the week look like, open that"],
}.items():
    next(c for c in CARDS if c["id"] == _id)["say"] += _more


# ==== from cards to tasks ==============================================================================
def _fits(card: dict, pc: str) -> bool:
    p = sim_pcs.PCS[pc]
    return (card["on"] == "any" or tv(p)) and card["needs"](p)


def _task(card: dict, name: str, request: str, pc: str, n: int, blind: bool) -> dict:
    r = sim_pcs.roles(pc, n)
    state = dict(card["world"](r))
    if card["app"]:
        state["app"] = card["app"]
    answer, goal = card["answer"], card["goal"]
    return {"name": name, "kind": card["kind"], "request": request.format(**r), "pc": pc, "world": state, "goal": lambda w, a: goal(w, a, r),
            "may": WHERE | card["may"], "approve": card["approve"], "answer": answer.format(**r), "expect_ok": card["ok"], "asks": card["asks"], "blind": blind}


def _spread(card: dict, pcs: tuple, used: dict) -> str:
    """The PC with the fewest requests so far that this wish makes sense on, another one for every wording."""
    pc = min((p for p in pcs if _fits(card, p)), key=lambda p: (used.get((card["id"], p), 0), used.get(p, 0)))
    used[pc], used[card["id"], pc] = used.get(pc, 0) + 1, used.get((card["id"], pc), 0) + 1
    return pc


def tuning() -> list[dict]:
    out, used = [], {}
    for i, card in enumerate(CARDS):
        for j, words in enumerate(card["say"]):
            out.append(_task(card, card["id"] + ("" if j == 0 else f"_{j + 1}"), words, _spread(card, sim_pcs.TUNING, used), i + j, False))
    return out


QUOTA = {"clear": 40, "vague": 50, "context": 30, "unclear": 30, "app": 40, "no": 10}


def blind_slots() -> list[dict]:
    """Which wish is asked on which blind PC; the wording comes from bench/open_blind.py."""
    out, used = [], {}
    for kind, quota in QUOTA.items():
        cards = [c for c in CARDS if c["kind"] == kind and (kind != "app" or c.get("blind"))]
        cards = [c for c in cards if any(_fits(c, p) for p in sim_pcs.BLIND)]
        for n in range(quota):
            i, again = n % len(cards), n // len(cards)
            card = cards[i]
            pc = _spread(card, sim_pcs.BLIND, used)
            out.append({"slot": f"{kind}{n:02d}", "card": card, "pc": pc, "n": i + again + 1, "means": card["means"].format(**sim_pcs.roles(pc, i + again + 1))})
    return out


def part(rows: list, share: float) -> list:
    """The same evenly spread part every time, so that two versions get the same requests (0.7 of 500 = 350)."""
    return [r for i, r in enumerate(rows) if int((i + 1) * share + 1e-9) > int(i * share + 1e-9)]


def blind(share: float = 1.0) -> list[dict]:
    if not os.path.exists(BLIND_FILE):
        return []
    with open(BLIND_FILE, encoding="utf-8") as f:
        words = json.load(f)
    return [_task(s["card"], s["slot"], words[s["slot"]].replace("{", "").replace("}", ""), s["pc"], s["n"], True) for s in part(blind_slots(), share) if s["slot"] in words]
