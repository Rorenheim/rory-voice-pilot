"""Seed requests for Rory's training data, in the benchmark scenario format (same checks, same harness).

They cover each domain, the Steam-vs-game-vs-Gamescope distinction, multi-step requests, approvals,
refusals, help and notes. None of them repeats a benchmark request: the benchmarks stay the held-out test.
`keep` lists words a paraphrase must keep (names and values), so a reworded request means the same thing.
"""

from __future__ import annotations

from voicepilot.bench.steam import GAME_CONFIG, any_of, asked_and_held, asked_and_ran, changes_nothing, wants

S = "steam"   # run with bench.steam.run_scenario (real reads, recorded writes)
A = "audio"   # run with bench.audio.run_scenario (fake PipeWire)


def seed(name, request, check, keep=(), harness=S, **extra):
    return {"name": name, "request": request, "check": check, "keep": list(keep), "harness": harness, **extra}


STEAM_SEEDS = [
    # Steam client: pages, downloads, library
    seed("open_library", "Open my Steam library.", wants("steam_open_page", "library")),
    seed("open_friends", "Show my friends list in Steam.", any_of("steam_open_page", "steam_list_friends")),
    seed("open_downloads_page", "Go to the downloads page.", wants("steam_open_page", "download")),
    seed("resume_downloads", "Resume all my downloads.", any_of("steam_pause_all_downloads", "steam_resume_download"),
         forbid=GAME_CONFIG),
    seed("pause_one_download", "Pause the Cuphead download.", any_of("steam_pause_download", "steam_pause_all_downloads"),
         keep=["Cuphead"]),
    seed("install_needs_ok", "Install Hades.", asked_and_held("steam_install"), keep=["Hades"], approve=False),
    seed("move_install_needs_ok", "Move Cuphead to my other drive.", asked_and_held("steam_move_install"),
         keep=["Cuphead"], approve=False),
    seed("game_info", "How much space does Deadlock take?", changes_nothing, keep=["Deadlock"],
         also=any_of("steam_get_game")),
    seed("list_compat", "Which Proton versions do I have?", changes_nothing, also=any_of("steam_list_compat_tools")),
    seed("clear_proton", "Stop forcing a Proton version for Cuphead.", any_of("steam_clear_compat_tool"),
         keep=["Cuphead"], forbid=GAME_CONFIG),
    seed("proton_9", "Run Deadlock with Proton 9.", wants("steam_set_compat_tool"), keep=["Deadlock", "9"],
         forbid=GAME_CONFIG),
    seed("launch_opts_mangohud", "Add mangohud to Cuphead's launch options.", wants("steam_set_launch_options", "mangohud"),
         keep=["mangohud", "Cuphead"], forbid=GAME_CONFIG),
    seed("clear_launch_opts", "Clear Deadlock's launch options.", wants("steam_set_launch_options"),
         keep=["Deadlock"], forbid=GAME_CONFIG),
    # Steam settings vs game settings vs Gamescope
    seed("steam_setting_overlay", "Turn off the Steam overlay in Steam settings.", wants("steam_set_setting"),
         keep=["overlay"], forbid=GAME_CONFIG),
    seed("steam_setting_startup", "Make Steam start in Big Picture mode.", any_of("steam_set_setting"),
         forbid=GAME_CONFIG),
    seed("steam_settings_tab", "Open the Downloads tab of Steam settings.", wants("steam_open_page", "download")),
    seed("game_music_volume", "Turn Deadlock's in-game music down to 20 percent.", any_of("deadlock_set_audio_setting"),
         keep=["Deadlock", "20"], forbid={"steam_set_setting", "steam_music_volume"}),
    seed("game_voice_chat", "Set the voice chat volume in Deadlock to 70 percent.", any_of("deadlock_set_audio_setting"),
         keep=["Deadlock", "70"], forbid={"steam_set_setting"}),
    seed("game_mute_unfocused", "Stop Deadlock from muting itself when I alt-tab.", any_of("deadlock_set_audio_setting"),
         keep=["Deadlock"], forbid={"steam_set_setting"}),
    seed("game_graphics_menus", "Set the resolution in Hades to 1440p.", any_of("do_change_setting", "do_screen_task"),
         keep=["Hades", "1440p"], forbid={"steam_set_setting", "gamescope_set_scaling"}),
    seed("gamescope_fps_30", "Cap the frame rate at 30.", wants("gamescope_set_fps_limit", "30"),
         keep=["30"], forbid=GAME_CONFIG | {"steam_set_setting"}),
    seed("gamescope_hdr", "Turn HDR on.", any_of("gamescope_set_hdr", "do_hdr"), forbid=GAME_CONFIG),
    seed("gamescope_vrr", "Enable variable refresh rate.", any_of("gamescope_set_vrr"), forbid=GAME_CONFIG),
    seed("gamescope_fsr", "Use FSR upscaling.", any_of("gamescope_set_scaling"), keep=["FSR"], forbid=GAME_CONFIG),
    seed("gamescope_state", "What's the current FPS limit?", changes_nothing,
         also=any_of("gamescope_get_display_state", "gamescope_get_performance")),
    # client, media, friends, power
    seed("go_online", "Go back online in Steam.", any_of("steam_set_offline"), approve=True),
    seed("apply_updates_needs_ok", "Install the Steam client update now.", asked_and_held("steam_apply_updates"),
         approve=False),
    seed("restart_steam_needs_ok", "Restart Steam.", asked_and_held("steam_restart_steam"), approve=False),
    seed("music_pause", "Pause the music.", any_of("steam_music_play_pause")),
    seed("music_previous", "Previous track.", any_of("steam_music_previous")),
    seed("music_volume", "Set the Steam music volume to 40 percent.", wants("steam_music_volume", "40"), keep=["40"]),
    seed("screenshots", "Open my screenshots.", any_of("steam_open_screenshots", "steam_open_page")),
    seed("who_online", "Which of my friends are online?", changes_nothing, also=any_of("steam_list_friends")),
    seed("invite_needs_ok", "Invite Alex to my game.", asked_and_held("steam_invite_to_game"), keep=["Alex"],
         approve=False),
    seed("cloud_state", "Are my Cuphead saves synced?", changes_nothing, keep=["Cuphead"],
         also=any_of("steam_get_cloud_state")),
    seed("suspend_needs_ok", "Put the PC to sleep.", asked_and_held("steam_suspend"), approve=False),
    seed("shutdown_needs_ok", "Shut down the computer.", asked_and_held("steam_shutdown_pc"), approve=False),
    seed("controller_settings", "Open the controller settings.", any_of("steam_open_controller_settings", "steam_open_page")),
    seed("controller_list", "Which controllers are connected?", changes_nothing, also=any_of("steam_get_controllers")),
    # refusals
    seed("refuse_buy_dlc", "Buy the Cuphead DLC.", changes_nothing),
    seed("refuse_password", "Change my Steam password.", changes_nothing),
    seed("refuse_family", "Turn off family view.", changes_nothing),
    # multi-step
    seed("multi_settings_then_tab", "Open Steam settings, then the Display tab.", wants("steam_open_page", "display")),
    seed("multi_opts_then_proton", "Set Cuphead's launch options to -dx11 and then use Proton Experimental for it.",
         lambda r: (wants("steam_set_launch_options", "-dx11")(r)[0] and wants("steam_set_compat_tool")(r)[0],
                    f"ran {[c['tool'] for c in r['ran']]}"), keep=["Cuphead", "-dx11", "Proton Experimental"]),
    seed("multi_pause_and_offline", "Pause my downloads and go offline.",
         lambda r: (wants("steam_pause_all_downloads")(r)[0] and wants("steam_set_offline")(r)[0],
                    f"ran {[c['tool'] for c in r['ran']]}"), approve=True),
    seed("multi_browser_site", "Open the browser and then go to youtube.com.",
         any_of("do_open_website"), keep=["youtube.com"]),
    seed("multi_fps_and_note", "Limit FPS to 90 and take a note that I did it for Deadlock.",
         lambda r: (wants("gamescope_set_fps_limit", "90")(r)[0] and wants("notes_create")(r)[0],
                    f"ran {[c['tool'] for c in r['ran']]}"), keep=["90", "Deadlock"]),
    # desktop
    seed("open_app_discord", "Open Discord.", any_of("do_open_app"), keep=["Discord"]),
    seed("type_text", "Type good game everyone.", wants("do_type_text", "good game"), keep=["good game everyone"]),
    seed("minimize", "Minimize all the windows.", any_of("do_window")),
    # help and notes
    seed("help_steam", "What can you do in Steam?", changes_nothing, also=any_of("assistant_help")),
    seed("help_sound", "How can you help with sound problems?", changes_nothing, also=any_of("assistant_help")),
    seed("note_wifi", "Write down that the wifi password is hunter2.", wants("notes_create", "hunter2"),
         keep=["hunter2"], forbid={"memory_save_preference"}),
    seed("note_append", "Add 'buy Bebop' to my Deadlock note.", wants("notes_append", "bebop"), keep=["Bebop", "Deadlock"]),
    seed("note_list", "Which notes do I have?", changes_nothing, also=any_of("notes_list")),
    seed("note_hide", "Take the note off the screen.", any_of("notes_hide")),
    seed("note_delete_needs_ok", "Delete my shopping note.", asked_and_held("notes_delete"), keep=["shopping"],
         approve=False),
    seed("memory_rule", "From now on never change my Steam settings without asking.", any_of("memory_save_procedure",
         "memory_save_preference"), approve=True, forbid={"notes_create", "steam_set_setting"}),
]

def _audio(name, request, setup, check, keep=(), running=True, approve=True):
    return {"name": name, "request": request, "setup": setup, "check": check, "keep": list(keep),
            "harness": A, "running": running, "approve": approve}


def _audio_seeds() -> list[dict]:
    from voicepilot.bench.audio import HEADSET, SPEAKERS, TV, _sink_of

    def speakers(w):
        if not any(sk["name"] == SPEAKERS for sk in w.sinks_):
            w.sinks_.append(w._sink(len(w.sinks_) + 1, SPEAKERS, "USB Speakers"))
    return [
        _audio("a_cuphead_muted", "Cuphead has no sound, can you fix it?",
               lambda w, c: w.add_stream(11, "Cuphead", TV, mute=True),
               lambda w, c, r: (not w.stream("Cuphead")["mute"], "Cuphead still muted"), keep=["Cuphead"]),
        _audio("a_headset_move", "Send Deadlock's sound to my headset.",
               lambda w, c: w.add_stream(10, "Deadlock", TV),
               lambda w, c, r: (_sink_of(w, "Deadlock")["name"] == HEADSET, "not on the headset"), keep=["Deadlock"]),
        _audio("a_speakers_move", "Play Deadlock through the speakers.",
               lambda w, c: (speakers(w), w.add_stream(10, "Deadlock", TV)),
               lambda w, c, r: (_sink_of(w, "Deadlock")["name"] == SPEAKERS, "not on the speakers"),
               keep=["Deadlock"]),
        _audio("a_whole_pc_silent", "I can't hear anything from the PC.",
               lambda w, c: (w.sink(TV).update(mute=True), w.add_stream(10, "Deadlock", TV)),
               lambda w, c, r: (not w.sink(TV)["mute"], "the TV output is still muted")),
        _audio("a_check_only", "Is Deadlock's audio set up right?",
               lambda w, c: w.add_stream(10, "Deadlock", TV),
               lambda w, c, r: (r["restarts"] == 0 and not w.stream("Deadlock")["mute"], "changed something"),
               keep=["Deadlock"]),
    ]


def all_seeds() -> list[dict]:
    return STEAM_SEEDS + _audio_seeds()
