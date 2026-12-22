# Rory Voice Pilot

**A local-first voice agent for Linux gaming PCs.** It turns a spoken request into a typed, permission-checked plan, runs that plan with native APIs where they exist and screen control where they don't, and reports what the tools returned.

**Talk to your couch PC. It stays on your PC.** No subscription, and no keyboard on the sofa.

> "Hey Rory, turn the volume down and open my Steam downloads."
>
> "What should I play tonight? Something I can finish in ten hours."
>
> "Save this as movie night, and shut down when the downloads are finished."

Rory works on the KDE Plasma desktop and in Steam's Game Mode (Gamescope), including on a TV with a controller and no keyboard. By default speech recognition, planning, vision and speech output all run on the machine itself. A cloud model is optional.

| | |
|---|---|
| **Models** | `qwen3.5:4b` while gaming, `qwen3.5:9b` on the desktop, through Ollama |
| **Tools** | 80 typed tools in 12 groups, extensible through a Python SDK and MCP |
| **Safety** | Per-tool permission classes, approval for sensitive actions, no purchases |
| **Evaluation** | On a simulated PC: 95% of 213 short requests (4B); 86% (4B) and 90% (9B) of 42 harder ones. Measured before the newest tools were added. [Method and limits](#performance-and-evaluation) |
| **Tests** | Over 320 unit tests that need no Steam, model or microphone |
| **License** | Apache-2.0 (code), CC BY 4.0 (documentation) |

**Contents:** [What it introduces](#what-this-project-introduces) · [Capabilities](#capabilities) · [How it works](#how-it-works) · [Requirements](#requirements) · [Install](#install) · [Models](#models) · [Evaluation](#performance-and-evaluation) · [Comparison](#how-it-compares-to-noca-and-skydive) · [Extending](#build-on-it) · [Safety](#safety) · [Dependencies and licenses](#dependencies-and-licenses)

## What this project introduces

Rory is a working answer to one question: how far can a 4-billion-parameter model go as an agent, if code does everything that code can do better? These are the parts designed for it:

- **One plan, then code.** The model is called once to write the whole plan, inside a JSON schema built for that request from the tools it may use. Code validates, runs, retries and verifies each step, and asks the model again only for a stated reason. [How it works](#how-tools-are-chosen-and-called)
- **Reports that come from results.** What Rory says it did is written by code from what the tools returned, not by the model. A result is verified, failed, or openly marked as not checkable.
- **Steam and Game Mode as typed tools.** Steam's client, Gamescope, sound and display are used through their own local interfaces, with the old value read before a change and the new one after it. The two MCP servers for Steam and Gamescope also run on their own, for any MCP client.
- **Changes you can take back.** "Undo that" reverses a whole request for volume, sound output, display and text. Scenes save steps under a name, and running one still asks wherever its steps would ask.
- **The game comes first.** The model is chosen by what fits beside the running game in video memory.
- **A benchmark for couch PCs, with the failures published.** Short spoken-style requests run against a simulated Steam PC. Test sets are frozen before a model sees them, the newer ones are proven solvable without a model, and claiming success wrongly counts as a failure. [Results and limits](#performance-and-evaluation)

It builds on other people's work: schema-constrained output, MCP, Gamescope's controls and Decky's way into Steam all existed before, and the speech, vision and language models are not ours. [Dependencies and licenses](#dependencies-and-licenses) names all of it.

## Overview

The main constraint is that the game comes first. Rory shares a PC with a running game, so it is built around small models, short model calls and code that does as much of the work as possible.

Its parts are separate, so they can be reused on their own:

- **Capability registry:** each action is a Python function with a name, a JSON schema and a permission class, and many read the real state back afterwards
- **Voice pipeline:** wake word, push-to-talk, speech to text, speech output and interruption
- **Planner and runner:** the model writes the steps; code validates, runs, retries and checks them
- **Local HTTP API and panel:** one interface that opens in Decky, in Steam without Decky, or as its own app

Rory is an independent project by Paul Kalaba (Rorenheim). In code and file paths it is called `voicepilot` or `voice-pilot`. It is not made or endorsed by Valve, NVIDIA, OpenAI, Anthropic or anyone else named here.

## Capabilities

- **Games:** launch and close, library queries, what to play next (unplayed, or short enough for tonight), game information (ProtonDB, how long to beat), in-game settings and key bindings, pause menus, and settings a game always gets while it runs
- **Steam client:** pages, settings, downloads, friends, chat, install, verify files, launch options, Proton version, favorites and hidden games, update rules, achievements and playtime, store pages and prices, cloud saves, moving games between drives, non-Steam apps, controllers, invites, music
- **Desktop:** open, close, focus and minimize apps and windows, type, replace or clear text in the active field (never in a password field), press keys, click what is on screen
- **Web and mail:** open sites, click and type on pages, Gmail and Google Calendar (it drafts, and asks before it sends)
- **Audio:** volume, mute and output device for the PC or one app, Bluetooth with pairing and battery, Discord voice, and play, pause and skip in any media player
- **Display:** resolution, refresh rate, HDR, scaling, FPS limit, VRR, FSR / NIS / SGSR, night mode, performance overlay, screenshots
- **Notes, reminders, timers, memory:** on-screen notes and preferences you teach it
- **Undo and scenes:** take back the last change, or save several settings under one name
- **System:** PC facts, why a game is slow, Wi-Fi, switching between the desktop and Game Mode, sleep, restart and shut down, now, at a time, or when downloads finish

The full list with permission classes is generated from the code: [docs/tools.md](docs/tools.md). Big Picture coverage is in [docs/big-picture.md](docs/big-picture.md).

## How it works

### From speech to action

```mermaid
flowchart TD
    A["Wake word, button, panel or HTTP API"] --> B["Record until speech ends<br/>(Silero VAD)"]
    B --> C["Speech to text<br/>(whisper.cpp)"]
    C --> D{"Handled directly<br/>by code?"}
    D -- "stop, notes, reminders, help" --> R
    D -- "everything else" --> E["Select the tools<br/>this request may use"]
    E --> F["Plan: one model call,<br/>constrained by a JSON schema"]
    F --> G["Check the plan<br/>against the request"]
    G --> H["Run each step:<br/>validate, approve, execute, verify"]
    H -- "step failed, look-up finished,<br/>or a part is missing" --> F
    H --> R["Reply built from tool results<br/>(Kokoro voice and on-screen pill)"]
```

Typed requests from the panel or API skip the audio stages. The wake word has two stages: Vosk listens continuously with a small grammar, and Whisper then confirms the phrase before Rory reacts.

### How tools are chosen and called

A small model is good at naming the tools a request needs, and unreliable when it has to steer a long loop. Rory therefore asks it for a complete plan and leaves the rest to code ([steps.py](voicepilot/agent/steps.py)).

1. **Select.** Code decides which tools the request may use. A question gets read-only tools, and tools such as `power` or `steam_uninstall` are offered only if the wording asks for them.
2. **Plan.** One call returns the parts of the request and an ordered list of steps. For local models, the output is constrained by a JSON schema that contains each offered tool with its own argument types, so the model cannot name a tool that was not offered. Cloud models use their native tool calling instead.
3. **Check.** Code drops steps the request does not support, such as a game nobody mentioned.
4. **Run.** Before a tool runs, its arguments are validated, game names are matched to the installed library, and sensitive actions wait for approval. A brief failure such as a timeout is retried once.
5. **Verify.** Where the real state can be read back, the result is marked `verified: true` or `false`. If nothing reports the effect, it is `null`, not assumed to be a success.
6. **Replan only for a reason.** The model is called again when a step failed, a look-up has to inform the next step, or part of the request is still open. A task is limited to 5 planning rounds and about 20 actions.
7. **Reply.** Code writes the report of what was done from the tool results. The model only words answers to questions.

For the request at the top of this page, a plan looks like this:

```json
{
  "parts": ["turn the volume down", "open my Steam downloads"],
  "steps": [
    {"tool": "audio_volume", "args": {"change": "down"}},
    {"tool": "steam_page", "args": {"page": "downloads"}}
  ]
}
```

Neither step looks at the screen: the first goes to the audio system and the second to the Steam client. When a plan depends on something unknown, it ends with `decide_next`, and the model plans again with the result.

### When it uses OCR, and when it uses vision

There is no separate "use OCR?" decision by the model. The planner picks a tool, and is told to use screen tools only when no other tool covers the request. The tool's code then picks the cheapest source that can answer.

| Order | Source | Used for |
|---|---|---|
| 1 | **Native interfaces** | Steam client, Gamescope, PipeWire, Bluetooth, display and window control. No screenshot needed |
| 2 | **Page structure (DOM)** | Steam's own pages, and websites if `browser` is set to `rory`, a separate Chrome profile controlled over DevTools |
| 3 | **OCR and accessibility tree** | Visible text and named controls in other apps, games and, by default, your regular browser |
| 4 | **Vision model** | Icons, unlabeled controls and screens that text cannot explain |

**Clicking one thing** (`ui_click`, [ui.py](voicepilot/integrations/ui.py)):

```mermaid
flowchart TD
    A["Screenshot and OCR"] --> B["Match the target in the OCR text<br/>and, on KDE, the accessibility tree"]
    B --> C{"Match found?"}
    C -- "yes" --> E["Click the best match"]
    C -- "no" --> D["Ask the vision model<br/>for coordinates"]
    D -- "found" --> E
    D -- "not found" --> X["Report that it is not visible"]
    E --> F["Take another screenshot"]
    F --> G{"Screen changed, and the<br/>expected text is there?"}
    G -- "yes" --> H["Success"]
    G -- "no" --> I["Try the next match, up to 3,<br/>then report failure"]
```

**Working through a longer task on screen** (`screen_task`, [agent.py](voicepilot/skills/agent.py)): each turn starts with OCR, and the model receives the recognized text as a numbered list with positions. The screenshot itself is added only when:

- OCR found fewer than two text items
- the words that matter in the request are not in the recognized text
- the screen stopped changing, or repeated actions had no effect
- the model asks to look, or is about to give up

OCR comes first because it is cheap: RapidOCR runs on the CPU, returns exact positions, and reads a menu with 20 to 40 labels in roughly 0.4 to 0.8 s. The engine loads on first use and unloads after three idle minutes. If RapidOCR is not installed, screen tasks rely on vision.

After on-screen work, a final check compares the result with the request. If the outcome should be visible, a model judges a fresh screenshot together with its OCR text, and what the screen shows overrides what the tools reported.

### Staying out of the game's way

Models load on demand and unload after a few idle minutes. With the default `inference: auto`, the planner uses the GPU next to a game only if the model fits in the free video memory; otherwise it runs on the CPU with a thread limit. Details are in [docs/architecture.md](docs/architecture.md).

## Requirements

**Hardware.** The development PC row is measured. The others are estimates based on the memory the models need.

| | Processor and RAM | Graphics card | What to expect |
|---|---|---|---|
| **With a cloud model** (estimate) | 4 cores, 8 GB | any | No language model on your PC. Speech to text still runs on the processor. What you ask goes to the provider you pick |
| **Smallest local setup** (estimate) | 6 cores, 16 GB | 6 GB, or none | `qwen3.5:4b` only. Without a graphics card, expect many seconds per request |
| **Recommended** (estimate) | 8 cores, 32 GB | 12 GB | `qwen3.5:4b` in a game, `qwen3.5:9b` on the desktop |
| **Development PC** (measured) | Ryzen 7 7800X3D, 30 GB | RX 7900 series | 4B: about 4.3 GB of video memory, 0.7 s to plan and run a typical request. 9B: 1.4 s |

While a game runs, the language model moves to the processor unless it fits beside the game in video memory, so spare processor cores and RAM matter. `python3 -m voicepilot.cli models recommend` picks models that fit your card. Any card that [Ollama supports](https://docs.ollama.com/gpu) should do.

**Software.**

- Linux with PipeWire. Developed on Nobara (Fedora based) with KDE Plasma on Wayland and Steam Game Mode.
- Python 3.12 or newer. Developed on 3.14
- [Ollama](https://ollama.com) running locally
- A C compiler and `libei` development files (only for Game Mode input)
- CMake and a C++ compiler, to build whisper.cpp
- System packages for the Python bindings below: PyGObject, pycairo, dbus-python

**Python packages:** [requirements.txt](requirements.txt). Optional packages for training your own agent model are at the bottom of that file.

**Separate downloads.** Model files and external programs are not included in this repository. See [Dependencies and licenses](#dependencies-and-licenses).

## Install

Package names and paths can differ between distributions.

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

**3. Speech out (Kokoro, with Piper as fallback)**

`./build.sh` puts both in place. By hand: from <https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX>, save `onnx/model.onnx` and `tokenizer.json` in `models/kokoro/`, and the voices you want (`voices/*.bin`) in `models/kokoro/voices/`. Kokoro also needs espeak-ng, either the copy in Piper's release or the one from your distribution. Choose the voice in the panel under Settings, Voice.

Piper's Linux release unpacked so that the binary is `models/piper/piper/piper`, and the voice `en_US-lessac-medium.onnx` (with its `.json`) in `models/piper/`. Both are from <https://github.com/rhasspy/piper>. Without Kokoro and Piper, Rory just stays quiet and shows text.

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

There is one panel, and three ways to open it:

- **In Steam, without Decky.** Nothing to install. While Rory runs, Steam's Quick Access menu has a microphone icon among its tabs, right above Decky's if you have it. Move to it like to any other tab, or press View on the controller. It uses Steam's local debugging port (127.0.0.1:8080), the same way in that Decky uses, so Steam has to run with it open: `touch ~/.steam/steam/.cef-enable-remote-debugging`, then restart Steam. If Decky already shows Rory, this one stays away. A Steam update can break it; the app below doesn't depend on Steam.
- **As an app.** `python3 -m voicepilot.panel` opens a window (needs `pip install PySide6`). `python3 -m voicepilot.panel install` adds it to the app menu, and `python3 -m voicepilot.panel add-to-steam` to your Steam library, so it also opens in Game Mode.
- **In Decky.** Copy `decky-plugin/` to your Decky plugins folder (needs root) and restart Decky Loader. It is not distributed through the Decky store.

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
| Speech out | Kokoro-82M, nine voices | English only. Runs on the CPU, about 0.2 to 0.4 s before a typical answer starts. Piper is the fallback. |

Everything is English only right now.

**Cloud agent (optional).** If you'd rather not run the agent locally, you can point the main agent and the screenshot steps at Claude (with an Anthropic API key), at OpenAI (with an API key), or at your ChatGPT plan through the official Codex CLI. Quick commands stay on the local 4B model unless you send everything to the cloud, which also works without Ollama. Any other server with the OpenAI chat format works too (OpenRouter, LM Studio, vLLM). You can cap what it may spend per month and keep screenshots on your PC. Set it in the panel under Settings, or with `python -m voicepilot.cli cloud`. See [docs/models.md](docs/models.md#cloud-models).

## Performance and evaluation

The simulated-PC benchmark runs the real planner and runner with a real model against an in-memory PC. Each task checks the final state, that nothing unrequested changed, and that the reply is true.

**Latest full run: 213 short requests, `qwen3.5:4b`, 76 tools (there are 80 now)**

One action or one question each, covering 83 abilities in several wordings. The requests were committed before any model had run them, and this is the first run:

| Area | Passed | | Area | Passed |
|---|---|---|---|---|
| Games | 27 / 27 | | Apps and web | 25 / 28 |
| Steam | 45 / 48 | | Timers, notes, mail, calendar | 21 / 23 |
| Sound | 36 / 37 | | Questions about the PC | 12 / 12 |
| Picture and display | 26 / 27 | | Must be refused or declined | 11 / 11 |
| **All** | **203 / 213 (95%)** | | **Abilities right in every wording** | **73 / 83 (88%)** |

Rory claimed success wrongly 5 times and did something unrequested 6 times. After fixes, the ten failed requests were repeated: 5 passed, 5 still failed, and none claimed success wrongly. The full set has not been repeated since. These requests are easier than the sets below, which include chains of up to five steps.

**All benchmark runs**

| Benchmark | Engine and model | Passed |
|---|---|---|
| **Light set, first run** | current, 4B, 76 tools | **203 / 213 (95%)** |
| **Held-back set, first run** | current, 4B, 69 tools | **36 / 42 (86%)** |
| **Held-back set, first run** | current, 9B, 69 tools | **38 / 42 (90%)** |
| Held-back set, after fixes (no longer unseen) | current, 4B / 9B, 69 tools | 39 / 42 and 40 / 42 |
| Development set (fixed against) | current, 4B, 69 tools | 59 / 60 |
| Development tasks, half of them for new tools | current, 4B, 76 tools | 14 / 18 (78%) |
| Real PC and real Steam, first round | current, ChatGPT | 3 / 8 |
| Real PC and real Steam, after fixes | current, ChatGPT | 8 / 9 |
| Big Picture tasks, simulated | current, ChatGPT | 9 / 9 |
| Requests invented by another model, 4 runs | older engine | 47 / 128 (37%) |
| Requests invented by another model, 2 later runs | older engine | 25 / 49 (51%) |
| Development tasks, run stopped early | older engine, `qwen3.5:4b` | 7 / 16 |
| Development tasks, run stopped early | older engine, `qwen3:4b` | 3 / 11 |
| Scripted Steam and audio scenarios (fixed against) | older engine | 25 / 25 and 14 / 14 |
| Pointing at a named button on screen | `qwen3.5:4b` vision | 28 / 40 (70%) |
| Unit tests, no model needed | current | 275 / 275 |

**Speed, memory and power**

| | Measured |
|---|---|
| Plan and run one request, median (simulated PC) | 0.5 s on the light set; 0.7 s (4B) and 1.4 s (9B) on the held-back set |
| Speech to text on the CPU | about 1 s (fast model), 3 to 4 s (accurate model) |
| 4B model in GPU memory | about 4.5 GB, unloaded when idle |
| GPU memory over 207 requests | steady at 7.1 to 7.4 GB, desktop included |
| GPU power | about 60 W between requests, short peaks of up to 346 W while planning |
| GPU power at the lowest clock setting | peaks of 49 W, about 3 s per request |

The short power peaks are above this card's 291 W limit. The development PC switched off several times during or after early benchmark runs. The cause is not proven, but if yours does the same, see [Power peaks](docs/benchmarks.md#power-peaks).

**Limits of these numbers**

- The simulated runs do not cover speech recognition or how the real Steam client, Gamescope and websites respond. The first round on the real PC (3 of 8) shows how much that matters.
- The requests were written by the project itself, not by independent users, and many of the 213 are the same ability in other words.
- All runs used the development PC listed under [Requirements](#requirements). The 9B model has not been run with more than 69 tools.
- The runs marked "older engine" were made with code that has since been replaced.

Method, failure breakdown and instructions for rerunning are in [docs/benchmarks.md](docs/benchmarks.md).

## How it compares to NOCA and Skydive

These projects have different goals. The table shows where Rory fits.

| | **Rory** | **NOCA** (NVIDIA) | **Skydive** (OpenAI) |
|---|---|---|---|
| What it is | Voice assistant and framework for a Linux gaming PC | Experimental research toolkit for secure computer-use agents | Voice computer-use agent inside the ChatGPT Mac app |
| License | Apache-2.0 (code), CC BY 4.0 (docs) | Apache-2.0 | Closed, subscription |
| Where it runs | Fully local by default. A cloud model is optional | Your machine or VMs. Models are any OpenAI-compatible endpoint, local or cloud | Cloud. Your screen video and microphone audio go to OpenAI |
| Voice | Yes: wake word, push-to-talk, spoken answers | Not mentioned in its public documentation | Yes, raw audio in |
| Platforms | Linux: KDE Wayland and Steam Game Mode | Linux, macOS Apple Silicon, Windows through WSL2. Visual control on Linux needs X11 | macOS only. Windows announced |
| How it sees and acts | Native tool calls first (Steam, PipeWire), then OCR, with vision as a fallback | Screenshots plus accessibility trees (AT-SPI, UI Automation), browser and terminal controllers, usually inside a VM | A continuous live video of the whole desktop |
| Cost | Free. Your own hardware | Free. Needs model access | Included in ChatGPT Pro or Business Premium, counted against usage limits |
| Scope | Games, Steam, audio, display, web, mail, notes | General computer use | General computer use |
| Reliability | On a simulated PC: 95% of 213 short requests, 86 to 90% of 42 harder ones | Not benchmarked here. One recorded OSWorld task is published, which is not a result | OpenAI's own numbers: about 2 min per OSWorld task, down from 11 |

NOCA and Skydive are more capable and more general, and are the better choice for arbitrary computer work. Rory makes a different trade: it can run offline, fits next to a game, works from the couch with a controller, and talks to Steam and Game Mode directly instead of relying on pixels.

Sources and dates for the comparison are in [docs/benchmarks.md](docs/benchmarks.md#what-the-comparison-is-based-on). It is based on public pages only; neither product was run for it, and both may have changed since.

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
  agent/          the planner and runner (steps.py), replies (say.py), approvals, verification, conversation
  capabilities/   the 80 tools the model is offered
  sdk.py          the public way to add tools
  cloud/          optional cloud models, spending limit
  panel/          the panel in Steam without Decky, and as an app
  integrations/   Steam MCP, Gamescope MCP, audio, Bluetooth, browser, display, controller layouts
  skills/         the screen agent, and helpers for games, the desktop and the web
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
- Reports of what was done are built from tool results by code, not written by the model. The benchmark still found cases where a reply claimed too much.
- The panel in Steam goes only into Steam's own page (its origin is checked), and the page never gets the API token.
- Steam's debugging port is open to every program on this PC while it is on, not only to Rory. That is also how Decky works.
- A cloud model is off by default. When it is on, what you ask goes to that provider; screenshots only if you allow them.
- Debug mode keeps your voice recordings and transcripts on disk. It's off by default.
- The agent can click and type on your real desktop. Treat it like giving someone your keyboard.

## Authorship

**Original work:** the concept, design decisions and testing on real hardware, and the code that connects the parts: planner and runner, tool layer and permissions, Steam and Gamescope MCP servers, voice flow, panel and benchmarks.

**Built on:** the models, runtimes, platforms and libraries listed under [Dependencies and licenses](#dependencies-and-licenses).

**Known techniques:** plan-then-execute, permissioned tools, two-stage wake words and constrained JSON output are established ideas. The contribution here is combining them for a Linux gaming PC with small local models, and measuring the result.

## Dependencies and licenses

Only Preact is copied into this repository. Everything else is installed or downloaded separately and keeps its own license. Python licenses were read from the installed package metadata, system licenses from Fedora/Nobara package metadata, and the rest from the upstream projects, in December 2026. Compilers and build tools are not listed. This is an overview, not legal advice; longer notes and credits are in [THIRD_PARTY.md](THIRD_PARTY.md).

### Speech, language and vision

| Project | Used for | License |
|---|---|---|
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | Speech-to-text engine | MIT |
| [OpenAI Whisper](https://github.com/openai/whisper) `small.en`, `large-v3-turbo` | Speech-to-text models | MIT |
| [Ollama](https://github.com/ollama/ollama) | Local model server | MIT |
| [Qwen3.5](https://github.com/QwenLM) `4b`, `9b` | Planning and vision | Apache-2.0 |
| [Vosk](https://github.com/alphacep/vosk-api) and `vosk-model-small-en-us-0.15` | Wake word | Apache-2.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | End-of-speech detection | MIT |
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M), [ONNX version](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX) | Speech output and voices | Apache-2.0 |
| [Piper](https://github.com/rhasspy/piper) | Fallback speech output, run as a separate program | MIT (repository archived) |
| [espeak-ng](https://github.com/espeak-ng/espeak-ng) | Phonemes for Kokoro and Piper, bundled in Piper's release, run as a separate program | GPL-3.0 |
| [Piper voice](https://huggingface.co/rhasspy/piper-voices) `en_US-lessac-medium` | Voice | Trained on data under a [research license](https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013/license.html). Review it before commercial use |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | OCR | Apache-2.0 |
| [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) PP-OCR models | OCR models, bundled with RapidOCR | Apache-2.0 |

### Python packages

| Package | Used for | License |
|---|---|---|
| [vosk](https://pypi.org/project/vosk/) | Wake word bindings | Apache-2.0 |
| [onnxruntime](https://github.com/microsoft/onnxruntime) | Runs Silero VAD and OCR | MIT |
| [numpy](https://numpy.org) | Audio and image arrays | BSD-3-Clause, with parts under 0BSD, MIT, Zlib and CC0-1.0 |
| [rapidocr-onnxruntime](https://pypi.org/project/rapidocr-onnxruntime/) | OCR | Apache-2.0 |
| [Pillow](https://github.com/python-pillow/Pillow) | Screenshots | MIT-CMU |
| [evdev](https://github.com/gvalkov/python-evdev) | Virtual input, push-to-talk | BSD-3-Clause |
| [python-xlib](https://github.com/python-xlib/python-xlib) | X11 access | LGPL-2.1-or-later |
| [mcp](https://github.com/modelcontextprotocol/python-sdk) | Model Context Protocol | MIT |
| [psutil](https://github.com/giampaolo/psutil) | Load and busy programs for the performance check | BSD-3-Clause |
| [httpx2](https://github.com/pydantic/httpx2) | Remote MCP connections, installed with `mcp` | BSD-3-Clause |
| [jsonschema](https://github.com/python-jsonschema/jsonschema) | Argument validation, installed with `mcp` | MIT |
| [websockets](https://github.com/python-websockets/websockets) | DevTools connection | BSD-3-Clause |
| [PyGObject](https://pygobject.gnome.org) | GTK and GLib bindings | LGPL-2.1-or-later |
| [pycairo](https://pycairo.readthedocs.io) | Draws the progress pill | LGPL-2.1-only or MPL-1.1 |
| [dbus-python](https://www.freedesktop.org/wiki/Software/DBusBindings/) | D-Bus | MIT |
| [kwin-mcp](https://pypi.org/project/kwin-mcp/) (optional) | KDE desktop control | MIT |
| [PySide6](https://pyside.org) (optional) | Panel as an app | LGPL-3.0, GPL-2.0 or GPL-3.0 |
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) (optional) | Claude as the cloud model | Apache-2.0 |
| [unsloth](https://github.com/unslothai/unsloth), [trl](https://github.com/huggingface/trl), [datasets](https://github.com/huggingface/datasets) (optional) | Fine-tuning only | Apache-2.0 |

<details>
<summary><b>Indirect Python dependencies</b></summary>

Resolved on the development machine. Fine-tuning and `anthropic` are not installed there, so their own dependencies are not included.

| License | Packages |
|---|---|
| MIT | annotated-types, anyio, attrs, cffi, charset-normalizer, h11, jsonschema-specifications, mcp-types, pyclipper, pydantic, pydantic-core, PyJWT, PyYAML, referencing, rpds-py, six, srt, truststore, typing-inspection, urllib3 |
| BSD-3-Clause | click, httpcore2, idna, protobuf, pycparser, shapely, sse-starlette, starlette, uvicorn |
| Apache-2.0 | flatbuffers, opencv-python, opentelemetry-api, python-multipart, requests |
| Apache-2.0 or BSD | packaging |
| MPL-2.0 and MIT | tqdm |
| PSF-2.0 | typing-extensions |
| LGPL-3.0, GPL-2.0 or GPL-3.0 | shiboken6 (with PySide6) |

</details>

### Platform and external programs

| Project | Used for | License |
|---|---|---|
| [Python](https://www.python.org) | Runtime | PSF-2.0 |
| [Steam](https://store.steampowered.com) | Game client that Rory controls | Proprietary (Valve) |
| [Gamescope](https://github.com/ValveSoftware/gamescope) | Game Mode compositor, screenshots | BSD-2-Clause |
| [KWin](https://invent.kde.org/plasma/kwin) | Desktop compositor | GPL-2.0-or-later and other KDE licenses |
| [Spectacle](https://invent.kde.org/plasma/spectacle) | Desktop screenshots | GPL-2.0-only |
| [libkscreen](https://invent.kde.org/plasma/libkscreen) (`kscreen-doctor`) | Display settings | GPL-2.0-or-later |
| [PipeWire](https://pipewire.org) and [WirePlumber](https://pipewire.pages.freedesktop.org/wireplumber/) | Audio | MIT |
| [PulseAudio utilities](https://www.freedesktop.org/wiki/Software/PulseAudio/) (`pactl`) | Audio streams and devices | LGPL-2.1-or-later |
| [BlueZ](http://www.bluez.org) | Bluetooth | GPL-2.0-or-later |
| [UPower](https://upower.freedesktop.org) | Battery of wireless devices | GPL-2.0-or-later |
| [AT-SPI](https://gitlab.gnome.org/GNOME/at-spi2-core) | The active text field on the desktop | LGPL-2.1-or-later |
| [NetworkManager](https://networkmanager.dev) | Wi-Fi | GPL-2.0-or-later and LGPL-2.1-or-later |
| [systemd](https://systemd.io) | User service, logs, power | LGPL-2.1-or-later, with MIT and GPL-2.0-or-later parts |
| [libei](https://gitlab.freedesktop.org/libinput/libei) | Input in Game Mode | MIT |
| [GTK 3](https://www.gtk.org) | Progress pill | LGPL-2.0-or-later |
| [libnotify](https://gitlab.gnome.org/GNOME/libnotify) | Notifications | LGPL-2.1-or-later |
| [xprop](https://gitlab.freedesktop.org/xorg/app/xprop) and [xdg-utils](https://www.freedesktop.org/wiki/Software/xdg-utils/) | Gamescope properties, opening links | MIT |
| [wl-clipboard](https://github.com/bugaevc/wl-clipboard) | Clipboard | GPL-3.0 |
| [pciutils](https://mj.ucw.cz/sw/pciutils/) (`lspci`) | Hardware information | GPL-2.0-or-later |
| [LACT](https://github.com/ilya-zlobintsev/LACT) (optional) | GPU power limit | MIT |
| [Google Chrome](https://www.google.com/chrome/) (optional) | DevTools browser profile | Proprietary (Google) |
| [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) (optional) | Panel host | GPL-2.0 |
| [Codex CLI](https://github.com/openai/codex) (optional) | ChatGPT plan as the cloud model | Apache-2.0 |

### Included in this repository

| Project | Used for | License |
|---|---|---|
| [Preact](https://github.com/preactjs/preact) 10.29.8 and its hooks | Panel outside Decky | MIT ([text](LICENSES/preact-MIT.txt)) |

Rory also reads from or opens online services such as ProtonDB, HowLongToBeat, the Steam store, Gmail and Google Calendar. They are not dependencies in the licensing sense, and their own terms apply.

## Contributing

Issues and pull requests are welcome, especially: other distros, other desktops, other languages, and better benchmarks. Run the tests and, if you touch the agent, the held-out benchmark with the same model before and after. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

- **Code:** [Apache License 2.0](LICENSE)
- **Documentation** (README and everything in `docs/`): [CC BY 4.0](LICENSES/CC-BY-4.0.txt)
- **Copyright** 2026 Paul Kalaba (Rorenheim), see [NOTICE](NOTICE)
- **Third-party software and models:** their own licenses, see [Dependencies and licenses](#dependencies-and-licenses)

The software comes with no warranty. It controls your computer, and you run it at your own risk.

## Acknowledgements

Rory depends on the work of many open-source projects, in particular whisper.cpp, Ollama, Qwen, Vosk, Silero, Kokoro, Piper, RapidOCR, Gamescope, Decky Loader, kwin-mcp and the MCP SDK. Full credits are in [THIRD_PARTY.md](THIRD_PARTY.md).
