# Tools Rory can use

Written from the code by `rory tools > docs/tools.md`. Don't edit it by hand.

These are the 86 tools the model is offered, in 12 groups. For each request, code narrows them to the ones that can matter and
that work in the current session, and the model plans with those.

- **looks**: changes nothing.
- **changes**: runs straight away; you can change it back.
- **asks**: Rory asks and waits for your yes, every time.

A tool with several actions can have more than one: "changes; asks for: remove" runs most actions and asks before removing.
Your own tools appear under "plugins" on your PC ([write-a-tool.md](write-a-tool.md)).


## apps

| Tool | Permission | What it does |
|---|---|---|
| `app_close` | changes | Close a desktop app's window (not a game: use game_close). |
| `app_open` | changes | Start a desktop app that is not a game (browser, Discord, file manager, ...). |
| `discord` | changes | Discord voice: join a voice room, leave it, mute or unmute the microphone, deafen or undeafen. |
| `message_draft` | changes | Write a Telegram or Discord message to someone. It is only drafted: the user says 'send it' afterwards. (Steam friends: use steam_message.) |
| `window_focus` | changes | Bring an open app or window to the front (a page inside Steam: use steam_page). |
| `window_minimize` | changes | Minimize one window, or all of them (name = "all"). |
| `windows` | looks | The open windows or apps, and which one is focused. |

## games

| Tool | Permission | What it does |
|---|---|---|
| `game_close` | changes | Quit, exit or close a running game (game empty = the one running now). |
| `game_controls` | looks | The running game's controller layout from Steam Input: what each button, stick, pad, trigger and grip does (for 'how do I open the map?' or before navigating a game menu). game = name or app id, empty = the running game. |
| `game_details` | looks | Facts Steam has about one of the user's games: which Proton version it uses, size on disk, install folder, launch options, cloud saves, whether it is running. |
| `game_info` | looks | Facts about a game: will it run (ProtonDB), how long to beat, patch notes, status. |
| `game_launch` | changes | Start an installed game. |
| `game_menu` | changes | Open or leave the running game's own menu with the keys its controller layout uses (not Steam's). action = open (the pause/main menu), back (one level up) or close. Looks at the screen afterwards and reports whether it changed. Menus only: it never presses gameplay buttons. |
| `game_profile` | changes; only looks for: list | Settings one game always gets while it runs: fps_limit (Game Mode), hdr, output (sound device). Set when it starts, put back when it ends. No game = the running one. (What is set right now: display_state.) |
| `game_progress` | looks | The user's own progress in a game: hours played, last played, achievements. |
| `game_rebind` | changes | Change a key or button binding in a game. goal = e.g. 'bind jump to B'. |
| `game_setting` | changes | Change a setting inside a game (graphics, vsync, resolution, in-game audio, fps...). |
| `games_list` | looks | The user's games by name: which = installed, recent (last played), unplayed, biggest (by disk space), running, all (the whole library), or suggest = up to three to play now, with the reason ('what should I play'); max_hours = only games that can be finished in that time. |

## steam

| Tool | Permission | What it does |
|---|---|---|
| `controller` | changes; only looks for: list | The gamepad: list = which are connected and their battery, turn_off, identify (it rumbles). It presses nothing: 'pick X with the gamepad' is about X. |
| `game_library` | changes | Where a game sits in the Steam library: favorite, unfavorite, hide, unhide; or when Steam updates it: update_always, update_on_launch (only when the game is started), update_first (before others). |
| `steam_add_app` | changes | Add an installed Linux app (not a Steam game) to the Steam library. |
| `steam_back` | looks | Go back to the page Steam showed before, or close the menu that is open ("close this menu"). |
| `steam_client` | changes | The Steam client itself: go offline or online, check for client updates, restart Steam, open or leave Big Picture. |
| `steam_cloud` | changes; only looks for: status; asks for: keep_local, keep_cloud | Steam Cloud saves of a game: status, retry a failed sync, or settle a conflict by keeping this PC's saves (keep_local) or the cloud's (keep_cloud). |
| `steam_collection` | changes; only looks for: list; asks for: delete | The collections in the Steam library: list them, add a game to one or remove it, create or delete one. (Opening one: steam_library_view.) |
| `steam_download` | changes; only looks for: list | Downloads and updates: list, pause, resume, queue, sooner or later (its place in the queue), remove. game = only that game's; empty = all of them. |
| `steam_friend` | looks | Open one friend in Steam by name ("open my friend X", "open the chat with X"). Writes nothing. |
| `steam_friends` | looks | Say which Steam friends are online and what they play. It shows nothing: to open or show the friends list, steam_page friends. |
| `steam_install` | asks | Open Steam's install dialog for a game the user owns. |
| `steam_invite` | asks | Invite a Steam friend to the running game. |
| `steam_launch_options` | changes | Set a game's launch options ('' clears them). |
| `steam_library_view` | looks | Show part of the library (screenshots and recordings: steam_page media): show = all games, installed, favorites, collections, great on deck, non-steam, or the name of a collection. |
| `steam_message` | asks | Send a Steam chat message to a friend. |
| `steam_notifications` | looks | What the notifications in Steam say. |
| `steam_page` | looks | Open a page of Steam. For settings: tab = one of the settings tabs, submenu = a page on that tab, by name. media = the user's screenshots and recordings. For a game's own page in Steam: game, section. |
| `steam_proton` | changes | Choose the Proton version (compatibility tool) a game runs with, e.g. 'Proton Experimental' or 'GE-Proton'. version 'default' = Steam's choice. (Which one it uses now: game_details.) |
| `steam_search` | looks | Search Steam for games by words: in the library or in the store. |
| `steam_setting` | changes | Change one of Steam's own settings, in words: startup movie, Reduce Motion, UI sounds, screensaver, sleep time, download limits, notifications, controller rumble, game recording, language... It opens the right page itself. (Volume: audio_volume. HDR, night mode, fps limit: display_tune.) |
| `steam_setting_value` | looks | Tell what one of Steam's own settings is set to: setting = its name or what it is about. |
| `steam_side_menu` | looks | Open a menu at the side of the TV: quick_access (the ... menu, with a tab) or steam (the Steam menu). |
| `steam_state` | looks | Only about the Steam client, not the internet: mode (desktop or Big Picture), online, which page is open. |
| `steam_storage` | changes; only looks for: list; asks for: move | Steam library folders: list them with free space, or move a game to another folder or drive (folder = its number, or part of its path). |
| `steam_store` | looks | Open a game's page in the Steam store and tell its price. It never buys. A game's own page in the library: steam_page game. |
| `steam_uninstall` | asks | Uninstall a game. |
| `steam_verify` | asks | Verify a game's files (repairs broken ones). |

## screen

| Tool | Permission | What it does |
|---|---|---|
| `screen_task` | changes | Work out a task on screen by looking and using mouse and keyboard, step by step. Use when no other tool fits. |
| `ui_click` | looks | Click something on screen with the mouse: a button, link, banner option, close button, menu item or field. target = its visible text, such as a button's label, or a short description for an icon ('the X in the top right of the popup'). expect = text that should appear after the click, if you know it. It looks again afterwards and reports whether the screen changed; if nothing changed it tries the next match. |
| `ui_look` | looks | Take a screenshot and look at it: what is on the screen now, what it says, or whether something is visible. question = what to find out, in words. Also returns the focused window and the names of the visible elements, as ui_click takes them. |
| `ui_scroll` | looks | Scroll the focused window. direction = up or down; amount = notches (default 5). |

## typing

| Tool | Permission | What it does |
|---|---|---|
| `game_chat` | changes | Say something in the running game's text chat: opens chat with the game's chat key, types the text and presses Enter. key = the key that opens chat (Enter, Y, T, ...) only when the user just told you; Rory remembers it per game. team=true for team chat when the game has a separate key. |
| `press_keys` | changes | Press the keys the user names, in order: 'enter', 'esc', 'tab', 'ctrl+s', 'down x3'. Not for changing or clearing text. |
| `type_text` | changes | Finds the text field on the page or app in front (search box, comment box, form, chat) and types the user's words into it: one step, it finds the field by itself. "type / write / put in X" and "add X at the end" = type; "make it say X" = replace; clear or "empty the search" = clear; delete_word = the last word goes. submit = press Enter after, only when the user says so or wants to search with it. field = a field's name, only when the user says one. |

## web

| Tool | Permission | What it does |
|---|---|---|
| `search_web` | changes | Search for something in the browser ("google X", "look up X", "search for X on YouTube"). where = here (the site that is open now, in its own search field), the name of the site the user said (YouTube, Amazon, ...; it is opened when needed), or web (the whole internet). |
| `web_click` | changes | Click a button or link on the web page: target = its visible text. Reports whether the page changed. |
| `web_look` | looks | What the browser page shows now: its buttons, links, fields and text, by name (popups and cookie banners included). |
| `web_open` | changes | Only open a website, by its name or address, when the user names one. To look something up there: search_web. |
| `web_read` | looks | Read the text of the web page open in the browser (articles, results, mail lists). |

## mail

| Tool | Permission | What it does |
|---|---|---|
| `calendar_create` | asks | Fill in a new Google Calendar event (title, start as said: 'tomorrow at 3', duration in minutes, guests' emails, details) and save it. |
| `calendar_open` | looks | Open Google Calendar in the browser on a view: day, week, month or agenda. Returns the text on screen (the events) so you can read them to the user. |
| `mail_draft` | changes | Start an email with recipient, subject and body filled in (not sent). |
| `mail_open` | looks | Open Gmail in the browser: the inbox, or a search (query). Returns what it shows. |
| `mail_send` | asks | Send the email open in Gmail's compose window. |

## notes

| Tool | Permission | What it does |
|---|---|---|
| `note` | changes; only looks for: list, show; asks for: delete | Notes: create (title, text), append (title, text), show on screen (title; empty = the newest, "all" = the list), hide (take it off the screen), list (tells which there are; query in text), delete (title). |
| `reminder` | changes; only looks for: list | Reminders and timers, only for "remind me", "wake me" or a timer ("take a note" is note): set (text, when as said), list, cancel (text = words in it). |

## audio

| Tool | Permission | What it does |
|---|---|---|
| `audio_mute` | changes | Mute or unmute: app = one app, empty = the PC's output. |
| `audio_output` | changes | Switch the sound to another output device (TV/HDMI, speakers, headset, Bluetooth headphones). app = the app or game whose sound it is, when one is named; empty = all sound. |
| `audio_state` | looks | Sound devices, the default output, volumes, what is muted and which apps are playing. First step for "why is there no sound" or "I can't hear anything"; not the screen. |
| `audio_volume` | changes | Set or change the volume: percent = the level to end at (0-100, 'to 30'), or change = up / down, by = how much ('by 10'); app = one app only (empty = the whole PC). |
| `bluetooth` | changes; only looks for: list, battery, scan; asks for: pair | Bluetooth: list devices, connect or disconnect one, battery level, scan = find new devices, pair = add a new one by name. |
| `media` | changes; only looks for: playing | Music or video that is playing in any player (Spotify, browser, VLC, Steam music): play, pause, next, previous, seek (seconds, negative = back), louder, quieter, or playing = what is on now. player = only that one. |

## display

| Tool | Permission | What it does |
|---|---|---|
| `display_option` | changes; only looks for: list | Gamescope's own technical options by name, for what display_tune doesn't have: list them, or set one ("the gamescope option X"). |
| `display_set` | changes | Change the screen: resolution ('1080p', '4k', '2560x1440'), refresh (Hz), hdr (turn HDR on or off), scale (desktop only). |
| `display_state` | looks | What the screen is set to right now ("is VRR on", "is there an fps limit"): about = picture (resolution, refresh rate, HDR, VRR, FPS limit, night mode and every other picture option), modes (what the screen can do), hdr (brightness and support), performance (fps), effects (ReShade), app (what is in front). |
| `display_tune` | changes | Picture options: hdr (on/off), and in Game Mode fps_limit (0 = none), vrr (variable refresh rate; a game's vsync is game_setting), night_mode (0-100), brightness (%), low_latency, tearing, scaling (fsr, nis, sgsr, linear, nearest, pixel), sharpness (0-20, 0 = sharpest), vibrance (0-100), underscan (0-50, when a TV cuts off the edges), fake_hdr (on/off: HDR look for SDR games), sdr_brightness (nits, in HDR), blur, composite (on = force composition, off = stop forcing it), reshade (an effect's name or off), overlay (performance overlay: 0 = hidden, to 4 = everything). |
| `screenshot` | changes | Take a screenshot: in Game Mode Steam's own, on the desktop a file in Pictures. |

## system

| Tool | Permission | What it does |
|---|---|---|
| `network` | changes; only looks for: status; asks for: connect, wifi_on, wifi_off | The PC's internet and Wi-Fi: status (am I online? which network?), connect to a known network, wifi_on, wifi_off. |
| `performance` | looks | Why the PC or a game is slow, stutters or is hot: checks load, temperatures, memory and busy programs and names the likely cause. |
| `power` | changes; only looks for: status, gpu_limit; asks for: sleep, restart, shutdown, set_gpu_limit | Put the PC to sleep, restart it or shut it down. when = later, as said ('in 30 minutes', 'at 11 pm', 'downloads finished'); empty = now. status = is a sleep timer set, cancel_timer = call it off. gpu_limit = read the graphics card's power limit, set_gpu_limit = change it (watts). |
| `session_mode` | asks | Switch the PC to Game Mode or to the desktop (closes all apps). |
| `system_info` | looks | Facts about this PC: free disk space, memory, uptime, hardware, OS, drivers. |

## assistant

| Tool | Permission | What it does |
|---|---|---|
| `assistant_help` | looks | Answers “what can you do?” / “what can you do with X?”: what Rory supports on this machine, with example phrases. topic = a game or area, or empty. |
| `assistant_what_happened` | looks | What Rory itself did recently in this conversation: each request, the actions it took (tools and arguments) and what it replied. Use it to answer questions about Rory's own behaviour ("why did you…", "what did you just do"); explain from these facts only. |
| `memory_save_preference` | asks | Remember a preference the user just stated, in their own words: scope = the game or area it applies to, key = what it is about, value = what they want. Use only what the user said in this request. |
| `memory_search` | looks | Look up what the assistant remembers about a topic. |
| `scene` | changes; only looks for: list | Scenes: several settings under one name. run = do it, list, delete, save (steps = what it should do in words; empty = what the last request did). |
| `undo` | changes | Undo what the last request changed: put the old volume, sound output, display setting or text back. Only when the user says undo, revert or put it back. |
