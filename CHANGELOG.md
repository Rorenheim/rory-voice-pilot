# Changelog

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
