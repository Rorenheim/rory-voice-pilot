"""Steam and Game Mode skills: settings, pages, client actions, gamescope display controls.

Registered into the router's registry (imported by skills.catalog), so the intent model and the
planner see them with these descriptions.
"""

from __future__ import annotations

import json
import re

from voicepilot.router.registry import Context, skill
from voicepilot.skills import gamescope, steamdom, steamui
from voicepilot.skills.common import use_gpu

# SteamClient calls behind simple spoken actions. Power and account actions are left out.
CLIENT_ACTIONS = {
    "pause downloads": ("SteamClient.Downloads.EnableAllDownloads(false)", "Paused all downloads."),
    "resume downloads": ("SteamClient.Downloads.EnableAllDownloads(true)", "Resumed downloads."),
    "go offline": ("SteamClient.User.GoOffline()", "Steam is going offline."),
    "go online": ("SteamClient.User.GoOnline()", "Steam is going online."),
    "check for updates": ("SteamClient.Updates.CheckForUpdates()", "Checking for Steam updates."),
    "exit big picture": ("SteamClient.UI.ExitBigPictureMode()", "Left Big Picture."),
    "music play pause": ("SteamClient.Music.TogglePlayPause()", "Toggled music."),
    "music next": ("SteamClient.Music.PlayNext()", "Next track."),
    "music previous": ("SteamClient.Music.PlayPrevious()", "Previous track."),
    "music louder": ("SteamClient.Music.IncreaseVolume()", "Music louder."),
    "music quieter": ("SteamClient.Music.DecreaseVolume()", "Music quieter."),
    "music mute": ("SteamClient.Music.ToggleMuteVolume()", "Toggled music mute."),
    "show screenshots folder": ("SteamClient.Screenshots.ShowScreenshotsOnDisk && SteamClient.Screenshots.ShowScreenshotsOnDisk()",
                                "Opened the screenshots folder."),
}
_ALIASES = {
    "pause download": "pause downloads", "stop downloads": "pause downloads", "resume download": "resume downloads",
    "start downloads": "resume downloads", "offline": "go offline", "online": "go online",
    "update steam": "check for updates", "updates": "check for updates", "leave big picture": "exit big picture",
    "desktop mode": "exit big picture", "play music": "music play pause", "pause music": "music play pause",
    "next song": "music next", "next track": "music next", "previous song": "music previous",
}


def _client_action(said: str) -> str | None:
    low = re.sub(r"[^a-z ]+", " ", said.lower())
    for key in list(CLIENT_ACTIONS) + list(_ALIASES):
        if all(word in low.split() for word in key.split()):
            return _ALIASES.get(key, key)
    return None


@skill("steam_setting", 'change any Steam setting (Big Picture / Game Mode settings: startup movie or boot screen, '
       'screensaver, notifications, downloads, audio, display scaling, accessibility, keyboard, friends & chat, '
       'in-game overlay, game recording, remote play, cloud, compatibility, store, library, interface). '
       '"goal" = the whole request in the user\'s words.')
def steam_setting(ctx: Context):
    from voicepilot.skills import steam_settings

    return steam_settings.change(ctx.field("goal") or ctx.text, use_gpu())


@skill("steam_ui", 'do something on a Steam page that is not a setting: in the library, a game\'s page, '
       'store, downloads list, media or friends. "goal" = the whole request.')
def steam_ui(ctx: Context):
    from voicepilot.skills import steam_agent

    return steam_agent.run(ctx.field("goal") or ctx.text, use_gpu())


@skill("steam_client", 'Steam client action: "target" = pause downloads, resume downloads, go offline, go online, '
       'check for updates, exit big picture, music play pause, music next, music previous, music louder, '
       'music quieter, music mute, show screenshots folder.')
def steam_client(ctx: Context):
    action = _client_action(ctx.field("target") or "") or _client_action(ctx.text)
    if action is None:
        return False, "That Steam action isn't available."
    script, message = CLIENT_ACTIONS[action]
    values = steamui.evaluate(f"(() => {{ try {{ {script}; return true; }} catch (e) {{ return String(e); }} }})()")
    if any(v is True for v in values):
        return True, message
    return False, f"Steam didn't accept that ({next((v for v in values if v), 'no answer')})."


@skill("gamescope", 'Game Mode display: "target" = fps limit, scaling filter, scaler, sharpness, vrr, tearing, hdr, '
       'night mode or force composition; "text" = the value (a number, on/off, fsr/nis/linear/nearest/pixel, '
       'auto/integer/fit/fill/stretch).')
def gamescope_skill(ctx: Context):
    return gamescope.apply(ctx.field("target") or ctx.text, ctx.field("text", "goal"))


@skill("steam_page", 'open a Steam page: "target" = home, library, store, friends, media (screenshots and '
       'recordings), downloads or settings.')
def steam_page(ctx: Context):
    target = (ctx.field("target") or ctx.text).lower()
    key = next((k for k in steamdom.MENU if k in target), None)
    if key and steamdom.available() and steamdom.go(key):
        return True, f"Opened {steamdom.MENU[key]}."
    return steamui.open_page(target)
