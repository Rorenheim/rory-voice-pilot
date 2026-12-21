"""Known guides for the concept-test games and the Discord/Telegram apps.

Unknown fields stay empty. These paths come from the games' own menus and public guides,
not from guessed button names.
"""

GAME_GUIDES = {
    "1422450": {
        "kind": "game",
        "pause": "esc",
        "menu_keys": ["esc", "p"],
        "screens": [
            {"name": "pause menu", "how": "Press Esc or P during a match, or hold Tab in the Hideout and click Menu",
             "items": ["Settings", "Resume"]},
            {"name": "settings", "how": "Pause menu, then Settings in the bottom-left",
             "items": ["Options", "Reticle Settings"]},
        ],
        "actions": [
            {"goal": "open settings", "where": "pause menu, Settings at the bottom-left",
             "control": "Settings", "steps": ["Press Esc", "Click Settings"]},
            {"goal": "continue", "where": "pause menu",
             "control": "Resume", "steps": ["Press Esc if the pause menu is closed", "Click Resume"]},
            {"goal": "pause", "where": "in a match",
             "control": "Esc", "steps": ["Press Esc"]},
        ],
        "sources": [
            "https://www.destructoid.com/how-to-change-your-crosshair-in-deadlock/",
            "https://www.reddit.com/r/DeadlockTheGame/comments/1n6vbid/cant_go_into_settings_help/",
        ],
    },
    "268910": {
        "kind": "game",
        "pause": "esc",
        "menu_keys": ["esc"],
        "screens": [
            {"name": "main menu", "how": "Shown after launch",
             "items": ["Start", "Options", "Exit"]},
            {"name": "options", "how": "Main menu Options, or pause then Options",
             "items": ["Audio", "Visual", "Controls"]},
            {"name": "pause menu", "how": "Press Esc or Start during play",
             "items": ["Options"]},
        ],
        "actions": [
            {"goal": "open settings", "where": "main menu Options, or pause menu Options",
             "control": "Options", "steps": ["From the main menu click Options", "Or press Esc, then Options"]},
            {"goal": "continue", "where": "main menu Start, then the saved slot",
             "control": "Start", "steps": ["Click Start", "Choose the existing save to continue"]},
            {"goal": "pause", "where": "during play",
             "control": "Esc", "steps": ["Press Esc"]},
        ],
        "sources": [
            "https://steamcommunity.com/sharedfiles/filedetails/?id=1310872602",
            "https://www.ludo.guide/guide/cuphead/getting-started-controls/getting-started/saving-loading-your-game",
        ],
    },
    "1086940": {
        "kind": "game",
        "pause": "esc",
        "menu_keys": ["esc", "i"],
        "screens": [
            {"name": "pause menu", "how": "Press Esc during play",
             "items": ["Continue", "Options", "Save", "Load"]},
            {"name": "options", "how": "Pause or main menu, then Options",
             "items": ["Gameplay", "Keybinds", "Video", "Audio", "Interface", "Accessibility"]},
            {"name": "inventory", "how": "Press I", "items": ["Inventory"]},
        ],
        "actions": [
            {"goal": "open settings", "where": "pause menu Options",
             "control": "Options", "steps": ["Press Esc", "Click Options"]},
            {"goal": "continue", "where": "pause menu Continue, or main menu Load/Continue",
             "control": "Continue", "steps": ["Press Esc if paused", "Click Continue"]},
            {"goal": "open inventory", "where": "in play",
             "control": "I", "steps": ["Press I"]},
        ],
        "sources": [
            "https://bg3.wiki/wiki/Options",
            "https://baldursgate3.wiki.fextralife.com/Controls",
        ],
    },
    "2868840": {
        "kind": "game",
        "pause": "esc",
        "menu_keys": ["esc"],
        "screens": [
            {"name": "title screen", "how": "Shown after launch",
             "items": ["Continue", "Settings"]},
            {"name": "pause menu", "how": "Press Esc or the gear in the top-right during a run",
             "items": ["Settings", "Save and Quit", "Resume"]},
        ],
        "actions": [
            {"goal": "open settings", "where": "title screen Settings, or pause menu Settings",
             "control": "Settings", "steps": ["Press Esc during a run", "Click Settings"]},
            {"goal": "continue", "where": "title screen Continue",
             "control": "Continue", "steps": ["On the title screen click Continue"]},
            {"goal": "pause", "where": "during a run",
             "control": "Esc", "steps": ["Press Esc"]},
        ],
        "sources": [
            "https://syoyougame.jp/slaythespire2/2880603489",
            "https://volx.jp/slay-the-spire-2-osusume-settings/",
        ],
    },
}

APP_PACKS = [
    {
        "id": "discord",
        "name": "Discord",
        "kind": "app",
        "app": "Discord",
        "notes": "Use the official Discord app. Do not use Legcord.",
        "actions": [
            {"goal": "join voice", "where": "Discord voice channel list",
             "control": "voice channel", "steps": ["Open Discord", "Find the named voice room", "Join it"]},
            {"goal": "leave voice", "where": "current Discord call",
             "control": "Disconnect", "steps": ["Open Discord", "Disconnect from the current voice room"]},
            {"goal": "mute", "where": "Discord user controls at the bottom-left",
             "control": "Mute", "steps": ["Open Discord", "Click Mute"]},
            {"goal": "unmute", "where": "Discord user controls at the bottom-left",
             "control": "Unmute", "steps": ["Open Discord", "Click Unmute"]},
            {"goal": "deafen", "where": "Discord user controls at the bottom-left",
             "control": "Deafen", "steps": ["Open Discord", "Click Deafen"]},
        ],
    },
    {
        "id": "telegram",
        "name": "Telegram",
        "kind": "app",
        "app": "Telegram",
        "notes": "Draft a message first. Send only after the user confirms.",
        "actions": [
            {"goal": "draft message", "where": "Telegram chat search at the top of the left column",
             "control": "Search", "steps": ["Open Telegram", "Search for the contact", "Type the message",
                                            "Wait for send confirmation"]},
            {"goal": "send message", "where": "open Telegram chat",
             "control": "Send", "steps": ["Only after the user says send it", "Confirm the drafted message"]},
        ],
    },
]
