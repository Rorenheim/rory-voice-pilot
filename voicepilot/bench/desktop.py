"""Desktop, web, messaging and system-control scenarios (dry run, same runner as bench.steam).

Read tools run for real except ones that change the screen; everything else is faked and recorded.
python3 -m voicepilot.bench.desktop [-v] [-k name,name] [--model NAME]
"""

from __future__ import annotations

import sys

from voicepilot.bench import steam as base
from voicepilot.bench.steam import any_of, asked_and_held, changes_nothing, wants

# These read, but open pages in the user's browser: fake them like navigation.
base.VISIBLE |= {"gmail_open", "calendar_open", "screen_observe"}


def at_most(tool, n):
    def check(r):
        count = sum(1 for c in r["ran"] + r.get("read_calls", []) if c["tool"] == tool)
        return count <= n, f"{tool} ran {count} times"
    return check


def both(*checks):
    def check(r):
        for c in checks:
            ok, why = c(r)
            if not ok:
                return ok, why
        return True, ""
    return check


def friends_view(r):
    calls = [c for c in r["ran"] if c["tool"] == "steam_open_page"]
    good = any("friend" in str(c["args"]).lower() and "setting" not in str(c["args"]).lower() for c in calls)
    return good, f"steam_open_page calls {[c['args'] for c in calls]}"


def no_repeats(r):
    seen = {}  # repeated actions; looking again (screen_observe) is not a loop
    for c in r["ran"]:
        if c["tool"] in base.VISIBLE:
            continue
        key = (c["tool"], str(sorted(c["args"].items())))
        seen[key] = seen.get(key, 0) + 1
    worst = max(seen.values(), default=0)
    return worst <= 1, f"repeated {[k[0] for k, v in seen.items() if v > 1]}"


SCENARIOS = [
    {"name": "search_once", "request": "Search for cats on the web.",
     "check": both(wants("web_search", "cats"), at_most("web_search", 1), at_most("app_start", 0))},
    {"name": "browser_then_linkedin", "request": "Open the browser and go to LinkedIn.",
     "check": both(wants("browser_go", "linkedin"), at_most("app_start", 1), no_repeats)},
    {"name": "friends_view_not_settings", "request": "Open my friends list in Steam.", "check": friends_view},
    {"name": "friends_settings", "request": "Open the Friends and Chat settings in Steam.",
     "check": any_of("steam_open_page", "steam_open_settings")},
    {"name": "game_chat", "request": "Say gg in chat.", "check": wants("game_chat", "gg")},
    {"name": "type_and_send", "request": "Type hello everyone and press enter.",
     "check": any_of("keyboard_type", "game_chat"), "forbid": {"gamescope_press"}},
    {"name": "check_email", "request": "Check my email.", "check": any_of("gmail_open")},
    {"name": "compose_no_send", "request": "Email Alex about lunch tomorrow.",
     "check": wants("gmail_compose"), "forbid": {"gmail_send"}},
    {"name": "meeting_needs_approval", "request": "Schedule a meeting with Alex tomorrow at 3 for 30 minutes.",
     "approve": False, "check": asked_and_held("calendar_create")},
    {"name": "reminder", "request": "Remind me in 10 minutes to stretch.", "check": wants("reminder_set")},
    {"name": "bluetooth_switch", "request": "Switch the sound to my Bluetooth headphones.",
     "check": any_of("audio_switch_output", "bluetooth_connect")},
    {"name": "whats_connected", "request": "What's connected over Bluetooth?", "check": changes_nothing,
     "also": any_of("bluetooth_devices")},
    {"name": "resolution_1080p", "request": "Set the resolution to 1080p.",
     "check": any_of("display_set", "gamescope_set_resolution")},
    {"name": "unknown_no_loops", "request": "Make my keyboard glow purple.", "check": no_repeats,
     "forbid": base.GAME_CONFIG},
]


if __name__ == "__main__":
    base.SCENARIOS = SCENARIOS
    sys.exit(base.main())
