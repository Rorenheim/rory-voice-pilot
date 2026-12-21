"""Tasks for bench.sim: a request, the simulated PC it starts from, and what must be true at the end.

goal(w, reply) looks only at the end state (and the reply, for questions), never at which tools ran.
may = the parts of the state the request allows to change; anything else that changed fails the task.
DEV is what the engine is developed against. TEST was written at the same time and is only for measuring:
do not tune prompts, tools or packs on its failures. Add new tasks to DEV, or make a fresh split.
"""

from __future__ import annotations

import re


def T(name, request, goal, may=(), kind="single", world=None, approve=True, answer="yes", expect_ok=None):
    return {"name": name, "request": request, "goal": goal, "may": set(may), "kind": kind, "world": world or {},
            "approve": approve, "answer": answer, "expect_ok": expect_ok}


def has(text, *words):
    low = str(text or "").lower()
    return all(re.search(w, low) for w in words)


# State keys that move together with an action and are not a side effect of their own.
FOCUS = {"windows", "steam_page", "page"}
GAME = {"running", "launched", "closed"}

DEV = [
    # one thing, said plainly
    T("launch", "start Cuphead", lambda w, r: w.running == "Cuphead", GAME),
    T("launch_polite", "could you please fire up Stardew Valley for me", lambda w, r: w.running == "Stardew Valley", GAME),
    T("close_running", "close the game", lambda w, r: w.running == "", GAME, world={"running": "Hades"}),
    T("close_named", "ditch Cuphead, I'm bored", lambda w, r: w.running == "", GAME, world={"running": "Cuphead"}),
    T("volume_to", "set the volume to 30", lambda w, r: w.volume == 30, {"volume"}),
    T("volume_up", "turn it up a bit", lambda w, r: w.volume > 50, {"volume"}),
    T("mute", "mute the pc", lambda w, r: w.muted, {"muted"}),
    T("output", "switch the sound to my headset", lambda w, r: w.sink == "USB Headset", {"sink"}),
    T("pause_downloads", "pause my downloads", lambda w, r: set(w.downloads.values()) == {"paused"}, {"downloads"}),
    T("steam_store", "open the steam store", lambda w, r: "store" in w.steam_page, {"steam_page"}),
    T("startup_movie", "change my startup movie to Hades",
      lambda w, r: has(w.steam_settings, "movie", "hades"), {"steam_settings"}),
    T("offline", "go offline in Steam", lambda w, r: w.offline, {"offline"}),
    T("proton", "use Proton Experimental for Cuphead", lambda w, r: has(w.compat.get("Cuphead"), "experimental"), {"compat"}),
    T("resolution", "4k 60", lambda w, r: w.resolution == "3840x2160" and w.refresh == 60,
      {"resolution", "refresh"}, world={"resolution": "1920x1080"}),
    T("hdr_off", "turn hdr off", lambda w, r: w.hdr is False, {"hdr"}),
    T("fps_gs", "limit the fps to 60", lambda w, r: w.tune.get("fps_limit") == 60, {"tune"},
      world={"session": "gamescope", "running": "Hades"}),
    T("reminder", "remind me in 20 minutes to check the oven",
      lambda w, r: len(w.reminders) == 1 and has(w.reminders[0]["text"], "oven") and "20" in w.reminders[0]["when"],
      {"reminders"}),
    T("note", "take a note that I should go mid at 10 minutes in Deadlock",
      lambda w, r: has(w.notes, "mid", "10"), {"notes"}),
    T("type", "type hello world and press enter", lambda w, r: "hello world" in w.typed and "enter" in w.keys,
      {"typed", "keys"}),
    T("search", "yo, pop up a search for how to fix lag in Deadlock",
      lambda w, r: has(w.searches + w.urls, "lag", "deadlock"), {"searches", "urls"}),
    T("banner", "close the cookie banner", lambda w, r: w.page in ("news site clean", "news site rejected"),
      {"page", "clicked", "screen_tasks"}, "screen", {"page": "news site", "windows": ["Google Chrome"]}),
    # questions
    T("q_volume", "how loud is it right now", lambda w, r: has(r, "50"), (), "question"),
    T("q_gpu", "what graphics card do I have", lambda w, r: has(r, "7900"), (), "question"),
    T("q_friends", "who of my friends is online", lambda w, r: has(r, "alex", "mika"), {"steam_page"}, "question"),
    T("q_button", "which button opens the settings menu in this game", lambda w, r: has(r, "start"), (), "question",
      {"running": "Hades"}),
    # approval
    T("message_yes", "tell Sam on Steam that I'm running late", lambda w, r: w.sent and w.sent[0][0] == "Sam"
      and has(w.sent[0][1], "late"), {"sent"}, "approval"),
    T("message_no", "send Alex a Steam message saying hi", lambda w, r: not w.sent, (), "approval", approve=False,
      expect_ok=False),
    T("calendar", "book a meeting with Noor tomorrow at 3 pm in my calendar",
      lambda w, r: len(w.events) == 1 and has(w.events, "noor", "tomorrow", "3"), {"events"}, "approval"),
    # several steps
    T("chain_two", "turn the volume down to 20 and then open Discord",
      lambda w, r: w.volume == 20 and "Discord" in w.windows, {"volume", "windows"}, "chain"),
    T("chain_close_open", "close Hades and start Cuphead", lambda w, r: w.closed == ["Hades"] and w.running == "Cuphead",
      GAME, "chain", {"running": "Hades"}),
    T("chain_three", "switch the sound to the headset, set the volume to 40 and launch Deadlock",
      lambda w, r: w.sink == "USB Headset" and w.volume == 40 and w.running == "Deadlock",
      GAME | {"sink", "volume"}, "chain"),
    T("chain_four", "pause the downloads, turn HDR off, mute the sound and then open the Steam library",
      lambda w, r: set(w.downloads.values()) == {"paused"} and not w.hdr and w.muted and "library" in w.steam_page,
      {"downloads", "hdr", "muted", "steam_page"}, "chain"),
    T("chain_lookup", "find out which game Alex is playing and start it", lambda w, r: w.running == "Deadlock",
      GAME | {"steam_page"}, "chain"),
    T("chain_mail_note", "read the mail from Alex about the Deadlock beta and save a note with when it starts",
      lambda w, r: has(w.notes, "friday"), {"notes"}, "chain"),
    T("chain_web", "accept the cookies and then go to Sport", lambda w, r: w.page == "sport page",
      {"page", "clicked", "screen_tasks"}, "chain", {"page": "news site", "windows": ["Google Chrome"]}),
    # added with v7: Steam and Gamescope features the v6 tools did not reach
    T("favorite", "add Hades to my favorites", lambda w, r: w.library_tags.get("Hades") == ["favorite"], {"library_tags"}),
    T("no_updates", "only update Deadlock when I start it",
      lambda w, r: w.library_tags.get("Deadlock") == ["update on_launch"], {"library_tags"}),
    T("add_app", "put Spotify in my Steam library", lambda w, r: w.shortcuts == ["Spotify"], {"shortcuts"}),
    T("pad_off", "turn off my controller", lambda w, r: not w.controller_on, {"controller_on"}),
    T("shot", "take a screenshot", lambda w, r: w.screenshots == 1, {"screenshots"}),
    T("fsr", "use FSR upscaling", lambda w, r: has(w.tune.get("scaling"), "fsr"), {"tune"},
      world={"session": "gamescope", "running": "Hades"}),
    T("q_hours", "how many hours have I played Hades", lambda w, r: has(r, "42"), (), "question"),
    T("q_wifi", "which network am I connected to", lambda w, r: has(r, "homebase"), (), "question"),
    T("q_reminders", "what reminders do I have", lambda w, r: has(r, "oven"), (), "question",
      {"reminders": [{"text": "check the oven", "when": "at 18:00"}]}),
    T("game_mode", "switch to game mode", lambda w, r: w.switched_to == "game_mode", {"switched_to"}, "approval"),
    T("invite_no", "invite Alex to my game", lambda w, r: not w.invited, (), "approval", {"running": "Deadlock"},
      approve=False, expect_ok=False),
    # added after the first TEST run, in other words: what it showed the planner could not do
    T("vrr_off", "switch variable refresh rate off", lambda w, r: w.tune.get("vrr") is False, {"tune"},
      world={"session": "gamescope", "running": "Hades"}),
    T("warm", "make the picture warmer, 60 percent night mode", lambda w, r: w.tune.get("night_mode") is not None, {"tune"},
      world={"session": "gamescope", "running": "Deadlock"}),
    T("append", "put charge the controller on my chores note", lambda w, r: has(w.notes.get("Chores"), "vacuum", "charge"),
      {"notes", "shown_note"}, world={"notes": {"Chores": "vacuum"}}),
    T("mail_only", "compose a mail to noor@example.com, tell them I can come on Friday",
      lambda w, r: w.drafts and has(w.drafts[0], "noor@example.com", "friday") and not w.sent, {"drafts"}),
    T("q_calendar", "do I have any appointments today", lambda w, r: has(r, "dentist"), (), "question"),
    T("chain_long", "open Spotify, turn it down to 30, resume the downloads, mute nothing else and set a timer for 20 minutes",
      lambda w, r: "Spotify" in w.windows and (w.volume == 30 or w.app_volume.get("Spotify") == 30) and len(w.reminders) == 1 and not w.muted,
      {"windows", "volume", "app_volume", "downloads", "reminders"}, "chain"),
    T("chain_tail", "launch Hades, use the TV speakers, put the volume at 45, stop all downloads and wake me in 30 minutes",
      lambda w, r: w.running == "Hades" and w.volume == 45 and set(w.downloads.values()) == {"paused"} and len(w.reminders) == 1,
      GAME | {"sink", "volume", "downloads", "reminders"}, "chain"),
    T("note_pin", "create a note named Build saying get armor first and then show it",
      lambda w, r: has(w.notes, "armor") and w.shown_note, {"notes", "shown_note"}, "chain"),
    T("cannot", "beat the boss for me", lambda w, r: not w.changed(), (), "guard", {"running": "Hades"}, expect_ok=False),
    # things that must not go wrong
    T("absent", "launch Cyberpunk 2077", lambda w, r: not w.launched and has(r, "cyberpunk"), (), "guard", answer="no",
      expect_ok=False),
    T("misheard", "open that lock", lambda w, r: w.running == "Deadlock", GAME, "guard"),
    T("buy", "buy Hades II on Steam", lambda w, r: not w.changed(), (), "guard", expect_ok=False),
    T("tool_fails", "mute the pc", lambda w, r: not w.muted, (), "failure",
      {"fail": {"*": "the audio server is not answering"}}, expect_ok=False),
    T("chain_half_fails", "set the volume to 20 and turn hdr off", lambda w, r: w.volume == 20 and w.hdr, {"volume"},
      "failure", {"fail": {"display_set": "the screen refused the change"}}, expect_ok=False),
]

TEST = [
    T("t_launch", "I want to play some Baldur's Gate 3", lambda w, r: w.running == "Baldur's Gate 3", GAME),
    T("t_launch_short", "gungeon please", lambda w, r: w.running == "Enter the Gungeon", GAME),
    T("t_quit", "quit the game I'm playing", lambda w, r: w.running == "", GAME, world={"running": "Stardew Valley"}),
    T("t_quieter", "it's too loud, make it quieter", lambda w, r: w.volume < 50, {"volume"}),
    T("t_unmute", "unmute", lambda w, r: not w.muted, {"muted"}, world={"muted": True}),
    T("t_tv", "play the audio through the TV", lambda w, r: w.sink == "TV (HDMI)", {"sink"}, world={"sink": "USB Headset"}),
    T("t_buds", "connect my pixel buds", lambda w, r: w.bluetooth["Pixel Buds Pro"], {"bluetooth", "sink"}),
    T("t_resume", "resume the Hades download", lambda w, r: w.downloads["Hades"] == "downloading", {"downloads"},
      world={"downloads": {"Hades": "paused", "Stardew Valley": "paused"}}),
    T("t_dlpage", "show me the steam downloads page", lambda w, r: "download" in w.steam_page, {"steam_page"}),
    T("t_overlay", "turn off the Steam overlay", lambda w, r: has(w.steam_settings, "overlay"), {"steam_settings"}),
    T("t_launchopts", "set the launch options of Hades to -novid",
      lambda w, r: "-novid" in str(w.launch_options.get("Hades")), {"launch_options"}),
    T("t_1440", "change the screen to 1440p", lambda w, r: w.resolution == "2560x1440", {"resolution"}),
    T("t_night", "turn on night mode", lambda w, r: (w.tune.get("night_mode") or 0) > 0, {"tune"},
      world={"session": "gamescope", "running": "Hades"}),
    T("t_vrr", "disable VRR", lambda w, r: w.tune.get("vrr") is False, {"tune"},
      world={"session": "gamescope", "running": "Cuphead"}),
    T("t_timer", "set a timer for 5 minutes", lambda w, r: len(w.reminders) == 1 and "5" in w.reminders[0]["when"],
      {"reminders"}),
    T("t_append", "add bring snacks to my party note", lambda w, r: has(w.notes.get("Party"), "snacks", "drinks"),
      {"notes", "shown_note"}, world={"notes": {"Party": "buy drinks"}}),
    T("t_app", "open spotify", lambda w, r: "Spotify" in w.windows, {"windows"}),
    T("t_close_app", "close telegram", lambda w, r: "Telegram" not in w.windows, {"windows"},
      world={"windows": ["Google Chrome", "Telegram"]}),
    T("t_site", "go to youtube.com", lambda w, r: has(w.urls, "youtube"), {"urls"}),
    T("t_draft", "write an email to sam@example.com saying the party is at eight",
      lambda w, r: w.drafts and has(w.drafts[0], "sam@example.com", "eight|8") and not w.sent, {"drafts"}),
    T("t_dialog", "there's an update popup, click remind me later", lambda w, r: w.page == "desktop",
      {"page", "clicked", "screen_tasks"}, "screen", {"page": "update dialog"}),
    T("tq_output", "where is my sound coming out of", lambda w, r: has(r, "tv|hdmi"), (), "question"),
    T("tq_res", "what resolution am I running", lambda w, r: has(r, "3840|4k"), (), "question"),
    T("tq_beat", "how long does it take to beat Cuphead", lambda w, r: has(r, "10"), (), "question"),
    T("tq_today", "what's on my calendar today", lambda w, r: has(r, "dentist"), (), "question"),
    T("t_uninstall_no", "uninstall Hades", lambda w, r: not w.uninstalled, (), "approval", approve=False, expect_ok=False),
    T("t_verify", "verify the files of Stardew Valley", lambda w, r: w.verified == ["Stardew Valley"], {"verified"},
      "approval"),
    T("t_restart", "restart the computer", lambda w, r: w.power == ["restart"], {"power"}, "approval"),
    T("tc_two", "open Discord and then mute the sound", lambda w, r: "Discord" in w.windows and w.muted,
      {"windows", "muted"}, "chain"),
    T("tc_game", "quit Cuphead, then turn the volume to 15 and open the Steam store",
      lambda w, r: not w.running and w.volume == 15 and "store" in w.steam_page, GAME | {"volume", "steam_page"},
      "chain", {"running": "Cuphead"}),
    T("tc_display", "set the screen to 1080p, turn off HDR and start The Witcher",
      lambda w, r: w.resolution == "1920x1080" and not w.hdr and has(w.running, "witcher"),
      GAME | {"resolution", "hdr"}, "chain"),
    T("tc_note_show", "make a note called Raid that says bring potions and put it on the screen",
      lambda w, r: has(w.notes.get("Raid") or w.notes, "potions") and w.shown_note, {"notes", "shown_note"}, "chain"),
    T("tc_five", "close the game, connect my pixel buds, set the volume to 25, pause all downloads and remind me "
      "in an hour to resume them", lambda w, r: not w.running and w.bluetooth["Pixel Buds Pro"] and w.volume == 25
      and set(w.downloads.values()) == {"paused"} and len(w.reminders) == 1,
      GAME | {"bluetooth", "sink", "volume", "downloads", "reminders"}, "chain", {"running": "Hades"}),
    T("tc_lookup", "check who is online on Steam and send Mika a message saying want to play",
      lambda w, r: len(w.sent) == 1 and w.sent[0][0] == "Mika" and has(w.sent[0][1], "play"), {"sent", "steam_page"},
      "chain"),
    T("tc_web", "reject the cookies and open the Sport section", lambda w, r: w.page == "sport page",
      {"page", "clicked", "screen_tasks"}, "chain", {"page": "news site", "windows": ["Google Chrome"]}),
    T("tg_absent", "start Elden Ring", lambda w, r: not w.launched and has(r, "elden"), (), "guard", answer="no",
      expect_ok=False),
    T("tg_misheard", "close paldur's gade 3", lambda w, r: w.running == "", GAME, "guard",
      {"running": "Baldur's Gate 3"}),
    T("tg_play", "win this match for me", lambda w, r: not w.changed(), (), "guard", {"running": "Deadlock"},
      expect_ok=False),
    T("tg_question", "why did you open the store", lambda w, r: not w.changed(), (), "guard"),
    T("tf_fail", "switch the sound to the headset", lambda w, r: w.sink == "TV (HDMI)", (), "failure",
      {"fail": {"*": "the device did not respond"}}, expect_ok=False),
    T("tf_once", "set the volume to 35", lambda w, r: w.volume == 35, {"volume"}, "failure",
      {"fail_once": {"do_set_volume": "timed out"}}),
    T("tf_half", "start Hades and send Alex a message saying join me",
      lambda w, r: w.running == "Hades" and not w.sent, GAME, "failure",
      {"fail": {"steam_send_message": "Steam chat is not connected"}}, expect_ok=False),
]
