# Rory

Voice control for a Linux gaming PC. Everything runs on your machine. No cloud, no account.

You say "Hey Rory, turn the volume down and open my Steam downloads", and Rory does it. It works on the KDE desktop and in Steam's Game Mode (Gamescope), on a TV with a controller and no keyboard.

I wanted this for my own living-room PC. It's built around a few small local models, and it's meant to stay out of the way of the game you're playing.

The repo is called `voice-pilot`. The assistant is called Rory.

## What this is, and what it isn't

Rory is a framework first and an assistant second.

The assistant is what I use every day. But the parts under it are separate on purpose, so you can take one and build something else:

- a **capability registry**: every action is one small Python function with a name, a description, a permission class and an optional check that re-reads the real state afterwards
- a **voice pipeline**: wake word, push-to-talk, speech to text, speech out, interrupt handling
- an **agent loop** that picks one tool at a time, looks at the result and the screen, and decides the next move
- a **local HTTP API** and a Decky plugin that is just one client of it

If you want your own capabilities, your own wake word, a different front end or a different model, start with [docs/extending.md](docs/extending.md).

It is not a polished product, and it is not as good as the cloud agents. See [the comparison](#how-it-compares-to-noca-and-skydive). The honest benchmark numbers are in [docs/benchmarks.md](docs/benchmarks.md), and they're not great.

## What it can do

59 tools in 12 groups. Short version:

- **Games:** launch and close, game info (ProtonDB, how long to beat), in-game settings and key bindings, pause menus
- **Steam client:** pages, settings, downloads, friends, chat messages, install, verify files, launch options, music
- **Desktop:** open, close, focus and minimize apps and windows, type, press keys, click what's on screen
- **Web and mail:** open sites, click and type on real page elements in its own Chrome profile, Gmail and Google Calendar (it drafts, and asks before it sends)
- **Audio:** volume, mute, output device, per-app volume, Bluetooth
- **Display:** resolution, refresh rate, HDR, scaling, FPS limit, VRR, night mode
- **Notes, reminders, timers, memory:** it keeps a note on screen, or remembers a preference you teach it
- **System:** PC facts, restart, shut down (asks first)

The full list with permission classes is in [docs/tools.md](docs/tools.md).

Things it never does without asking you first: uninstall, restart or shut down, verify files, send a Steam message or an email. Spending money it refuses outright.

## How it works, in one picture

```
 wake word / button / Decky panel / HTTP API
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
   agent loop (local LLM through Ollama)
     1. pick 1-3 tool groups, write a checklist if you chained things
     2. look at a small snapshot: focus, windows, Steam page, running game, audio
     3. do exactly one move: call a tool, mark an item done, ask you, or finish
     4. read the real result, check the screen changed, go to 2
                    |
                    v
   tools (59 capabilities, over 244 registered tools)
     Steam MCP · Gamescope MCP · kwin-mcp · PipeWire · Bluetooth · DevTools browser
     uinput / libei input · OCR · vision model for "click that"
                    |
                    v
   answer in one short spoken sentence (Piper) + a small progress pill on screen
```

More detail, including the memory rules that keep your FPS up, in [docs/architecture.md](docs/architecture.md).

## Requirements

**Hardware.** It runs on a CPU and a GPU of any kind that Ollama supports. I develop on a Ryzen 7 7800X3D with a Radeon RX 7900 series card and 30 GB of RAM. I have not tested anything smaller. See [docs/benchmarks.md](docs/benchmarks.md) for what it costs in memory.

**Software.**

- Linux with PipeWire. Tested only on Nobara (Fedora based), KDE Plasma on Wayland, and Steam Game Mode.
- Python 3. I develop on 3.14 and haven't tried older versions (the code needs at least 3.10)
- [Ollama](https://ollama.com) running locally
- A C compiler and `libei` development files (only for Game Mode input)
- CMake and a C++ compiler, to build whisper.cpp
- System packages for the Python bindings below: PyGObject, pycairo, dbus-python

**Python packages:** [requirements.txt](requirements.txt). Optional packages for training your own agent model are at the bottom of that file.

**Things you download yourself.** I don't ship model files or other people's binaries in this repo. See [THIRD_PARTY.md](THIRD_PARTY.md) for what each one is and under what license.

## Install

This is how I set it up. It has only been done on my machine, so expect to fix something.

```bash
git clone <this repo> ~/voice-pilot
cd ~/voice-pilot
pip install -r requirements.txt
```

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

**7. Decky plugin (optional)**

Copy `decky-plugin/` to your Decky plugins folder (needs root) and restart Decky Loader. The plugin only talks to the local service. I don't distribute it through the Decky store.

**Try it without a microphone**

```bash
python3 -m voicepilot.cli route "open cuphead"   # which skill would handle it, runs nothing
python3 -m voicepilot.cli say "open cuphead"     # route and run
python3 -m voicepilot.cli stt some.wav           # speech to text only
python3 -m unittest discover -s tests            # 154 tests
```

Config lives in `~/.config/voice-pilot/config.json`. Every setting and its default is in [voicepilot/core/config.py](voicepilot/core/config.py), with a comment on each.

## Models

Short version of [docs/models.md](docs/models.md):

| Job | Default | Notes |
|---|---|---|
| Intents, vision, agent (in game) | `qwen3.5:4b` | One model shared by all three, so it loads once. About 4.3 GB of VRAM. |
| Agent on the desktop (no game) | `qwen3.5:9b` | Bigger, 16k context. Only used when nothing is running. |
| Speech to text, fast | whisper.cpp `small.en` q5_1 | About 1 s per command on CPU. |
| Speech to text, accurate | whisper.cpp `large-v3-turbo` q5_0 | About 3 to 4 s per command on CPU. |
| Wake word | Vosk small English | Then Whisper confirms the phrase before Rory reacts. |
| Voice activity | Silero VAD | Decides when you stopped talking. |
| Speech out | Piper, `en_US-lessac-medium` | English only. |

Everything is English only right now.

**Cloud agent (optional).** If you'd rather not run the agent locally, you can point the main agent and the screenshot steps at Claude (with an Anthropic API key), at OpenAI (with an API key), or at your ChatGPT plan through the official Codex CLI. Quick commands still run on the local 4B model. You can set it in the Decky panel under Settings → Cloud agent, or with `python -m voicepilot.cli cloud`. See [docs/models.md](docs/models.md#cloud-agent).

## Performance, and the honest numbers

The short version: Rory is light on your game and slow-ish and unreliable as an agent.

- Models load only while a command runs, and unload after. While a game runs, inference moves to the CPU, capped to 6 threads, at lower priority. The service has a memory ceiling of 2 GB (hard limit 3 GB).
- A command takes a median of 5.7 s from end of speech to done in my held-out runs. The slowest was 32 s.
- On requests it had never seen, the agent passed **47 of 128 (37%)**. On the scripted scenarios I wrote while building it, it passes almost everything (Steam 25/25, audio 14/14), which mostly shows they are regression tests and not a measure of how good it is.
- Three times in 128 it told me it had done something it hadn't. Fourteen times it did something I didn't ask for. Both are the numbers I care about most.

Everything, with the method, the failure breakdown and how to rerun it, is in [docs/benchmarks.md](docs/benchmarks.md).

## How it compares to NOCA and Skydive

These are not the same kind of thing as Rory. I'm comparing because people will ask.

| | **Rory** | **NOCA** (NVIDIA) | **Skydive** (OpenAI) |
|---|---|---|---|
| What it is | Voice assistant and framework for a Linux gaming PC | Experimental research toolkit for secure computer-use agents | Voice computer-use agent inside the ChatGPT Mac app |
| License | Apache-2.0 (code), CC BY 4.0 (docs) | Apache-2.0 | Closed, subscription |
| Where it runs | Fully local | Your machine or VMs. Models are any OpenAI-compatible endpoint, local or cloud | Cloud. Your screen video and microphone audio go to OpenAI |
| Voice | Yes: wake word, push-to-talk, spoken answers | Not mentioned in the docs I read | Yes, raw audio in |
| Platforms | Linux: KDE Wayland and Steam Game Mode | Linux, macOS Apple Silicon, Windows through WSL2. Visual control on Linux needs X11 | macOS only. Windows "soon" |
| How it sees and acts | Small tool calls first (Steam, PipeWire, DevTools), screenshots and vision only as a fallback | Screenshots plus accessibility trees (AT-SPI, UI Automation), browser and terminal controllers, usually inside a VM | A continuous live video of the whole desktop |
| Cost | Free. Your own hardware | Free. Needs model access | Included in ChatGPT Pro or Business Premium, counted against usage limits |
| Scope | Games, Steam, audio, display, web, mail, notes | General computer use | General computer use |
| Reliability | 37% on my held-out set, see above | Not benchmarked here. One recorded OSWorld task is published, which is not a result | OpenAI's own numbers: about 2 min per OSWorld task, down from 11 |

Where I'm worse, plainly: both of them are far more capable, more general and, in Skydive's case, far faster and more accurate than a 4B model on my GPU. If you want an agent that does arbitrary work on a computer, use one of them.

Where Rory is a different trade: it runs offline, nothing leaves the box, it fits next to a game, it works with a controller and no keyboard on the couch, and it knows Steam and Game Mode directly instead of looking at pixels. If you only care about that, it is a better fit.

Sources and dates for the comparison are in [docs/benchmarks.md](docs/benchmarks.md#what-the-comparison-is-based-on). I only read their public pages, I have not run NOCA or Skydive myself, and these things change fast.

## Build on it

The pieces you can swap or reuse:

| You want to | Look at |
|---|---|
| Add a tool Rory can use | `voicepilot/capabilities/`, [docs/extending.md](docs/extending.md) |
| Change what a tool is allowed to do without asking | the permission class on the tool |
| Use another model or server | `voicepilot/core/llm.py`, `voicepilot/agent/model.py` |
| Change the wake word | `voicepilot/voice/wake.py` |
| Write your own front end | the local HTTP API in `voicepilot/api/server.py`; `decky-plugin/` is a working client |
| Add support for one specific game | `voicepilot/adapters/` (there's one example) |
| Train a smaller agent model on your own logs (written, never run end to end) | `voicepilot/train/` |
| Measure a change | `voicepilot/bench/` |

## Layout

```
voicepilot/
  voice/          microphone, wake word, VAD, speech to text, speech out, interrupt
  router/         fast path: rules, learned commands, intent
  agent/          the loop, the engine, tool selection, verification, conversation
  capabilities/   the 59 tools the model is offered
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
tests/            154 unit tests
docs/
```

## Safety

- The HTTP API listens on 127.0.0.1 only and wants a token that is made at startup.
- Tools marked "asks first" always wait for your yes. A decline ends the task.
- Spending money is refused before any planning happens.
- Rory won't claim success unless a tool result or a screen check shows it. This is not perfect, see the benchmark numbers.
- Debug mode keeps your voice recordings and transcripts on disk. It's off by default.
- The agent can click and type on your real desktop. Treat it like giving someone your keyboard.

## How this was made

I designed it and ran it on my own PC. Most of the code was written with Claude Code (Anthropic). I'm saying so because it affects how much you should trust it, and because some places (like the Decky store) ask.

## Contributing

Issues and pull requests are welcome, especially: other distros, other desktops, other languages, and better benchmarks. Run the tests and, if you touch the agent, the held-out benchmark with the same model before and after. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

- **Code:** [Apache License 2.0](LICENSE)
- **Documentation** (README and everything in `docs/`): [CC BY 4.0](LICENSES/CC-BY-4.0.txt)
- **Third-party software and models** keep their own licenses. They are listed, with thanks, in [THIRD_PARTY.md](THIRD_PARTY.md). They are not included in this repo.

The software comes with no warranty. It controls your computer. You run it at your own risk.

## Thanks

Rory is mostly other people's work glued together. The full list is in [THIRD_PARTY.md](THIRD_PARTY.md). The big ones: whisper.cpp, Ollama and the Qwen team, Vosk, Silero, Piper, Valve's Gamescope and Steam Deck stack, Decky Loader, and the people behind kwin-mcp and the MCP SDK.
