# Changelog

## 7.2.1 (2026-12-23)

- "What time is it" and "what day is it" work: Rory now knows the local date and time
- "What notes do I have" reads your notes out and shows the list on screen. "Show me my ... note" puts that note on screen until you hide it, also when an app is in front
- Notes are found by words in their text too, not only by their title
- "Open my friends list and click on ..." works with the local model
- A question such as "is VRR on?" no longer changes the setting it asks about
- "Turn off vsync in the game" changes the game's own setting instead of variable refresh rate
- "Show me my screenshots" opens Steam's media page
- "Show me my downloads" opens the downloads page, "find ... in my library" opens that game, and "turn on the performance overlay" works
- When the words name a Steam page or setting outright, Rory follows them: "never dim the display", "set sleep to 2 hours and the dimming to 15 minutes", "go to the library, then settings, then library settings", "check Audio, then go back to Display"
- Two settings in one sentence are both changed, such as "pick the Hades startup movie and use it as the wake movie"
- "Set ... to on" no longer turns off a Steam switch that was already on
- "Stop forcing composition" no longer changes night mode, and "take me back to the game" brings the running game to the front instead of starting it again
- "Show me my notifications" opens them, and "open the controller layout for ..." opens that game's layout, also when it isn't running
- Steam settings are matched more exactly by their full name, and Rory no longer reports success for a setting that did not change

**Known limits**

- Vague requests still often go wrong; nothing in this release changes that
- Rare wordings of Steam settings can still fail
- The two progress pill tests named under 7.0.0 still fail on PCs with the desktop packages installed

## 7.2.0 (2026-12-22)

- "Take a screenshot" in Game Mode takes one the way Steam does: it lands in Steam's own screenshots, under the game or app on screen. On the desktop it still saves a file in Pictures
- In Game Mode, Rory presses Steam's own controls by name, also in the Quick Access menu and the Steam menu. A click takes about 0.2 seconds instead of 4 and no longer depends on screen coordinates
- Mouse clicks land where they should on 4K screens. Before, they landed at half the distance from the top left corner
- "Open my friends list" opens it in the Quick Access menu, and "open my friend ..." opens that friend. Messages still need your yes
- Rory never presses A on the gamepad in Steam unless the highlighted control is the one you named. Before, this could open another app
- "Opened" is said only after looking again. A menu that merely closed no longer counts as success
- "No, you still didn't click on it" repeats the task instead of searching the web for the complaint
- With an app in front, requests about Steam, windows and screenshots are no longer looked for inside that app. "Minimize ..." in Game Mode brings Steam back

**Known limits**

- Vague requests still often go wrong; nothing in this release changes that
- A few wordings for Steam settings still end in the wrong place, such as "never dim the display" or "shuffle the startup movies"
- The two progress pill tests named under 7.0.0 still fail on PCs with the desktop packages installed

## 7.1.0 (2026-12-22)

- Rory has a new, more natural voice: Kokoro-82M, an open-source model (Apache-2.0) that runs on the CPU
- Choose between nine American and British voices in the panel under Settings, Voice, and hear a sample
- Longer answers start sooner, because each sentence is spoken while the next one is being made
- Piper stays as the fallback and as a lighter choice. If you built Rory before, run `./build.sh` again to get the new voices (about 330 MB)
- After a spoken command Rory keeps listening for ten seconds, so the next one needs no "Hey Rory". Talk that isn't meant for Rory is ignored (Settings, Voice, "Keep listening after a command")
- A spoken yes or no now reaches the question it answers, and the exchange ends at once
- One typing tool that finds the text field by itself: in Steam, in web pages and in apps. It presses Enter only for a search and never types into a password field
- `scripts/chrome_accessibility.sh` lets Chrome tell Rory which text fields a page has. Restart Chrome afterwards
- "Done" needs proof: a part of a request that nothing shows as done is tried again, or Rory says so
- A change that timed out is never sent twice
- A click is checked right before it happens if the screen may have changed while the model was thinking
- Python no longer crashes when the desktop's accessibility service can't be reached. Rory goes on without it, and `rory doctor` says so
- The wake word is recognised in more of the ways speech recognition spells it

**Known limits**

- Vague or ambiguous requests still often go wrong. On the same 24 simulated requests as before, 13 passed with the local model and 16 with a cloud model, and Rory claimed success wrongly in 5 and 4 of them
- Typing was tested on test pages and a simulated PC, not yet on live websites or in Game Mode
- The two progress pill tests named under 7.0.0 still fail on PCs with the desktop packages installed

## 7.0.0 (2026-12-22)

First public release.

**What Rory does**

- Takes spoken or typed requests and carries them out in Steam, Game Mode (Gamescope), games and the KDE desktop
- Runs on your own PC with a small language model (`qwen3.5:4b`, about 4 GB of graphics memory). A cloud model is optional and off by default
- Handles several steps in one request, and asks when something it needs is missing
- Asks first before it shuts down, restarts or suspends the PC
- Operates apps it has no tools for: it lists the switches, sliders and buttons it can see, sets them and checks them
- Learns a task from watching you do it once, shows the steps, and never records what is typed into a password field it recognises
- Has its panel in Steam's Quick Access menu, as an app of its own, or in Decky

**New for building it yourself**

- `./build.sh` builds everything into the folder: Python packages, whisper.cpp, speech models and the Game Mode helper

**Known limits**

- Vague or ambiguous requests often go wrong, and Rory can say something worked when it didn't. In the last simulated check, 13 of 24 requests passed with the local model and 17 of 24 with a cloud model. Most of the 24 were picked because they had failed before
- Speech recognition is set up for English
- Developed on one PC (Nobara, KDE Plasma on Wayland, AMD graphics). Other setups are untested
- Two tests in `tests/test_wake_pill_gamescope.py` fail on PCs with the desktop packages installed. They describe a change to the progress pill that isn't part of this release
- A password field that an app doesn't mark as one can't be recognised, so don't type passwords while recording
