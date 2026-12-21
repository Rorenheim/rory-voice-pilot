# Rory Voice Pilot

Voice control for a Linux gaming PC. By default everything runs on your machine: no cloud, no account. A cloud model is there if you want one.

You say "Hey Rory, turn the volume down and open my Steam downloads", and Rory does it. It works on the KDE desktop and in Steam's Game Mode (Gamescope), on a TV with a controller and no keyboard.

I wanted this for my own living-room PC. It's built around a few small local models, and it's meant to stay out of the way of the game you're playing.

The project is called Rory Voice Pilot, or Rory for short: that is the name you say. In the code and in file paths it is `voicepilot` or `voice-pilot`. It is a hobby project by Paul Kalaba (Rorenheim), not made or endorsed by Valve, NVIDIA, OpenAI, Anthropic or anyone else named here.

## What this is, and what it isn't

Rory is a framework first and an assistant second.

The assistant is what I use every day. But the parts under it are separate on purpose, so you can take one and build something else:

- a **capability registry**: every action is one small Python function with a name, a description, a permission class and an optional check that re-reads the real state afterwards
- a **voice pipeline**: wake word, push-to-talk, speech to text, speech out, interrupt handling
- a **planner and runner** made for small models: the model writes the steps once, code runs, retries and checks them
- a **local HTTP API** and one panel that opens in Decky, in Steam without Decky, or as an app of its own

If you want your own capabilities, your own wake word, a different front end or a different model, start with [Build on it](#build-on-it).

It is not a polished product, and it is not as good as the cloud agents. See [the comparison](#how-it-compares-to-noca-and-skydive). The honest benchmark numbers are in [docs/benchmarks.md](docs/benchmarks.md), and they're not great.

## What it can do

76 tools in 12 groups, plus your own. Short version:

- **Games:** launch and close, your library (last played, never played, biggest), game info (ProtonDB, how long to beat), in-game settings and key bindings, pause menus
- **Steam client:** pages, settings, downloads, friends, chat messages, install, verify files, launch options, Proton version, favorites and hidden games, update rules, achievements and playtime, store pages and prices, cloud saves, moving games between drives, non-Steam apps, controllers, invites, music
- **Desktop:** open, close, focus and minimize apps and windows, type, press keys, click what's on screen
- **Web and mail:** open sites, click and type on real page elements in its own Chrome profile, Gmail and Google Calendar (it drafts, and asks before it sends)
- **Audio:** volume, mute and output device for the PC or one app, Bluetooth, Discord voice
- **Display:** resolution, refresh rate, HDR, scaling, FPS limit, VRR, FSR / NIS / SGSR, night mode, screenshots
- **Notes, reminders, timers, memory:** it keeps a note on screen, or remembers a preference you teach it
- **System:** PC facts, Wi-Fi, switching between the desktop and Game Mode, sleep, restart, shut down (asks first)

The full list with permission classes is in [docs/tools.md](docs/tools.md). What people do most in Big Picture, and what of it Rory covers, is in [docs/big-picture.md](docs/big-picture.md).

Things it never does without asking you first: uninstall or move a game, restart or shut down, verify files, replace a cloud save, send a Steam message or an email. Spending money it refuses outright.

## How it works, in one picture

```
 wake word / button / panel / HTTP API
                    |
                    v
   record (Silero VAD finds the end of your sentence)
                    |
                    v
   speech to text (whisper.cpp, stays loaded)
                    |
                    v
   fast path: rules and learned commands (no model, under 0.1 s)
                    |  no match
                    v
   plan: one model call writes every step, held to a schema of the tools that are allowed now
                    |
                    v
   run: code does the steps, tries a hiccup again, checks the result
     it plans again only if a step failed, needs what an earlier one found, or was not asked for
                    |
                    v
   tools (76, over the raw Steam, Gamescope and desktop calls)
     Steam MCP · Gamescope MCP · kwin-mcp · PipeWire · Bluetooth · DevTools browser
     uinput / libei input · OCR · vision model for "click that"
                    |
                    v
   say what really happened (Piper) + a small progress pill on screen
```

More detail, including the memory rules that keep your FPS up, in [docs/architecture.md](docs/architecture.md).

## Requirements

**Hardware.** I have only run it on one PC: a Ryzen 7 7800X3D, a Radeon RX 7900 series card and 30 GB of RAM. That row is measured. The others are my estimate from the memory the models need, not something I tried.

| | Processor and RAM | Graphics card | What to expect |
|---|---|---|---|
| **With a cloud model** (estimate) | 4 cores, 8 GB | any | No language model on your PC. Speech to text still runs on the processor. What you ask goes to the provider you pick |
| **Smallest local setup** (estimate) | 6 cores, 16 GB | 6 GB, or none | `qwen3.5:4b` only. Without a graphics card, expect many seconds per request |
| **Recommended** (estimate) | 8 cores, 32 GB | 12 GB | `qwen3.5:4b` in a game, `qwen3.5:9b` on the desktop |
| **What I use** (measured) | Ryzen 7 7800X3D, 30 GB | RX 7900 series | 4B: about 4.3 GB of video memory, 0.7 s to plan and run a typical request. 9B: 1.4 s |

While a game runs, the language model moves to the processor by default, so the game keeps its video memory. That is why spare processor cores and RAM matter more than you might think. `python3 -m voicepilot.cli models recommend` picks models that fit your card. Any card that [Ollama supports](https://docs.ollama.com/gpu) should do.

**Software.**

- Linux with PipeWire. Tested only on Nobara (Fedora based), KDE Plasma on Wayland, and Steam Game Mode.
- Python 3. I develop on 3.14 and haven't tried older versions (the package asks for at least 3.12)
- [Ollama](https://ollama.com) running locally
- A C compiler and `libei` development files (only for Game Mode input)
- CMake and a C++ compiler, to build whisper.cpp
- System packages for the Python bindings below: PyGObject, pycairo, dbus-python

**Python packages:** [requirements.txt](requirements.txt). Optional packages for training your own agent model are at the bottom of that file.

**Things you download yourself.** I don't ship model files or other people's programs in this repo. See [THIRD_PARTY.md](THIRD_PARTY.md) for what each one is and under what license.

## Install

This is how I set it up. It has only been done on my machine, so expect to fix something.

```bash
git clone <this repo> ~/voice-pilot
cd ~/voice-pilot
pip install -e .          # or: pip install -r requirements.txt
```

With `pip install -e .` you also get the commands `rory` (same as `python3 -m voicepilot.cli`), `rory-service` and `rory-panel`.

**1. Speech to text (whisper.cpp)**

```bash
git clone https://github.com/ggml-org/whisper.cpp vendor/whisper.cpp
cmake -S vendor/whisper.cpp -B vendor/whisper.cpp/build -DCMAKE_BUILD_TYPE=Release
cmake --build vendor/whisper.cpp/build -j --config Release
sh vendor/whisper.cpp/models/download-ggml-model.sh small.en-q5_1
sh vendor/whisper.cpp/models/download-ggml-model.sh large-v3-turbo-q5_0
mkdir -p models
cp vendor/whisper.cpp/models/ggml-small.en-q5_1.bin vendor/whisper.cpp/models/ggml-large-v3-turbo-q5_0.bin models/
```

**2. Wake word and voice activity**

- Vosk model `vosk-model-small-en-us-0.15` from <https://alphacephei.com/vosk/models>, unzipped into `models/`
- Silero VAD `silero_vad.onnx` from <https://github.com/snakers4/silero-vad>, saved as `models/silero/silero_vad.onnx`

**3. Speech out (Piper)**

Piper's Linux release unpacked so that the binary is `models/piper/piper/piper`, and the voice `en_US-lessac-medium.onnx` (with its `.json`) in `models/piper/`. Both are from <https://github.com/rhasspy/piper>. Without them Rory just stays quiet and shows text.

**4. Language models**

```bash
ollama pull qwen3.5:4b      # intents, vision, agent while you game
ollama pull qwen3.5:9b      # agent on the desktop when no game runs
```

More on which model to pick in [docs/models.md](docs/models.md).

**5. Game Mode input (only if you use Gamescope)**

```bash
gcc -shared -fPIC voicepilot/control/vp_ei.c -o voicepilot/control/libvp_ei.so $(pkg-config --cflags --libs libei-1.0)
```

**6. Run it**

```bash
python3 -m voicepilot                      # in a terminal first, to see the log
cp systemd/voice-pilot.service ~/.config/systemd/user/
systemctl --user enable --now voice-pilot  # then as a service
```

The unit file expects the repo at `~/voice-pilot`. Change `WorkingDirectory` if yours is elsewhere.

**7. The panel**

There is one panel, and three ways to open it. Use the one you like:

- **In Steam, without Decky.** Nothing to install. While Rory runs, Steam's Quick Access menu has a "Rory" button; on a controller, press View there. It uses Steam's local debugging port (127.0.0.1:8080), the same way in that Decky uses, so Steam has to run with it open: `touch ~/.steam/steam/.cef-enable-remote-debugging`, then restart Steam. If Decky already shows Rory, this one stays away. A Steam update can break it; the app below doesn't depend on Steam.
- **As an app.** `python3 -m voicepilot.panel` opens a window (needs `pip install PySide6`). `python3 -m voicepilot.panel install` adds it to the app menu, and `python3 -m voicepilot.panel add-to-steam` to your Steam library, so it also opens in Game Mode.
- **In Decky.** Copy `decky-plugin/` to your Decky plugins folder (needs root) and restart Decky Loader. I don't distribute it through the Decky store.

**Try it without a microphone**

```bash
python3 -m voicepilot.cli route "open cuphead"   # which skill would handle it, runs nothing
python3 -m voicepilot.cli say "open cuphead"     # route and run
python3 -m voicepilot.cli stt some.wav           # speech to text only
tests/run.sh                                     # unit tests, a few seconds
python3 -m voicepilot.cli doctor                 # what works on this PC, and what to do about the rest
```

Config lives in `~/.config/voice-pilot/config.json`. Every setting and its default is in [voicepilot/core/config.py](voicepilot/core/config.py), with a comment on each.

## Models

Short version of [docs/models.md](docs/models.md):

| Job | Default | Notes |
|---|---|---|
| Intents, vision, agent (in game) | `qwen3.5:4b` | One model shared by all three, so it loads once. About 4.3 GB of VRAM. |
| Agent on the desktop (no game) | `qwen3.5:9b` | Bigger. Only used when no game runs and it fits in the free video memory. |
| Speech to text, fast | whisper.cpp `small.en` q5_1 | About 1 s per command on CPU. |
| Speech to text, accurate | whisper.cpp `large-v3-turbo` q5_0 | About 3 to 4 s per command on CPU. |
| Wake word | Vosk small English | Then Whisper confirms the phrase before Rory reacts. |
| Voice activity | Silero VAD | Decides when you stopped talking. |
| Speech out | Piper, `en_US-lessac-medium` | English only. |

Everything is English only right now.

**Cloud agent (optional).** If you'd rather not run the agent locally, you can point the main agent and the screenshot steps at Claude (with an Anthropic API key), at OpenAI (with an API key), or at your ChatGPT plan through the official Codex CLI. Quick commands stay on the local 4B model unless you send everything to the cloud, which also works without Ollama. Any other server with the OpenAI chat format works too (OpenRouter, LM Studio, vLLM). You can cap what it may spend per month and keep screenshots on your PC. Set it in the panel under Settings, or with `python -m voicepilot.cli cloud`. See [docs/models.md](docs/models.md#cloud-models).

## Performance, and the honest numbers

The short version: Rory is light on your game, quick, and good at the kinds of request it was built for. It is not a general agent.

- Models load only while a command runs, and unload after. While a game runs, inference moves to the CPU, capped to 6 threads, at lower priority. The service has a memory ceiling of 2 GB (hard limit 3 GB).
- On a simulated PC, with the 69 tools it had then, 42 requests that were kept out of development: `qwen3.5:4b` got **36 of 42 (86%)** and `qwen3.5:9b` **38 of 42 (90%)** the first time. After fixing the kinds of mistake they showed: 39 and 40. That second number is no longer unseen.
- Planning and running takes a median of 0.7 s (4B) or 1.5 s (9B) there. Speech to text and the real programs come on top.
- In the first run each model said four times it had done something it hadn't quite done, and once did something nobody asked for. After the fixes: three and two times, and never. Those are the numbers I care about most.
- The older end-to-end benchmark (47 of 128, 37%) measured the previous engine. I haven't repeated it with this one.

Since then the tool list grew to 76. A small run of 18 development tasks with the 4B model, half of them for the new tools, got 14 (78%) before fixes. I have not repeated the full sets, so the numbers above are not today's exact score.

Everything, with the method, the failure breakdown and how to rerun it, is in [docs/benchmarks.md](docs/benchmarks.md).

## How it compares to NOCA and Skydive

These are not the same kind of thing as Rory. I'm comparing because people will ask.

| | **Rory** | **NOCA** (NVIDIA) | **Skydive** (OpenAI) |
|---|---|---|---|
| What it is | Voice assistant and framework for a Linux gaming PC | Experimental research toolkit for secure computer-use agents | Voice computer-use agent inside the ChatGPT Mac app |
| License | Apache-2.0 (code), CC BY 4.0 (docs) | Apache-2.0 | Closed, subscription |
| Where it runs | Fully local by default. A cloud model is optional | Your machine or VMs. Models are any OpenAI-compatible endpoint, local or cloud | Cloud. Your screen video and microphone audio go to OpenAI |
| Voice | Yes: wake word, push-to-talk, spoken answers | Not mentioned in the docs I read | Yes, raw audio in |
| Platforms | Linux: KDE Wayland and Steam Game Mode | Linux, macOS Apple Silicon, Windows through WSL2. Visual control on Linux needs X11 | macOS only. Windows announced |
| How it sees and acts | Small tool calls first (Steam, PipeWire, DevTools), screenshots and vision only as a fallback | Screenshots plus accessibility trees (AT-SPI, UI Automation), browser and terminal controllers, usually inside a VM | A continuous live video of the whole desktop |
| Cost | Free. Your own hardware | Free. Needs model access | Included in ChatGPT Pro or Business Premium, counted against usage limits |
| Scope | Games, Steam, audio, display, web, mail, notes | General computer use | General computer use |
| Reliability | 86 to 90% on 42 unseen requests on a simulated PC, see above | Not benchmarked here. One recorded OSWorld task is published, which is not a result | OpenAI's own numbers: about 2 min per OSWorld task, down from 11 |

Where I'm worse, plainly: both of them are far more capable, more general and, in Skydive's case, far faster and more accurate than a 4B model on my GPU. If you want an agent that does arbitrary work on a computer, use one of them.

Where Rory is a different trade: it runs offline, nothing leaves the box, it fits next to a game, it works with a controller and no keyboard on the couch, and it knows Steam and Game Mode directly instead of looking at pixels. If you only care about that, it is a better fit.

Sources and dates for the comparison are in [docs/benchmarks.md](docs/benchmarks.md#what-the-comparison-is-based-on). I only read their public pages, I have not run NOCA or Skydive myself, and these things change fast.

## Build on it

You can add to Rory without touching its code, and an update won't break what you added:

| You want to | Where it lives | Guide |
|---|---|---|
| Add a tool of your own | one Python file in `~/.config/voice-pilot/tools/`, or a package | [Write a tool](docs/write-a-tool.md) |
| Connect a service (notes, home automation, anything with an MCP server) | one command, no code | [Connect a service](docs/connect-a-service.md) |
| Use another model or server | the settings | [Models](docs/models.md) |
| Drive Rory from your own app, button or overlay | the local HTTP API | [Use your own front end](docs/change-the-core.md#use-your-own-front-end) |
| Change Rory itself: a built-in tool, a game adapter, the wake word | a fork or a pull request | [Change the core](docs/change-the-core.md) |

All guides are listed in [docs/](docs/README.md).

## Layout

```
voicepilot/
  voice/          microphone, wake word, VAD, speech to text, speech out, interrupt
  router/         fast path: rules, learned commands, intent
  agent/          the planner and runner (steps.py), replies (say.py), approvals, verification, conversation
  capabilities/   the 76 tools the model is offered
  sdk.py          the public way to add tools
  cloud/          optional cloud models, spending limit
  panel/          the panel in Steam without Decky, and as an app
  integrations/   Steam MCP, Gamescope MCP, audio, Bluetooth, browser, display, controller layouts
  skills/         the older skill layer the capabilities call into
  control/        virtual input: uinput, libei
  perceive/       screenshots and OCR
  hud/            the progress pill
  api/            local HTTP API
  bench/          benchmarks
  train/          optional fine-tuning pipeline
decky-plugin/     Decky Loader front end
systemd/          user service
tests/            unit tests (no Steam, model or microphone needed)
examples/         a tool package to copy
docs/
```

## Safety

- The HTTP API listens on 127.0.0.1 only and wants a token that is made at startup.
- Tools and actions marked "asks" always wait for your yes. A decline ends the task.
- Spending money is refused before any planning happens.
- What Rory says it did is built from the tool results by code, not written by the model. This is not perfect, see the benchmark numbers.
- The panel in Steam goes only into Steam's own page (its origin is checked), and the page never gets the API token.
- Steam's debugging port is open to every program on this PC while it is on, not only to Rory. That is also how Decky works.
- A cloud model is off by default. When it is on, what you ask goes to that provider; screenshots only if you allow them.
- Debug mode keeps your voice recordings and transcripts on disk. It's off by default.
- The agent can click and type on your real desktop. Treat it like giving someone your keyboard.

## How this was made

**What is mine:** the idea, the design decisions, the testing on my own PC, and the code that ties the parts together: the planner and runner, the tool layer and its permissions, the Steam and Gamescope MCP servers, the voice flow, the panel and the benchmarks. Most of that code was written with Claude Code (Anthropic) under my direction. I'm saying so because it affects how much you should trust it, and because some places (like the Decky store) ask.

**What is not mine:** the speech, language and vision models, the programs that run them, Steam, Gamescope, Decky Loader, kwin-mcp, the MCP protocol and the libraries. Without them there would be no Rory. They are credited in [THIRD_PARTY.md](THIRD_PARTY.md).

**What is not new:** plan first and then run, tools with permissions, a wake word checked in two stages, constrained JSON output. These are known ideas. I put them together for one use, a Linux gaming PC with small local models, and measured how well that works.

## Contributing

Issues and pull requests are welcome, especially: other distros, other desktops, other languages, and better benchmarks. Run the tests and, if you touch the agent, the held-out benchmark with the same model before and after. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

- **Code:** [Apache License 2.0](LICENSE)
- **Documentation** (README and everything in `docs/`): [CC BY 4.0](LICENSES/CC-BY-4.0.txt)
- **Copyright** 2026 Paul Kalaba (Rorenheim), see [NOTICE](NOTICE)
- **Third-party software and models** keep their own licenses. They are listed, with thanks, in [THIRD_PARTY.md](THIRD_PARTY.md). The only one copied into this repo is Preact (MIT).

The software comes with no warranty. It controls your computer. You run it at your own risk.

## Thanks

Rory is mostly other people's work glued together. The full list is in [THIRD_PARTY.md](THIRD_PARTY.md). The big ones: whisper.cpp, Ollama and the Qwen team, Vosk, Silero, Piper, Valve's Gamescope and Steam Deck stack, Decky Loader, and the people behind kwin-mcp and the MCP SDK.
