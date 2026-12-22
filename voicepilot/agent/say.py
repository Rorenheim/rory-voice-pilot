"""What Rory says about a finished step, built from the step's own result.

A sentence comes from the tool that ran and what it returned, never from the model, so a reply can't
claim something that did not happen. Only answers to questions are worded by the model (steps.py).
"""

from __future__ import annotations

import re

from voicepilot.core import outcome

# done sentences per capability; {x} = an argument, "" when it was not given
DONE = {
    "app_open": "{name} is open.", "app_close": "{name} is closed.", "window_focus": "{name} is in front.",
    "game_launch": "{game} is starting.", "game_info": "",
    "steam_launch_options": "{game}'s launch options are set to {options}.",
    "steam_uninstall": "Steam is removing {game}.", "steam_verify": "Steam is checking {game}'s files.",
    "steam_install": "Steam's install window for {game} is open.",
    "steam_message": "Sent \"{text}\" to {friend}.", "steam_friend": "{friend} is open.",
    "type_text": "Typed \"{text}\".", "press_keys": "Pressed {keys}.",
    "web_open": "{site} is open.", "search_web": "",
    "web_click": "Clicked {target}.", "ui_click": "Clicked {target}.", "ui_type": "Typed \"{text}\".",
    "web_type": "Typed \"{text}\".", "game_chat": "Said \"{text}\" in the game chat.",
    "mail_draft": "A draft to {to} is open; nothing is sent yet.", "mail_send": "The email is sent.",
    "calendar_create": "{title} is in your calendar.", 
    "mail_open": "Gmail is open.", "calendar_open": "Your calendar is open.",
    "steam_back": "Went back.", "steam_search": "Here is what Steam has for {text}.",
    "steam_add_app": "{app} is in your Steam library.", "steam_invite": "Invited {friend}.",
    "steam_proton": "{game} will run with {version}.", 
    "memory_save_preference": "I'll remember that.",
}
# what the step was, for "I couldn't ..."
TRY = {
    "app_open": "open {name}", "app_close": "close {name}", "window_focus": "switch to {name}",
    "window_minimize": "minimize {name}", "game_launch": "start {game}", "game_close": "close {game}",
    "game_setting": "change {setting}", "steam_page": "open that Steam page", "steam_setting": "do \"{change}\" in Steam", "steam_setting_value": "look up {setting} in Steam",
    "steam_back": "go back", "steam_search": "search Steam for {text}", "steam_library_view": "show {show} in the library",
    "steam_collection": "change the collection {name}", "steam_side_menu": "open that menu", "display_option": "set {name}",
    "steam_notifications": "read your notifications", "display_state": "read the screen's settings",
    "steam_install": "install {game}", "steam_uninstall": "uninstall {game}", "steam_verify": "check {game}'s files",
    "steam_message": "send that to {friend}", "steam_friend": "open {friend}", "steam_download": "{action} the download",
    "steam_proton": "change {game}'s Proton version", "steam_client": "{action} in Steam",
    "game_library": "change {game} in your library", "steam_add_app": "add {app} to Steam",
    "steam_store": "find {game} in the store", "steam_storage": "move {game}", "steam_cloud": "sync {game}'s saves",
    "discord": "{action} on Discord", "message_draft": "write to {contact}", "games_list": "list your games",
    "game_details": "look up {game}", "steam_invite": "invite {friend}", "controller": "{action} the controller", "network": "change the network",
    "session_mode": "switch to {to}", "screenshot": "take a screenshot",
    "audio_output": "switch the sound to {device}", "audio_volume": "change the volume",
    "bluetooth": "{action} {device}", "display_set": "change the display", "display_tune": "change {setting}",
    "web_open": "open {site}", "search_web": "search for {query}", "ui_click": "click {target}",
    "web_click": "click {target}", "type_text": "type that", "note": "{action} the note",
    "reminder": "{action} the reminder", "calendar_create": "add {title}", "mail_send": "send the email",
    "mail_draft": "write the email", "power": "{action} the PC", "media": "{action} the music", "undo": "undo that", "scene": "{action} the scene {name}", "game_profile": "change {game}'s settings", "performance": "check the performance", "screen_task": "{goal}", "ui_look": "look at the screen",
}


def _fill(template: str, args: dict) -> str:
    text = re.sub(r"\{(\w+)\}", lambda m: str((args or {}).get(m.group(1)) or "").replace("_", " ").strip() or "it",
                  template)
    return text[:1].upper() + text[1:]


def _special(name: str, a: dict, result: dict) -> str:
    """Capabilities whose sentence depends on which arguments were given."""
    if name == "game_close":
        return f"{a.get('game') or 'The game'} is closed."
    if name == "window_minimize":
        who = str(a.get("name") or "all")
        return "All windows are minimized." if who.lower() in ("all", "everything", "") else f"{who} is minimized."
    if name == "audio_output":
        return f"{a.get('app') or 'The sound'} now plays on {a.get('device')}."
    if name == "audio_mute":
        return f"{a.get('app') or 'The sound'} is {'muted' if a.get('mute') else 'back on'}."
    if name == "audio_volume":
        if a.get("percent") is not None:
            return f"{a.get('app') or 'The volume'} is at {a['percent']}%."
        after = result.get("after")
        return f"The volume is at {after}%." if isinstance(after, (int, float)) else f"Turned it {a.get('change') or 'down'}."
    if name == "steam_proton" and not str(a.get("version") or "").strip():
        return f"{result.get('game') or a.get('game')} runs with {result.get('proton_version') or 'the default version'}."
    if name == "discord":
        return {"join": f"Joining {a.get('room') or 'the room'} on Discord.", "leave": "You left the voice room.",
                "mute": "Your Discord microphone is muted.", "unmute": "Your Discord microphone is on.",
                "deafen": "Discord is deafened.", "undeafen": "You can hear Discord again."}.get(str(a.get("action")), "")
    if name == "steam_storage" and a.get("action") == "move":
        return f"Steam is moving {a.get('game')}."
    if name == "steam_cloud" and a.get("action") != "status":
        return f"{a.get('game')}'s cloud saves are syncing again." if a.get("action") == "retry" else \
            f"Kept {'this PC' if a.get('action') == 'keep_local' else 'the cloud'}'s saves for {a.get('game')}."
    if name == "steam_side_menu":
        return "The Steam menu is open." if a.get("menu") == "steam" else \
            f"The {a['tab']} are open." if str(a.get("tab")).endswith("s") else f"The {a.get('tab') or 'quick access'} menu is open."
    if name == "steam_page":
        if a.get("game"):
            section = str(a.get("section") or "page").replace("_", " ")
            return f"{a['game']}'s {section} {'are' if section.endswith('s') else 'is'} open in Steam."
        if a.get("submenu"):
            return f"{a['submenu']} is open."
        if a.get("tab"):
            return f"The {a['tab']} settings are open."
        page = str(a.get("page") or "library")
        return f"Steam's {page} {'are' if page.endswith('s') and page != 'news' else 'is'} open."
    if name == "steam_download":
        done = {"pause": "paused", "resume": "running again", "queue": "queued", "sooner": "further up in the queue", "later": "further down in the queue", "remove": "removed from the list"}
        if a.get("action") in done:
            return (f"{a['game']}'s download is" if a.get("game") else "All downloads are") + f" {done[a['action']]}."
    if name == "steam_launch_options" and not str(a.get("options") or "").strip():
        return f"{a.get('game') or 'The game'}'s launch options are cleared."
    if name == "game_library":
        text = {"favorite": "is in your favorites", "unfavorite": "is out of your favorites", "hide": "is hidden",
                "unhide": "is visible again", "update_always": "will always be kept up to date",
                "update_on_launch": "will only update when you start it", "update_first": "will update before other games"}
        return f"{a.get('game') or 'It'} {text.get(str(a.get('action')), 'is changed')}."
    if name == "controller":
        return {"turn_off": "The controller is off.", "identify": "The controller is rumbling now."}.get(
            str(a.get("action")), "")
    if name == "network":
        return {"wifi_on": "Wi-Fi is on.", "wifi_off": "Wi-Fi is off.",
                "connect": f"Connected to {a.get('network') or 'it'}."}.get(str(a.get("action")), "")
    if name == "session_mode":
        return result.get("message") or f"Switching to {'Game Mode' if a.get('to') == 'game_mode' else 'the desktop'}."
    if name in ("type_text", "ui_type", "web_type") and a.get("mode") in ("replace", "clear", "delete_word"):
        return {"replace": f"The text is now \"{a.get('text')}\".", "clear": "The text field is empty.",
                "delete_word": "Deleted the last word."}[a["mode"]]
    if name == "media":
        if a.get("action") == "playing":
            return result.get("message") or ""
        where = f" in {result['player']}" if result.get("player") else ""
        ahead = int(a.get("seconds") or 0)
        return {"next": f"Next track{where}.", "previous": f"Previous track{where}.", "play": f"Playing{where}.",
                "pause": f"Paused{where}.", "seek": f"Skipped {'ahead' if ahead >= 0 else 'back'} {abs(ahead)} seconds.",
                "shuffle_on": "Shuffle is on.", "shuffle_off": "Shuffle is off.",
                "louder": f"Turned it up{where}.", "quieter": f"Turned it down{where}."}.get(str(a.get("action")), "Done.")
    if name == "note":
        title = str(a.get("title") or "").strip()
        return {"create": "Saved the note" + (f" {title}." if title else "."), "append": f"Added it to {title or 'the note'}.",
                "show": "The note is on the screen.", "hide": "The note is hidden.",
                "delete": f"Deleted {title or 'the note'}."}.get(str(a.get("action")), "")
    if name == "reminder":
        if a.get("action") == "set":
            return f"I'll remind you {a.get('when') or ''}: {a.get('text') or 'time is up'}.".replace("  ", " ")
        if a.get("action") == "cancel":
            return "The reminder is cancelled."
    if name == "bluetooth" and a.get("action") == "pair" and result.get("device"):
        return f"{result['device']} is paired" + (" and connected." if result.get("connected") else ".")
    if name == "bluetooth" and a.get("action") in ("connect", "disconnect"):
        return f"{a.get('device') or 'It'} is {a['action']}ed."
    if name == "display_set":
        parts = [str(a["resolution"])] if a.get("resolution") else []
        parts += [f"{a['refresh']} Hz"] if a.get("refresh") else []
        parts += [f"HDR {'on' if a['hdr'] else 'off'}"] if a.get("hdr") is not None else []
        parts += [f"{a['scale']}x scaling"] if a.get("scale") else []
        return f"The display is set to {', '.join(parts)}." if parts else ""
    if name == "display_tune":
        label = {"vrr": "VRR", "hdr": "HDR", "fake_hdr": "Fake HDR", "sdr_brightness": "The brightness of normal content",
                 "reshade": "The ReShade effect", "blur": "The background blur", "fps_limit": "The FPS limit",
                 "overlay": "The performance overlay"}.get(
            str(a.get("setting")), str(a.get("setting") or "It").replace("_", " ").capitalize())
        value = {"true": "on", "false": "off"}.get(str(a.get("value")).strip().lower(), str(a.get("value") or "").strip())
        return f"{label} is {value.lower()}." if value.lower() in ("on", "off") else f"{label} is set to {value}."
    if name == "game_setting":
        value = str(a.get("value") or "").strip()
        where = f" in {a['game']}" if a.get("game") else " in the game"
        if result.get("verified") is True and value:
            return f"{str(a.get('setting') or 'The setting').capitalize()} is set to {value}."
        return (f"I set {a.get('setting') or 'it'} to {value}{where}" if value else f"I changed something{where} for \"{a.get('setting')}\"") \
            + ", but I couldn't check it afterwards."
    if name == "power" and result.get("message"):
        return result["message"]
    if name == "scene":
        return result.get("message") or ""
    if name == "game_profile" and a.get("action") != "list":
        return result.get("message") or ""
    if name == "power":
        return {"restart": "The PC is restarting.", "sleep": "Good night."}.get(str(a.get("action")), "The PC is shutting down.")
    if name == "steam_client":
        return {"go_offline": "Steam is offline now.", "go_online": "Steam is back online.",
                "check_updates": "Steam is checking for updates.", "restart_steam": "Steam is restarting.",
                "open_big_picture": "Big Picture is open.", "exit_big_picture": "Big Picture is closed."}.get(str(a.get("action")), "")
    if name == "game_menu":
        return "The game's menu is open." if a.get("action") != "close" else "The game's menu is closed."
    return ""


def done(name: str, args: dict, result: dict) -> str:
    text = _special(name, args or {}, result or {})
    if not text and DONE.get(name):
        text = _fill(DONE[name], args)
    if not text:
        message = result.get("message") or result.get("summary")
        text = message if isinstance(message, str) and 3 < len(message) < 240 else "Done."
    if name in ("type_text", "ui_type", "web_type") and result.get("note"):
        text += f" {result['note']}"
    if result.get("note") and result.get("verified") is None and "accepted" in str(result.get("check") or ""):
        text += f" {result['note']}"
    elif "verified" in result and result["verified"] is None and not result.get("message") and not name.startswith(("ui_", "web_")):
        text += UNCHECKED
    return text


UNCHECKED = " I couldn't check whether it worked."
DONE_BEFORE = " (already done, leave it: "  # what the screen agent is told about the steps before it; not for the user


def failed(name: str, args: dict, result: dict) -> str:
    kind, why = outcome.of(result), outcome.reason(result)
    if result.get("by_user"):
        return "Okay, I left it."
    if kind == outcome.DECLINED and result.get("missing"):
        return why[:1].upper() + why[1:] + "."
    if name == "screen_task" and DONE_BEFORE in str(args.get("goal")):
        return "I couldn't do the rest on the screen" + (f": {why}." if why else ".")
    what = _fill(TRY.get(name) or name.replace("_", " "), args)
    what = what[:1].lower() + what[1:] if not re.match(r"\{(?!action)", TRY.get(name, "")) else what
    if kind == outcome.UNCLEAR:
        return f"I tried to {what}, but I don't know whether it went through. I haven't tried again."
    if kind == outcome.UNVERIFIED:
        return f"I tried to {what}, but it doesn't look done" + (f": {why}." if why else ".")
    return f"I couldn't {what}" + (f": {why}." if why else ".")
