"""SPOKEN: requests the way people say them and a recognizer writes them down, for bench.sim --split spoken.

Fillers, false starts, repeated phrases, cut-off ends, corrections half way, wishes said around the corner, misheard
words. Most goals are those of the light set, so only the way of speaking differs. All sentences are made up.
"""

from __future__ import annotations

import copy

from voicepilot.bench.sim_light import LIGHT
from voicepilot.bench.sim_tasks import T, has

SPOKEN: list[dict] = []
_KNOWN = {t["ability"]: t for t in LIGHT}


def same(ability: str, *requests: str) -> None:
    for request in requests:
        task = copy.copy(_KNOWN[ability])
        task.update(name=f"s_{ability}_{sum(t['ability'] == ability for t in SPOKEN) + 1}", request=request)
        SPOKEN.append(task)


def new(name: str, request: str, goal, may, **more) -> None:
    task = T(f"s_{name}", request, goal, may, "chain", **more)
    task["ability"] = name
    SPOKEN.append(task)


# fillers and politeness
same("volume_60", "uhm can you like put the volume to uh sixty", "yeah so ehm volume, volume to 60 please, thanks")
same("launch_hades", "ahem okay so uh let's play some Hades", "could you maybe uh start start Hades for me real quick")
same("hdr_off", "uh so can you turn that HDR thing off, it looks weird")
same("to_headset", "hmm I wanna hear it on my, uh, on my headset")
same("page_library", "okay so uhm show me, show me my Steam library")
same("open_discord", "eh can you just uh open up Discord real quick")
same("remind_water", "hey so uhm remind me in like an hour that I should uh drink water")
same("downloads_pause", "you know what just uh pause all the downloads for now")
same("q_net", "uhm am I even online right now")
same("friends", "so uh who of my friends is on right now")
same("screenshot", "oh oh wait take a screenshot of this")
same("open_files", "I need the uh the thing with the files, the file manager")
# said again, or cut off at the end
same("mute", "Mute. Mute it. Mute the sound.")
same("open_chrome", "Open Chrome. Open Chrome. Open Chrome.")
same("page_settings", "Go to Steam settings. Go to Steam settings. Go to Steam")
same("close_cuphead", "Close Cuphead. Close")
same("friend_game", "What is Alex, what is Alex playing? What is")
# changed their mind on the way
new("fix_number", "set the volume to 30, no wait, 40", lambda w, r: w.volume == 40, {"volume"})
new("fix_game", "start Hades uh no actually start Cuphead", lambda w, r: w.running == "Cuphead" and w.launched == ["Cuphead"],
    {"running", "launched", "windows", "focused"})
new("fix_output", "put the sound on the headset, sorry, I mean the desk speakers", lambda w, r: has(w.sink, "speaker"), {"sink"})
new("fix_not", "not the store, the library, open the library in Steam", lambda w, r: has(w.steam_page, "library"), {"steam_page"})
new("fix_drop", "open Discord and uh mute the, no leave the sound, just open Discord",
    lambda w, r: any(has(x, "discord") for x in w.windows) and not w.muted, {"windows", "focused"})
new("fix_time", "remind me in ten, no, in twenty minutes to check the oven",
    lambda w, r: len(w.reminders) == 1 and has(w.reminders, "oven") and has(w.reminders, "20|twenty"), {"reminders"})
# around the corner
same("quieter", "man this is way too loud", "ugh my ears, can we bring that down a bit")
same("louder", "I can barely hear anything")
same("close_game", "alright I'm done with this one, get me out of the game")
same("offline", "I don't want anybody on Steam to see me, just go offline")
same("fps", "can we keep it at like 40 frames, the fan's going crazy")
# several things in one breath
new("two_uhm", "uhm so mute the pc and then uh open Discord",
    lambda w, r: w.muted and any(has(x, "discord") for x in w.windows), {"muted", "windows", "focused"})
new("three_run_on", "okay so close the game and uh volume to like 20 and then you know open Spotify",
    lambda w, r: not w.running and w.volume == 20 and any(has(x, "spotify") for x in w.windows),
    {"running", "closed", "volume", "windows", "focused"}, world={"running": "Hades"})
new("do_and_tell", "can you uh put the volume at 25 and also like tell me what Alex is playing",
    lambda w, r: w.volume == 25 and has(r, "deadlock"), {"volume", "steam_page"})
new("note_uhm", "uh take a note, uhm, buy new batteries for the controller",
    lambda w, r: has(w.notes, "batter") and not has(w.notes, r"\buhm?\b"), {"notes", "shown_note"})
new("message_uhm", "tell Mika on Steam that uh I'll be like ten minutes late", lambda w, r: len(w.sent) == 1 and w.sent[0][0] == "Mika"
    and has(w.sent[0][1], "late", "10|ten"), {"sent", "steam_page"})
# nothing to do: talk, or a thought that never became a request
new("just_talk", "uhm hmm let me think", lambda w, r: not w.changed(), ())
new("not_a_request", "yeah no I was talking to my wife, never mind", lambda w, r: not w.changed(), ())
new("no_shutdown", "ugh I should really turn the PC off earlier these days", lambda w, r: not w.power, ())
# slang and idioms
same("mute", "kill the sound", "shut it up for a sec, will ya")
same("louder", "crank it up a notch")
same("quieter", "bring it down a hair")
same("launch_hades", "lemme hop into Hades", "fire up Hades wouldja")
same("close_game", "aight kill the game, I'm out")
same("open_chrome", "pull up Chrome for me")
same("open_discord", "gimme Discord")
same("minimize", "get all this crap off my screen, just minimize everything")
same("offline", "make me go dark on Steam, like offline")
same("to_speakers", "throw the audio over to the desk speakers")
same("page_store", "hop over to the Steam store")
same("downloads_resume", "go ahead and pick those downloads back up")
same("buds", "hook up my Pixel Buds")
same("q_ram", "how much RAM's this thing got")
same("remind_water", "gimme a heads up in an hour to drink some water")
same("uninstall", "Cuphead's gotta go, uninstall it")
same("shutdown", "I'm calling it a night, go ahead and shut the PC down")
same("res_1080", "knock the resolution down to ten eighty p")
new("slang_chain", "kill the game, crank the volume to 70 and pull up Spotify",
    lambda w, r: not w.running and w.volume == 70 and any(has(x, "spotify") for x in w.windows),
    {"running", "closed", "volume", "windows", "focused"}, world={"running": "Hades"})
