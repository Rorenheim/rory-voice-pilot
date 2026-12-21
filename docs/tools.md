# Tools Rory can use

These are the 59 tools the agent model is offered. Each one belongs to a group, and the model first picks 1 to 3 groups for the request, so it only sees a handful of tools at a time.

Permission classes:

- **read**: only looks. Always allowed.
- **reversible**: changes something you can change back. Allowed.
- **asks first**: restarts, deletes, sends, account or system changes. Rory asks out loud and waits for a yes every time.

Some tools only work in one session type (KDE desktop or Gamescope Game Mode). If a tool can't work where you are, it says so and Rory tells you why.

Generated from the tool registry (`voicepilot/capabilities/`). If this list and the code disagree, the code is right.


## apps

| Tool | Permission | What it does |
|---|---|---|
| `app_close` | reversible | Close a desktop app's window (not a game: use game_close). |
| `app_open` | reversible | Start a desktop app that is not a game (browser, Discord, file manager, ...). |
| `window_focus` | reversible | Bring an open app or window to the front. |
| `window_minimize` | reversible | Minimize one window, or all of them (name = "all"). |
| `windows` | read | The open windows or apps, and which one is focused. |

## assistant

| Tool | Permission | What it does |
|---|---|---|
| `assistant_help` | read | Answers “what can you do?” / “what can you do with X?”: what Rory supports on this machine, with example phrases |
| `assistant_what_happened` | read | What Rory itself did recently in this conversation: each request, the actions it took (tools and arguments) and what it replied |
| `memory_save_preference` | asks first | Remember a preference the user just stated, in their own words: scope = the game or area it applies to, key = what it is about, value = what they want |
| `memory_search` | read | Look up what the assistant remembers about a topic. |

## audio

| Tool | Permission | What it does |
|---|---|---|
| `audio_mute` | reversible | Mute or unmute: app = one app, empty = the PC's output. |
| `audio_output` | reversible | Switch the sound to another output device (TV/HDMI, speakers, headset, Bluetooth headphones). |
| `audio_state` | read | Sound devices, the default output, volumes and which apps are playing. |
| `audio_volume` | reversible | Set or change the volume: percent (0-100) or change = up / down; app = one app only (empty = the whole PC). |
| `bluetooth` | reversible | Bluetooth: list devices, connect or disconnect one. |

## display

| Tool | Permission | What it does |
|---|---|---|
| `display_set` | reversible | Change the screen: resolution ('1080p', '4k', '2560x1440'), refresh (Hz), hdr (on/off), scale (desktop only). |
| `display_state` | read | The screen's current resolution, refresh rate, HDR and scale. |
| `display_tune` | reversible | Game Mode picture options: fps_limit (0 = none), vrr, night_mode (0-100), brightness (%), low_latency, tearing, scaling (fsr, nis, linear, nearest, pixel). |

## games

| Tool | Permission | What it does |
|---|---|---|
| `game_close` | reversible | Quit a running game (game = "" for the one running now). |
| `game_controls` | read | The running game's controller layout from Steam Input: what each button, stick, pad, trigger and grip does (for 'how do I open the map?' or before navigating a game menu) |
| `game_info` | read | Facts about a game: will it run (ProtonDB), how long to beat, patch notes, status. |
| `game_launch` | reversible | Start an installed game. |
| `game_menu` | reversible | Open or leave the running game's own menu with the keys its controller layout uses (not Steam's) |
| `game_rebind` | reversible | Change a key or button binding in a game |
| `game_setting` | reversible | Change a setting inside a game (graphics, resolution, in-game audio, fps...). |

## mail

| Tool | Permission | What it does |
|---|---|---|
| `calendar_create` | asks first | Fill in a new Google Calendar event (title, start as said: 'tomorrow at 3', duration in minutes, guests' emails, details) and save it. |
| `calendar_open` | read | Open Google Calendar in the browser on a view: day, week, month or agenda |
| `mail_draft` | reversible | Start an email with recipient, subject and body filled in (not sent). |
| `mail_open` | read | Open Gmail in Rory's browser: the inbox, or a search (query) |
| `mail_send` | asks first | Send the email open in Gmail's compose window. |

## notes

| Tool | Permission | What it does |
|---|---|---|
| `note` | reversible | Notes: create (title, text), append (title, text), show on screen (title), hide, list (query in text), delete (title). |
| `reminder` | reversible | Reminders and timers: set (text, when as said), list, cancel (text = words in it). |

## screen

| Tool | Permission | What it does |
|---|---|---|
| `screen_task` | reversible | Work out a task on screen by looking and using mouse and keyboard, step by step |
| `ui_click` | read | Click something on screen with the mouse: a button, link, banner option, close button, menu item or field |
| `ui_key` | read | Press keys on whatever has focus: 'enter', 'esc', 'tab', 'ctrl+l', 'down x3' |
| `ui_look` | read | Look at the screen now: the focused window and the visible text elements, each with a number and its position (x, y from 0 to 1000) |
| `ui_scroll` | read | Scroll the focused window |
| `ui_type` | read | Type text into a field on screen |

## steam

| Tool | Permission | What it does |
|---|---|---|
| `steam_download` | reversible | Downloads and updates: list, pause, resume, queue or remove one game's. |
| `steam_friends` | read | The user's Steam friends and what they're playing. |
| `steam_install` | asks first | Open Steam's install dialog for a game the user owns. |
| `steam_launch_options` | reversible | Set a game's launch options ('' clears them). |
| `steam_message` | asks first | Send a Steam chat message to a friend. |
| `steam_music` | reversible | Steam music: play or pause, next or previous track. |
| `steam_page` | read | Open a Steam client page: library, store, downloads, friends (the friends list), profile, news, screenshots, settings (tab = a settings tab), or a game's page (game, section = page, properties, controller, achievements, ...). |
| `steam_setting` | reversible | Change one of Steam's own settings, in words ('turn on Reduce Motion'). |
| `steam_state` | read | Steam's state: mode (desktop or Big Picture), online, which page is open. |
| `steam_uninstall` | asks first | Uninstall a game. |
| `steam_verify` | asks first | Verify a game's files (repairs broken ones). |

## system

| Tool | Permission | What it does |
|---|---|---|
| `power` | asks first | Restart or shut down the PC. |
| `system_info` | read | Facts about this PC: hardware, OS, drivers, uptime. |

## typing

| Tool | Permission | What it does |
|---|---|---|
| `game_chat` | reversible | Say something in the running game's text chat: opens chat with the game's chat key, types the text and presses Enter |
| `press_keys` | reversible | Press keys in order: 'enter', 'esc', 'tab', 'ctrl+l', ... |
| `type_text` | reversible | Type text where the focus is now; submit = press Enter after. |

## web

| Tool | Permission | What it does |
|---|---|---|
| `search_web` | reversible | Search the web for something; returns the results page's text and links. |
| `web_click` | reversible | Click a button or link on the web page: target = its text or its #id from web_look |
| `web_look` | read | The web page open in Rory's browser: its buttons, links and fields as #ids (overlays such as cookie banners and dialogs first), plus its text. |
| `web_open` | reversible | Open a website by name or address in Rory's browser |
| `web_read` | read | Read the text of the web page open in Rory's browser (articles, results, mail lists). |
| `web_type` | reversible | Type into a field on the web page: field = its label or #id (empty = the focused one); submit = press Enter after. |

## Below the 59

Behind these sit 244 registered tools (Steam client 69, KDE desktop 43, Gamescope 36, audio 19, and so on). Rory's model never sees most of them directly. The 59 above call into them. They are the building blocks if you want to write a new capability, see [extending.md](extending.md).
