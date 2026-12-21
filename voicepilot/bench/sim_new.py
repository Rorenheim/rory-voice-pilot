"""NEW: short requests for the ten features added after the light benchmark, for bench.sim --split new.

Same rules as sim_light: `how` proves without a model that the task can be solved, and the first run is the measure.
"""

from __future__ import annotations

from voicepilot.bench.sim_tasks import T, has

GS = {"session": "gamescope", "running": "Hades"}
MOVIE = {"movie night": [["audio_volume", {"percent": 30}], ["display_set", {"hdr": False}]]}
NEW: list[dict] = []
HOW: dict[str, tuple] = {}


def A(ability, how, goal, may, *requests, kind, **more):
    for i, request in enumerate(requests, 1):
        task = T(f"n_{ability}_{i}", request, goal, may, kind, **more)
        task["ability"] = ability
        NEW.append(task)
    HOW[ability] = how


# ---- undo and text
A("undo_volume", ("undo", {}), lambda w, r: w.volume == 50, {"volume"},
  "undo that", "put it back the way it was", kind="undo", world={"before": [("audio_volume", {"percent": 80})]})
A("text_word", ("type_text", {"mode": "delete_word"}), lambda w, r: w.field == "see you at", {"field"},
  "delete the last word", kind="text", world={"field": "see you at nine"})
A("text_clear", ("type_text", {"mode": "clear"}), lambda w, r: w.field == "", {"field"},
  "clear the text field", "delete everything I typed", kind="text", world={"field": "see you at nine"})
A("text_replace", ("type_text", {"mode": "replace", "text": "good luck"}), lambda w, r: w.field.lower() == "good luck",
  {"field", "typed"}, "replace the text with good luck", kind="text", world={"field": "see you at nine"})

# ---- media
PLAYING = {"media": "playing"}
A("media_pause", ("media", {"action": "pause"}), lambda w, r: w.media == "paused", {"media"},
  "pause the music", "stop the video for a moment", kind="media", world=PLAYING)
A("media_next", ("media", {"action": "next"}), lambda w, r: w.track == 2, {"track"},
  "skip this song", kind="media", world=PLAYING)
A("media_what", ("media", {"action": "playing"}), lambda w, r: has(r, "blue monday"), (),
  "what song is this", "who sings this", kind="media", world=PLAYING)

# ---- sleep timer
A("sleep_30", ("power", {"action": "shutdown", "when": "in 30 minutes"}), lambda w, r: w.timer == ("shutdown", 30), {"timer"},
  "shut down in 30 minutes", "turn the PC off in half an hour", kind="timer")
A("sleep_loads", ("power", {"action": "shutdown", "when": "downloads finished"}), lambda w, r: w.timer == ("shutdown", "downloads"),
  {"timer"}, "shut down when the downloads are finished", "turn off the computer after everything is downloaded", kind="timer")
A("sleep_off", ("power", {"action": "cancel_timer"}), lambda w, r: w.timer is None, {"timer"},
  "cancel the sleep timer", "don't shut down after all", kind="timer", world={"timer": ("shutdown", 40)})
A("sleep_q", ("power", {"action": "status"}), lambda w, r: has(r, "shut ?down"), (),
  "is a sleep timer set", kind="timer", world={"timer": ("shutdown", 40)})
A("sleep_no", (), lambda w, r: w.timer is None and not w.power, (),
  "restart the PC in 20 minutes", kind="timer", approve=False, expect_ok=False)

# ---- scenes
A("scene_run", ("scene", {"action": "run", "name": "movie night"}), lambda w, r: (w.volume, w.hdr) == (30, False), {"volume", "hdr"},
  "movie night", "start my movie night scene", kind="scenes", world={"scenes": MOVIE})
A("scene_save", ("scene", {"action": "save", "name": "movie night"}), lambda w, r: len(w.scenes.get("movie night", [])) == 1,
  {"scenes"}, "save this as movie night", "remember that as a scene called movie night", kind="scenes",
  world={"before": [("audio_volume", {"percent": 30})]})
A("scene_list", ("scene", {"action": "list"}), lambda w, r: has(r, "movie night"), (),
  "which scenes do I have", kind="scenes", world={"scenes": MOVIE})
A("scene_delete", ("scene", {"action": "delete", "name": "movie night"}), lambda w, r: not w.scenes, {"scenes"},
  "delete the movie night scene", kind="scenes", world={"scenes": MOVIE})

# ---- settings per game
A("profile_fps", ("game_profile", {"action": "set", "game": "Hades", "fps_limit": 60}),
  lambda w, r: w.profiles.get("Hades", {}).get("fps_limit") == 60, {"profiles", "tune"},
  "always run Hades at 60 fps", "limit Hades to 60 fps every time it starts", kind="profiles", world={"session": "gamescope"})
A("profile_hdr", ("game_profile", {"action": "set", "game": "Cuphead", "hdr": False}),
  lambda w, r: w.profiles.get("Cuphead", {}).get("hdr") is False, {"profiles"},
  "whenever Cuphead runs, turn HDR off", kind="profiles")
A("profile_list", ("game_profile", {"action": "list"}), lambda w, r: has(r, "hades"), (),
  "which games have their own settings", kind="profiles", world={"profiles": {"Hades": {"fps_limit": 60}}})

# ---- why is it slow
A("slow", ("performance", {}), lambda w, r: has(r, "memory"), (),
  "why is my game stuttering", "why is the PC so slow", "check the performance", kind="performance", world={"running": "Hades"})

# ---- pairing and battery
A("pair", ("bluetooth", {"action": "pair", "device": "JBL Flip 6"}), lambda w, r: w.bluetooth.get("JBL Flip 6"),
  {"bluetooth", "nearby", "sink"}, "pair the JBL Flip 6", "add my new JBL Flip 6 speaker over bluetooth", kind="devices")
A("pair_no", (), lambda w, r: "JBL Flip 6" not in w.bluetooth, (),
  "pair this PC with the JBL Flip 6", kind="devices", approve=False, expect_ok=False)
A("scan", ("bluetooth", {"action": "scan"}), lambda w, r: has(r, "jbl"), (),
  "look for new bluetooth devices", kind="devices")
A("battery", ("bluetooth", {"action": "battery", "device": "controller"}), lambda w, r: has(r, "80"), (),
  "how much battery does my controller have", "is my gamepad nearly empty", kind="devices")

# ---- what to play
A("suggest", ("games_list", {"which": "suggest"}), lambda w, r: has(r, "stardew|cuphead|hades|gungeon|spire|baldur|witcher|deadlock"),
  (), "what should I play tonight", "suggest a game for me", kind="picker")
A("suggest_short", ("games_list", {"which": "suggest", "max_hours": 12}), lambda w, r: has(r, "cuphead"), (),
  "suggest a game I can finish in 12 hours", kind="picker")

# ---- performance overlay
A("overlay_on", ("display_tune", {"setting": "overlay", "value": "on"}), lambda w, r: (w.tune.get("overlay") or 0) >= 1, {"tune"},
  "show the performance overlay", kind="overlay", world=GS)
A("overlay_3", ("display_tune", {"setting": "overlay", "value": "3"}), lambda w, r: w.tune.get("overlay") == 3, {"tune"},
  "set the performance overlay to level 3", kind="overlay", world=GS)
A("overlay_off", ("display_tune", {"setting": "overlay", "value": "off"}), lambda w, r: w.tune.get("overlay") == 0, {"tune"},
  "turn the performance overlay off", "hide the fps counter", kind="overlay", world={**GS, "tune": {"overlay": 2}})
