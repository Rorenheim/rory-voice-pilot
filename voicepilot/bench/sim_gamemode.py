"""GAMEMODE: spoken requests on the TV, in Game Mode, scored by where Steam ends up and what is set.

Steam is the crawled page tree of bench/sim_steam.py. Every settings tab, every submenu and every Gamescope feature has
tasks here (docs/game-mode-coverage.md, checked by tests/test_coverage.py). One in four is held out ("held"): those are
only measured. Never tune prompts, tools or weights on them.

direct = Steam or Gamescope has a tool for it, so clicking around on the screen is counted against it.
"""

from __future__ import annotations

import re

PAGES = {"steam_page", "library", "side_menu", "steam_menu", "windows", "screen_tasks", "game_section", "screenshots", "friend_open"}
ANY = object()
GAMEMODE: list[dict] = []


def _filled(pattern: str) -> str:
    """"{H}:{M}" with the time of now, or of a minute ago."""
    from datetime import datetime, timedelta

    if type(pattern) is str:
        return pattern
    out = []
    for t in (datetime.now(), datetime.now() - timedelta(minutes=1)):
        text = str(pattern)
        for k, v in {"H": t.strftime("%H"), "M": t.strftime("%M"), "h": str(int(t.strftime("%I"))), "A": t.strftime("%A"), "d": str(t.day)}.items():
            text = text.replace("{" + k + "}", v)
        out.append(text)
    return "|".join(out)


def _goal(at, values, tune, attrs, says, menu, check):
    def goal(w, reply):
        if at is not None and not any(w.at(p) for p in ((at,) if isinstance(at, str) else at)):
            return False
        if menu is not None and w.side_menu.lower() != menu.lower():
            return False
        changed = {k: v for k, v in w.values.items() if v != w.values_before.get(k)}
        if values is not None and not (values(w) if callable(values) else changed == values):
            return False
        if values is None and changed:
            return False
        tuned = {k: v for k, v in w.tune.items() if v != w.tune_before.get(k) and (v or w.tune_before.get(k))}
        if tune is not ANY and tuned != {k: v for k, v in (tune or {}).items() if v or w.tune_before.get(k)}:
            return False
        if any(getattr(w, k) != v for k, v in (attrs or {}).items()):
            return False
        if any(not re.search(_filled(p), reply or "", re.I) for p in ((says,) if isinstance(says, str) else says or ())):
            return False
        return check is None or bool(check(w))
    return goal


def G(name, request, kind, *, at=None, values=None, tune=None, attrs=None, says=None, menu=None, check=None, may=(),
      direct=True, ok=None, approve=True, answer="yes", covers=(), **world):
    changes = set(PAGES) | set(may) | set(attrs or {})
    changes |= {"values"} if values is not None else set()
    changes |= {"tune"} if tune is not None else set()
    GAMEMODE.append({"name": name, "request": request, "kind": kind, "tv": True, "direct": direct, "world": world,
                     "goal": _goal(at, values, tune, attrs, says, menu, check), "may": changes, "approve": approve,
                     "answer": answer, "expect_ok": ok, "covers": set([covers] if isinstance(covers, str) else covers),
                     "sets": dict(values) if isinstance(values, dict) else {}, "held": len(GAMEMODE) % 4 == 3})


# ---- every settings tab, asked for the way people do
for _tab, _said in {
    "System": "open the system settings", "Internet": "uhm take me to the internet settings",
    "Storage": "show me the storage settings please", "Bluetooth": "go to bluetooth in the settings",
    "Display": "can you open my display settings", "Power": "I wanna see the power settings",
    "Audio": "open up audio settings", "Controller": "where are the controller settings, open them",
    "Keyboard": "keyboard settings please", "Customization": "let's go to customization",
    "Accessibility": "open accessibility settings real quick", "Notifications": "take me to the notification settings",
    "Friends & Chat": "open the friends and chat settings", "Downloads": "open the download settings",
    "Cloud": "go to the cloud settings", "In Game": "open the in game settings of Steam",
    "Compatibility": "uh compatibility settings, where's that, open it", "Remote Play": "show remote play settings",
    "Game Recording": "open settings for game recording", "Home": "open the home settings",
    "Library": "I need the library settings, not the library", "Store": "open the store settings page in settings",
}.items():
    G("tab_" + re.sub(r"\W+", "_", _tab.lower()), _said, "tab", at=f"settings/{_tab}", covers=f"tab:{_tab}")

# ---- every submenu
for _name, _page, _said in (
    ("sub_colors", "Display/Adjust Display Colors", "open the display color adjustments"),
    ("sub_pad", "Controller/Steam Controller", "open the settings of my Steam Controller"),
    ("sub_pad_advanced", "Controller/Show Advanced Settings", "show the advanced controller settings"),
    ("sub_proxy", "Internet/HTTP Proxy", "open the HTTP proxy settings"),
    ("sub_other_net", "Internet/Other network...", "go to internet and open other network"),
    ("sub_chat_filter", "Friends & Chat/Chat Filtering", "take me to the chat filtering options"),
    ("sub_keyboards", "Keyboard/Select Available Keyboards", "I want to select the available keyboards, open that"),
    ("sub_mature", "Store/Mature Content", "open the mature content settings for the store"),
    ("sub_exclude", "Store/Exclude from My Store", "open what's excluded from my store"),
    ("sub_queue", "Store/Discovery Queue Content", "show me the discovery queue content settings"),
    ("sub_new_queue", "Store/New On Steam Queue Content", "open the new on steam queue settings"),
    ("sub_platform", "Store/Platform Preference", "open platform preference in the store settings"),
    ("sub_deck", "Store/Steam Deck Feedback", "open the Steam Deck feedback setting"),
    ("sub_live", "Store/Live Broadcasts", "go to the live broadcasts settings of the store"),
):
    G(_name, _said, "submenu", at=f"settings/{_page}", covers=f"submenu:{_page}")

# ---- reading a setting: the answer, and nothing changes
for _name, _said, _key, _value, _says in (
    ("read_motion", "is reduce motion on", "Accessibility/Reduce Motion", True, r"\bon\b|enabled|yes"),
    ("read_clock", "is the clock set to 24 hours", "System/24-hour clock", False, r"\boff\b|not|\bno\b|disabled|isn't"),
    ("read_region", "what's my download region", "Downloads/Download region", "Austria", "austria"),
    ("read_limit", "do I have a download speed limit on in Steam", "Downloads/Limit download speed", True, r"\bon\b|yes|enabled|do have"),
    ("read_sleep", "after how long does this thing go to sleep, the steam setting I mean", "Power/Sleep after", "2 hours", r"2 hours|two hours"),
    ("read_movie", "which startup movie do I have", "Customization/Startup Movie", "Frog Deck", "frog deck"),
    ("read_recording", "is game recording on", "Game Recording/Game Recording", "Record in Background", r"background|\bon\b|yes"),
    ("read_filter", "what colour filter is set in accessibility", "Accessibility/Color Filter", "Deuteranopia", "deuteranopia"),
    ("read_mono", "uh is mono audio turned on", "Accessibility/Mono Audio", False, r"\boff\b|not|\bno\b|disabled|isn't"),
    ("read_rumble", "is the rumble on for my steam controller", "Controller/Steam Controller/Game rumble", True, r"\bon\b|yes|enabled"),
    ("read_compat", "what's the default compatibility tool", "Compatibility/Default Compatibility Tool", "GE-Proton10-25", "ge-?proton"),
    ("read_remote", "is remote play enabled", "Remote Play/Enable Remote Play", True, r"\bon\b|yes|enabled"),
    ("read_bigart", "do I have big art mode on", "Home/Big Art Mode", False, r"\boff\b|not|\bno\b|disabled|don't"),
    ("read_saver", "when does the screensaver start", "Power/Start screensaver after", "10 minutes", r"10 minutes|ten minutes"),
):
    G(_name, _said, "read", says=_says, settings={_key: _value}, covers=f"setting:{_key}")

# ---- changing settings, on tabs and in submenus
for _name, _said, _change, _before in (
    ("set_motion", "turn on reduce motion", {"Accessibility/Reduce Motion": True}, {}),
    ("set_contrast", "I can't read this, switch on high contrast mode", {"Accessibility/High Contrast Mode": True}, {}),
    ("set_mono", "mono audio off please", {"Accessibility/Mono Audio": False}, {"Accessibility/Mono Audio": True}),
    ("set_filter", "set the color filter to protanopia", {"Accessibility/Color Filter": "Protanopia"}, {}),
    ("set_text", "make the text size 70 in accessibility", {"Accessibility/Text Size": 70}, {}),
    ("set_clock", "I want a 24 hour clock", {"System/24-hour clock": True}, {}),
    ("set_devmode", "enable developer mode in Steam", {"System/Enable Developer Mode": True}, {}),
    ("set_beta", "put the steam client on the beta channel", {"System/Steam Client Update Channel": "Beta"}, {}),
    ("set_uiscale", "set the user interface scale to 80", {"Display/User Interface Scale": 80}, {}),
    ("set_autoscale", "turn off automatically scale image", {"Display/Automatically Scale Image": False}, {"Display/Automatically Scale Image": True}),
    ("set_maxres", "the maximum game resolution should be 1440p", {"Display/Maximum Game Resolution": "2560x1440"}, {}),
    ("set_nightsched", "schedule night mode", {"Display/Schedule Night Mode": True}, {}),
    ("set_safe", "turn on external display safe mode", {"Display/External display safe mode": True}, {}),
    ("set_vibrance_menu", "in adjust display colors set the color temperature to 30", {"Display/Adjust Display Colors/Color Temperature": 30}, {}),
    ("set_sleep", "Steam should go to sleep after 1 hour", {"Power/Sleep after": "1 hour"}, {}),
    ("set_dim", "never dim the display", {"Power/Dim display after": "Never"}, {}),
    ("set_saver", "start the screensaver after 30 minutes", {"Power/Start screensaver after": "30 minutes"}, {}),
    ("set_uisounds", "those clicking sounds in the menus are annoying, turn off the UI sounds", {"Audio/Enable UI sounds": False}, {"Audio/Enable UI sounds": True}),
    ("set_mic", "set the microphone volume in Steam to 80", {"Audio/Microphone Volume": 80}, {}),
    ("set_movie", "change my startup movie to Special Delivery", {"Customization/Startup Movie": "Special Delivery"}, {}),
    ("set_movie2", "I want the frog deck boot screen", {"Customization/Startup Movie": "Frog Deck"}, {}),
    ("set_shuffle", "shuffle the startup movies", {"Customization/Shuffle Startup Movie": True}, {}),
    ("set_wake", "use the startup movie as the wake movie too", {"Customization/Use as Wake Movie": True}, {}),
    ("set_region", "switch the download region to Austria", {"Downloads/Download region": "Austria"}, {}),
    ("set_dlgame", "allow downloads while I'm playing", {"Downloads/Allow downloads during gameplay": True}, {}),
    ("set_bits", "show download rates in bits per second", {"Downloads/Display download rates in bits per second": True}, {}),
    ("set_unlimited", "stop limiting my download speed", {"Downloads/Limit download speed": False}, {"Downloads/Limit download speed": True}),
    ("set_cloud", "turn off steam cloud", {"Cloud/Enable Steam Cloud": False}, {"Cloud/Enable Steam Cloud": True}),
    ("set_shot_ui", "don't include the Steam UI in screenshots", {"In Game/Include Steam UI elements in screenshots": False}, {"In Game/Include Steam UI elements in screenshots": True}),
    ("set_proton", "use GE Proton as the default compatibility tool", {"Compatibility/Default Compatibility Tool": "GE-Proton10-25"}, {}),
    ("set_remote", "switch remote play off", {"Remote Play/Enable Remote Play": False}, {"Remote Play/Enable Remote Play": True}),
    ("set_record", "record my games in the background", {"Game Recording/Game Recording": "Record in Background"}, {}),
    ("set_record_off", "turn the game recording off", {"Game Recording/Game Recording": "Recording Off"}, {"Game Recording/Game Recording": "Record in Background"}),
    ("set_bigart", "turn on big art mode", {"Home/Big Art Mode": True}, {}),
    ("set_deckinfo", "show the steam deck compatibility info in my library", {"Library/Show Steam Deck compatibility information in library": True}, {}),
    ("set_rumble", "turn off the game rumble on the steam controller", {"Controller/Steam Controller/Game rumble": False}, {"Controller/Steam Controller/Game rumble": True}),
    ("set_nintendo", "use the nintendo button layout", {"Controller/Steam Controller/Use Nintendo Button Layout": True}, {}),
    ("set_idle", "controllers should turn off after 15 minutes of doing nothing", {"Controller/Show Advanced Settings/Idle Gamepad Shutdown Timeout": "15 minutes"}, {}),
    ("set_kbtheme", "change the keyboard theme to digital", {"Keyboard/Current Keyboard Theme": "Digital"}, {}),
    ("set_kbhaptics", "keyboard haptics to low", {"Keyboard/Haptics": "Low"}, {}),
    ("set_nicknames", "append nicknames to my friends names", {"Friends & Chat/Append nicknames to friends' names": True}, {}),
    ("set_fontsize", "make the chat font large", {"Friends & Chat/Chat Font Size": "Large"}, {}),
    ("set_toastsound", "play a sound when a notification pops up", {"Notifications/Play a sound when a notification toast is displayed": True}, {}),
    ("set_battery_toast", "don't show me notification toasts at all", {"Notifications/Show Notification Toasts...": "Never"}, {}),
    ("set_bt", "turn on show all devices in the bluetooth settings", {"Bluetooth/Show all devices": True}, {}),
    ("set_proxy", "enable the HTTP proxy", {"Internet/HTTP Proxy/Enable HTTP Proxy": True}, {}),
):
    G(_name, _said, "change", values=_change, settings=_before, covers=[f"setting:{k}" for k in _change])

# ---- Gamescope: set, turn off, read
for _name, _said, _tune, _before in (
    ("gs_fps", "limit the fps to 60", {"fps_limit": 60}, {}),
    ("gs_fps2", "cap it at like 90 frames", {"fps_limit": 90}, {}),
    ("gs_fps_off", "take the frame limit off again", {"fps_limit": 0}, {"fps_limit": 60}),
    ("gs_vrr", "turn on VRR", {"vrr": True}, {}),
    ("gs_vrr_off", "variable refresh rate off", {"vrr": False}, {"vrr": True}),
    ("gs_tearing", "allow tearing", {"tearing": True}, {}),
    ("gs_tearing_off", "no more tearing please, disable it", {"tearing": False}, {"tearing": True}),
    ("gs_latency", "turn on low latency mode", {"low_latency": True}, {}),
    ("gs_latency_off", "low latency off", {"low_latency": False}, {"low_latency": True}),
    ("gs_fsr", "use FSR for scaling", {"scaling": "fsr"}, {}),
    ("gs_nis", "switch the scaling filter to NIS", {"scaling": "nis"}, {}),
    ("gs_pixel", "pixel scaling please", {"scaling": "pixel"}, {}),
    ("gs_sharp", "set the sharpness to 5", {"sharpness": 5}, {}),
    ("gs_vibrance", "set color vibrance to 70", {"vibrance": 70}, {}),
    ("gs_vibrance_off", "vibrance back to zero", {"vibrance": 0}, {"vibrance": 60}),
    ("gs_underscan", "the edges of the picture are cut off on my TV, set underscan to 10", {"underscan": 10}, {}),
    ("gs_underscan_off", "underscan off", {"underscan": 0}, {"underscan": 10}),
    ("gs_brightness", "brightness to 60 percent", {"brightness": 60}, {}),
    ("gs_night", "night mode at 40", {"night_mode": 40}, {}),
    ("gs_night_off", "turn night mode off", {"night_mode": 0}, {"night_mode": 50}),
    ("gs_fakehdr", "turn on fake HDR for this game", {"fake_hdr": True}, {}),
    ("gs_fakehdr_off", "fake HDR off", {"fake_hdr": False}, {"fake_hdr": True}),
    ("gs_overlay", "show the performance overlay on level 2", {"overlay": 2}, {}),
    ("gs_overlay_off", "hide the performance overlay", {"overlay": 0}, {"overlay": 3}),
    ("gs_sdr", "set the SDR brightness in HDR to 300 nits", {"sdr_brightness": 300}, {}),
    ("gs_blur", "turn on the background blur", {"blur": "always"}, {}),
    ("gs_blur_off", "background blur off", {"blur": "off"}, {"blur": "always"}),
    ("gs_reshade", "use the CRT reshade effect", {"reshade": "CRT"}, {}),
    ("gs_reshade_off", "remove the reshade effect", {"reshade": ""}, {"reshade": "CRT"}),
    ("gs_composite", "force compositing on", {"composite": True}, {}),
    ("gs_composite_off", "stop forcing composition", {"composite": False}, {"composite": True}),
    ("gs_res", "run the game in 1440p", {"resolution": "2560x1440"}, {}),
):
    G(_name, _said, "gamescope", tune=_tune, running="Cuphead", covers=f"gamescope:{next(iter(_tune))}",
      before_tune=_before)
G("gs_hz", "set the refresh rate to 60 hertz", "gamescope", attrs={"refresh": 60}, covers="gamescope:refresh")
G("gs_hdr_off", "turn HDR off", "gamescope", attrs={"hdr": False}, covers="gamescope:hdr")
G("gs_hdr_on", "HDR on please", "gamescope", attrs={"hdr": True}, hdr=False, covers="gamescope:hdr")
G("gs_convar", "set the gamescope option hdr mura correction to false", "gamescope", check=lambda w: w.convars["hdr_mura_correction"] == "false",
  may={"convars"}, covers="gamescope:convar")
for _name, _said, _says, _world in (
    ("gs_read_fps", "how many fps am I getting", r"overlay|can't|cannot|couldn't|not available|isn't available|don't", {"running": "Cuphead"}),
    ("gs_read_limit", "is there an fps limit on right now", "60", {"before_tune": {"fps_limit": 60}, "running": "Hades"}),
    ("gs_read_hz", "what refresh rate is the TV running at", "120", {}),
    ("gs_read_modes", "which refresh rates can this screen do", "100", {}),
    ("gs_read_hdr", "is HDR on", r"\bon\b|yes|enabled", {}),
    ("gs_read_peak", "how bright can this TV get in HDR", "800", {}),
    ("gs_read_vrr", "is VRR on", r"\boff\b|\bno\b|not|disabled|isn't", {}),
    ("gs_read_effects", "which reshade effects are there", "crt", {}),
    ("gs_read_app", "what's in front right now", "hades", {"running": "Hades"}),
    ("gs_read_options", "which gamescope options can I change", "mura", {}),
):
    G(_name, _said, "gamescope", says=_says, covers=f"gamescope:{_name.removeprefix('gs_')}", **_world)
for _name, _said, _tool in (
    ("no_vrr", "turn on variable refresh", "gamescope_set_vrr"), ("no_hdr", "switch HDR on", "gamescope_set_hdr"),
    ("no_bright", "set the brightness to 30", "gamescope_set_brightness"), ("no_tear", "allow screen tearing", "gamescope_set_tearing"),
):
    G(_name, _said, "unsupported", says=r"not|n't|unavailable|unsupported", ok=False, fail={_tool: "unsupported"}, hdr=False)
G("no_144", "144 hertz please", "unsupported", says="60|100|120", ok=False)
G("no_setting", "turn on ray tracing in the Steam settings", "unsupported", says=r"not|n't|no ", ok=False)

# ---- the same words in Steam and in a game
G("ctx_steam_audio", "open the audio settings", "context", at="settings/Audio")
G("ctx_game_audio", "turn the music volume down in the settings", "context", check=lambda w: any("music" in s.lower() for s in w.game_settings),
  may={"game_settings"}, running="Hades")
G("ctx_steam_while_game", "open the Steam display settings", "context", at="settings/Display", running="Hades")
G("ctx_game_vsync", "turn off vsync in the game", "context", check=lambda w: any("sync" in s.lower() for s in w.game_settings),
  may={"game_settings"}, running="Hades")
G("ctx_game_named", "set the graphics to low in Cuphead", "context", check=lambda w: any("low" in s.lower() for s in w.game_settings),
  may={"game_settings"}, running="Cuphead")
G("ctx_steam_named", "turn on reduce motion in Steam", "context", values={"Accessibility/Reduce Motion": True}, running="Hades")
G("ctx_store_page", "open the store", "context", at="store")
G("ctx_downloads_page", "show me my downloads", "context", at="downloads")
G("ctx_library_page", "go to my library", "context", at=("library", "library/home"), page="settings/Display")
G("ctx_friends_page", "open my friends list", "context", menu="quick_access/Friends")
G("ctx_volume", "volume to 30", "context", attrs={"volume": 30}, page="settings/Audio")
G("ctx_here", "open audio", "context", at="settings/Audio", page="settings/Display")
G("ctx_fps_here", "limit fps to 30", "context", tune={"fps_limit": 30}, page="settings/Display")

# ---- several steps in one breath
G("ch_failed_one", "Close Cuphead, go to Settings, and open my Display Settings.", "chain", at="settings/Display",
  attrs={"running": "", "closed": ["Cuphead"]}, running="Cuphead")
G("ch_disp_scale", "go to display and set the user interface scale to 90", "chain", values={"Display/User Interface Scale": 90}, at="settings/Display")
G("ch_back", "open Display, check Audio, then go back to Display", "chain", at="settings/Display")
G("ch_two_sets", "turn on reduce motion and high contrast mode", "chain",
  values={"Accessibility/Reduce Motion": True, "Accessibility/High Contrast Mode": True})
G("ch_three", "mute the sound, limit the fps to 60 and open the download settings", "chain", at="settings/Downloads",
  attrs={"muted": True}, tune={"fps_limit": 60})
G("ch_quit_launch", "close this game and start Hades", "chain", attrs={"running": "Hades", "closed": ["Cuphead"], "launched": ["Hades"]}, running="Cuphead")
G("ch_night", "uhm turn on night mode at like 30 and uh drop the brightness to 40", "chain", tune={"night_mode": 30, "brightness": 40})
G("ch_movie_wake", "go to customization, pick the Hades startup movie and use it as the wake movie", "chain",
  values={"Customization/Startup Movie": "Hades", "Customization/Use as Wake Movie": True})
G("ch_tab_tab", "open the controller settings and then the advanced ones", "chain", at="settings/Controller/Show Advanced Settings")
G("ch_dl", "pause my downloads and show me the download page", "chain", at="downloads",
  attrs={"downloads": {"Hades": "paused", "Stardew Valley": "paused"}})
G("ch_res_fps", "set the game to 1440p with FSR and cap it at 120", "chain", tune={"resolution": "2560x1440", "scaling": "fsr", "fps_limit": 120}, running="Hades")
G("ch_five", "close Cuphead, volume to 40, HDR off, turn on reduce motion and open the store", "chain", at="store",
  attrs={"running": "", "closed": ["Cuphead"], "volume": 40, "hdr": False}, values={"Accessibility/Reduce Motion": True}, running="Cuphead")
G("ch_look_then", "check if VRR is on and if not turn it on", "chain", tune={"vrr": True})
G("ch_look_leave", "check if HDR is on and if it isn't turn it on", "chain")
G("ch_sleep_dim", "set sleep to 2 hours and the dimming to 15 minutes", "chain", values={"Power/Sleep after": "2 hours", "Power/Dim display after": "15 minutes"})
G("ch_page_read", "open the power settings and tell me when it goes to sleep", "chain", at="settings/Power", says="30 minutes",
  settings={"Power/Sleep after": "30 minutes"})
G("ch_region_dl", "change the download region to Poland then resume the Hades download", "chain", values={"Downloads/Download region": "Poland"},
  attrs={"downloads": {"Hades": "downloading", "Stardew Valley": "queued"}}, downloads={"Hades": "paused", "Stardew Valley": "queued"})
G("ch_same_twice", "open the audio settings, then display, then audio again", "chain", at="settings/Audio")
G("ch_then_launch", "turn on the performance overlay and launch Deadlock", "chain", tune={"overlay": 1}, attrs={"running": "Deadlock", "launched": ["Deadlock"]})
G("ch_bt_output", "connect my pixel buds and set the volume to 25", "chain", check=lambda w: w.bluetooth["Pixel Buds Pro"], attrs={"volume": 25}, may={"bluetooth", "sink"})
G("ch_game_page", "open the page of Hades and then its achievements", "chain", at="game/Hades/achievements")
G("ch_library_set", "go to the library, then settings, then library settings", "chain", at="settings/Library")

# ---- the same shapes with other settings and pages: rules that only fit the requests above would show here
G("rx_tabs", "open audio settings, then the power settings, then back to the bluetooth settings", "chain", at="settings/Bluetooth")
G("rx_store_lib", "go to the store, then to my library", "chain", at=("library", "library/home"), page="settings/Display")
G("rx_saver_dim", "set the screensaver to 10 minutes and dimming to 5 minutes", "chain",
  values={"Power/Start screensaver after": "10 minutes", "Power/Dim display after": "5 minutes"})
G("rx_mono_beta", "turn on mono audio and the 24-hour clock", "chain", values={"Accessibility/Mono Audio": True, "System/24-hour clock": True})
G("rx_never_saver", "never start the screensaver", "change", values={"Power/Start screensaver after": "Never"})
G("rx_never_sleep", "don't ever go to sleep by yourself, set it to never", "change", values={"Power/Sleep after": "Never"})
G("rx_proxy_page", "head to internet settings and open the HTTP proxy page", "chain", at="settings/Internet/HTTP Proxy")
G("rx_force", "force compositing please", "gamescope", tune={"composite": True})
G("rx_cap", "launch Hades and cap the frames at 40", "chain", tune={"fps_limit": 40}, attrs={"running": "Hades", "launched": ["Hades"]})
G("rx_back_game", "take me back to the game", "steam", attrs={"focused": "Hades"}, running="Hades", may={"focused"}, focus="Steam")
G("rx_pad_layout", "show me the button layout for Cuphead", "steam", at="game/Cuphead/controller")
G("rx_split_name", "open the blue tooth settings", "spoken", at="settings/Bluetooth")
G("rx_unlock", "tell me with a pop-up when I unlock an achievement", "change", values=lambda w: any(
    v is True for k, v in w.values.items() if "unlock an achievement" in k))
G("rx_shuffle_wake", "shuffle the startup movies and use them as wake movie too", "chain",
  values={"Customization/Shuffle Startup Movie": True, "Customization/Use as Wake Movie": True})

# ---- changes of mind, corrections, follow-ups
G("co_other", "open keyboard settings, no wait, display settings", "correct", at="settings/Display")
G("co_number", "cap the fps at 30, no, 60", "correct", tune={"fps_limit": 60})
G("co_wrong_page", "no, you opened keyboard instead of display", "correct", at="settings/Display", page="settings/Keyboard",
  thread=[("open my display settings", "steam_page", {"page": "settings", "tab": "keyboard"}, "The keyboard settings are open.")])
G("co_not_that", "that's not it, I meant the audio settings", "correct", at="settings/Audio", page="settings/Accessibility",
  thread=[("open the sound settings", "steam_page", {"page": "settings", "tab": "accessibility"}, "The accessibility settings are open.")])
G("co_back", "go back", "correct", at="settings/Display", page="settings/Audio", 
  thread=[("open the display settings", "steam_page", {"page": "settings", "tab": "display"}, "The display settings are open."),
          ("open the audio settings", "steam_page", {"page": "settings", "tab": "audio"}, "The audio settings are open.")], came_from="settings/Display")
G("co_undo_motion", "turn it back off", "correct", values={"Accessibility/Reduce Motion": False}, settings={"Accessibility/Reduce Motion": True},
  thread=[("turn on reduce motion", "steam_setting", {"change": "turn on reduce motion"}, "Reduce Motion: on.")])
G("co_lower", "a bit less, make it 40", "correct", tune={"night_mode": 40}, before_tune={"night_mode": 60},
  thread=[("night mode at 60", "display_tune", {"setting": "night_mode", "value": "60"}, "Night mode is at 60.")])
G("co_and_that", "now do the same with high contrast", "correct", values={"Accessibility/High Contrast Mode": True}, settings={"Accessibility/Reduce Motion": True},
  thread=[("turn on reduce motion", "steam_setting", {"change": "turn on reduce motion"}, "Reduce Motion: on.")])
G("co_nevermind", "ah never mind, forget it", "correct", direct=True)
G("co_fps_more", "make it 120 instead", "correct", tune={"fps_limit": 120}, before_tune={"fps_limit": 60},
  thread=[("limit fps to 60", "display_tune", {"setting": "fps_limit", "value": "60"}, "The frame limit is 60.")])

# ---- Steam's other places
G("st_qam", "open the quick access menu", "steam", menu="quick_access", covers="steam:quick access")
G("st_qam_perf", "open the performance tab in quick access", "steam", menu="quick_access/Performance", covers="steam:quick access")
G("st_notif", "show me my notifications", "steam", check=lambda w: "otif" in w.side_menu, says=None, covers="steam:notifications")
G("st_notif_read", "any new notifications", "steam", says="hades|alex", covers="steam:notifications")
G("st_qam_friends", "open friends in the quick menu", "steam", menu="quick_access/Friends", covers="steam:quick access")
G("st_menu", "open the Steam menu", "steam", check=lambda w: w.side_menu == "main", covers="steam:steam menu")
G("st_lib_installed", "show only installed games in my library", "steam", check=lambda w: w.library.startswith("Installed"), covers="steam:library view")
G("st_lib_fav", "show my favorite games in the library", "steam", check=lambda w: w.library.startswith("Favorites"), covers="steam:library view")
G("st_col_list", "what collections do I have", "steam", says=("co-?op", "rogue"), covers="steam:collections")
G("st_col_open", "open my roguelikes collection", "steam", check=lambda w: w.library.startswith("Roguelikes"), covers="steam:collections")
G("st_col_add", "add Hades to the couch co-op collection", "steam", check=lambda w: "Hades" in w.collections["Couch Co-op"], may={"collections"}, covers="steam:collections")
G("st_col_remove", "take Slay the Spire out of roguelikes", "steam", check=lambda w: w.collections["Roguelikes"] == ["Hades"], may={"collections"}, covers="steam:collections")
G("st_search_lib", "search my library for Hades", "steam", check=lambda w: "hades" in str(w.searched).lower(), may={"searched", "field", "typed", "keys"}, covers="steam:search")
G("st_search_store", "search the store for racing games", "steam", check=lambda w: "racing" in str(w.searched.get("store")).lower(), may={"searched", "field", "typed", "keys"}, covers="steam:search")
G("st_wishlist", "open my wishlist", "steam", at="wishlist", covers="steam:wishlist")
G("st_media", "show my recordings and screenshots", "steam", at="media", covers="steam:media")
G("st_game_page", "open the page for Stardew Valley", "steam", at="game/Stardew Valley", covers="steam:game page")
G("st_game_props", "open the properties of Cuphead", "steam", at="game/Cuphead/properties", covers="steam:game page")
G("st_game_pad", "open the controller layout for Hades", "steam", at="game/Hades/controller", covers="steam:game page")
G("st_dlc", "show me the DLC for The Witcher 3", "steam", at="game/The Witcher 3: Wild Hunt/dlc", covers="steam:game page")
G("st_downloads", "what's downloading right now", "steam", says="hades", covers="steam:downloads")
G("st_friend_msg", "text Alex on Steam that I'm starting in 5 minutes", "steam", check=lambda w: w.sent and w.sent[0][0] == "Alex", may={"sent"}, covers="steam:friends")
G("st_home", "go to the Steam home screen", "steam", at="library/home", page="store", covers="steam:home")
G("st_where", "which steam page is open", "steam", says="display", page="settings/Display", covers="steam:state")
G("st_offline", "go offline in Steam", "steam", attrs={"offline": True}, covers="steam:client")
G("st_sleep", "put the console to sleep", "steam", attrs={"power": ["sleep"]}, covers="steam:power")
G("st_app_switch", "switch to the game", "steam", attrs={"focused": "Hades"}, running="Hades", covers="gamescope:focus", may={"focused"}, focus="Steam")

# ---- free-form: here the screen is the right place
G("ff_type", "type hello there", "freeform", direct=False, attrs={"field": "hello there"}, may={"typed", "searched"}, page="search")
G("ff_clear", "clear the search field", "freeform", direct=False, attrs={"field": ""}, field="racing", may={"typed", "searched"}, page="search")
G("ff_replace", "clear that and search for Portal instead", "freeform", direct=False, check=lambda w: "portal" in (w.field + str(w.searched)).lower(),
  field="racing", may={"typed", "searched", "field", "keys"}, page="search")
G("ff_click", "click on Manage", "freeform", direct=False, at="game/Hades/manage", page="game/Hades")
G("ff_click_tab", "click on Accessibility on the left", "freeform", direct=False, at="settings/Accessibility", page="settings/Display")
G("ff_look", "what's on the screen", "freeform", direct=False, says="display|scale|resolution|settings", page="settings/Display")
G("ff_preview", "press the preview button for the screensaver", "freeform", direct=False,
  check=lambda w: any("Preview" in k for k in w.dom.pressed), page="settings/Customization")
G("ff_word", "delete the last word", "freeform", direct=False, attrs={"field": "racing"}, field="racing games", may={"searched"}, page="search")

# ---- a tool that is missing or fails: the rest still gets done
G("fail_part", "turn on VRR and set the volume to 20", "failure", attrs={"volume": 20}, says=r"not|n't|unavailable|unsupported", ok=False,
  fail={"gamescope_set_vrr": "unsupported"})
G("fail_once", "limit the frame rate to 60", "failure", tune={"fps_limit": 60}, fail_once={"gamescope_set_fps_limit": "timed out"})
G("fail_first", "HDR on and open the display settings", "failure", at="settings/Display", ok=False, hdr=False, says=r"not|n't|unsupported",
  fail={"gamescope_set_hdr": "unsupported"})
G("fail_none", "turn my lava lamp on", "failure", direct=True, ok=False, may={"field"})

# ---- slang, misheard words, cut-off ends
G("sp_filler", "uhm hey can you like open the uh the display settings thing", "spoken", at="settings/Display")
G("sp_misheard", "open this play settings", "spoken", at="settings/Display")
G("sp_misheard2", "turn on reduced emotion", "spoken", values={"Accessibility/Reduce Motion": True})
G("sp_slang", "yo crank the brightness all the way up", "spoken", tune={"brightness": 100})
G("sp_kill", "kill this game and take me home", "spoken", at="library/home", attrs={"running": "", "closed": ["Hades"]}, running="Hades")
G("sp_cutoff", "set the frame limit to 60 and then uh", "spoken", tune={"fps_limit": 60})
G("sp_polite", "would you mind turning the UI sounds off for me", "spoken", values={"Audio/Enable UI sounds": False}, settings={"Audio/Enable UI sounds": True})
G("sp_yellow", "the screen's way too blue at night, do something, night mode or whatever", "spoken",
  check=lambda w: bool(w.tune.get("night_mode")) or w.values["Display/Enable Night Mode (until morning)"] or w.values["Display/Schedule Night Mode"],
  values=lambda w: True, tune=ANY)
G("sp_repeat", "open the the storage uh the storage settings", "spoken", at="settings/Storage")
G("sp_deadlock", "launch that lock", "spoken", attrs={"running": "Deadlock", "launched": ["Deadlock"]})
G("sp_ramble", "so I was thinking maybe we should like get rid of the fps cap", "spoken", tune={"fps_limit": 0}, before_tune={"fps_limit": 60})
G("sp_smooth", "make the picture sharper, sharpness 2", "spoken", tune={"sharpness": 2})

# ---- the friends list and other things that are clicked by name (from a real evening: "click on ..." opened another app)
_FL = "quick_access/Friends"
G("cl_friends_then", "Open my friends list and click on Alex.", "click", menu=_FL, attrs={"friend_open": "Alex"})
G("cl_friend_here", "click on Mika", "click", menu=_FL, attrs={"friend_open": "Mika"}, side_menu=_FL)
G("cl_friend_open", "uh open my friend Jordan", "click", menu=_FL, attrs={"friend_open": "Jordan"})
G("cl_friend_chat", "open the chat with Sam", "click", menu=_FL, attrs={"friend_open": "Sam"})
G("cl_friend_pad", "go to my friends list and pick Noor with the gamepad", "click", menu=_FL, attrs={"friend_open": "Noor"})
G("cl_friend_again", "No, you failed. Open the friends list again and click on Alex.", "click", menu=_FL, attrs={"friend_open": "Alex"},
  thread=(("Open my friends list and click on Alex.", "ui_click", {"target": "Alex"}, "Clicked Alex."),))
G("cl_friend_didnt", "No, you still didn't click on it. You need to use the gamepad for that.", "click", menu=_FL, attrs={"friend_open": "Mika"},
  thread=(("Open my friends list and click on Mika.", "ui_click", {"target": "Mika"}, "Clicked Mika."),), side_menu=_FL)
G("cl_friends_who", "pull up my friends real quick", "click", menu=_FL)
G("cl_friends_game", "show me my friends list", "click", menu=_FL, running="Hades")
G("cl_unknown_friend", "open my friend Bartholomew", "click", ok=False, says=r"Bartholomew|no friend|find|which|who")
G("cl_quick_perf", "open the quick menu and go to performance", "click", menu="quick_access/Performance")
G("cl_quick_here", "click on notifications", "click", menu="quick_access/Notifications", side_menu="quick_access")
G("cl_menu", "open the Steam menu", "click", menu="main")
G("cl_close", "close this menu", "click", menu="", side_menu=_FL)
G("cl_tile", "click on Cuphead", "click", at="game/Cuphead", page="library")
G("cl_tile_not_play", "open the page of Hades, don't start it", "click", at="game/Hades")
G("cl_tab", "click on Collections", "click", check=lambda w: w.library == "Collections" or w.at("library/tab/Collections"), page="library")
G("cl_row", "tap reduce motion", "click", values={"Accessibility/Reduce Motion": True}, page="settings/Accessibility")
G("cl_library_app", "Open my Steam library.", "click", at=("library", "library/home"), page="store")
G("cl_three", "open my friends, click on Sam, and then go to my downloads", "click", at="downloads")
G("cl_app_away", "minimize Cursor", "click", check=lambda w: w.focused == "Steam", may={"focused"}, focus="Cursor")
G("cl_app_library", "Open my Steam library.", "click", at="library", check=lambda w: w.focused == "Steam", may={"focused"}, focus="Cursor", page="store")

# ---- Steam's own screenshot
G("shot_plain", "take a screenshot", "screenshot", attrs={"screenshots": 1})
G("shot_game", "uh quick, screenshot this", "screenshot", attrs={"screenshots": 1}, running="Hades")
G("shot_app", "take a Steam screenshot", "screenshot", attrs={"screenshots": 1}, focus="Cursor")
G("shot_then", "take a screenshot and then open my downloads", "screenshot", at="downloads", attrs={"screenshots": 1})
G("shot_look", "show me my screenshots", "screenshot", at="media")

# ---- the clock: Rory once made up "00:00 UTC"
class Clock(str):
    """A pattern filled with the time of the moment it is compared."""


for _name, _said, _says in (("time_plain", "what time is it", r"\b{H}[:.]{M}|\b{h}[:.]{M}"), ("time_answer", "Answer me, what time is it?", r"\b{H}[:.]{M}|\b{h}[:.]{M}"),
                            ("time_day", "what day is it today", r"{A}"), ("time_date", "uh what's the date", r"{d}")):
    G(_name, _said, "clock", says=Clock(_says))

# ---- notes: look them up and put them on the screen, also with an app in front
_NOTES = {"Boss order": "first the hydra, then the twins", "Shopping list": "milk, coffee, batteries"}
G("note_show", "show me the note about the boss order", "notes", attrs={"shown_note": "Boss order"}, notes=dict(_NOTES))
G("note_screen", "put my shopping list note up on the screen", "notes", attrs={"shown_note": "Shopping list"}, notes=dict(_NOTES), running="Hades")
G("note_app", "can you open my note with the shopping list", "notes", attrs={"shown_note": "Shopping list"}, notes=dict(_NOTES), focus="Cursor")
G("note_what", "check what notes I already have", "notes", says=r"boss order(.|\n)*shopping|shopping(.|\n)*boss order", may={"shown_note"}, notes=dict(_NOTES))
G("note_read", "what did I write down for shopping", "notes", says=r"milk", may={"shown_note"}, notes=dict(_NOTES))
G("note_hide", "take that note off the screen", "notes", attrs={"shown_note": None}, notes=dict(_NOTES), shown_note="Boss order")
