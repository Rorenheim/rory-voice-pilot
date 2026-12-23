# Architecture

This is how Rory is put together and why. File names are relative to `voicepilot/`. Diagrams of the whole system and of the MCP servers are in the [README](../README.md#system-architecture).

## The goal that shapes everything

The game you're playing comes first. Rory shares a PC with a game, often on a TV, and a dropped frame is worse than a slow answer. So most decisions below trade speed or accuracy for staying small.

## One service, many triggers

`daemon.py` is one Python process, run as a systemd user service. It owns:

- the microphone and the triggers: push-to-talk button (`voice/ptt.py`), wake word (`voice/wake.py`), the panel, and the HTTP API (`api/server.py`)
- one task at a time. A new command cancels the running one. "Stop" cancels and starts nothing (`core/tasks.py`)
- the progress pill (`hud/`), a separate tiny process that exits when idle

## Voice in

1. **Capture** (`voice/audio.py`, `voice/mic.py`) records 16 kHz mono from PipeWire.
2. **Silero VAD** (`voice/vad.py`) decides when you stopped. The default is 1.2 s of quiet, up to 2 s if your last words sound unfinished ("and", "then"). Fans and game audio don't count as speech. An energy threshold didn't work for me.
3. **Wake word** is two stages. Vosk with a tiny grammar listens all the time (a few percent of one core). When it fires, Whisper checks that the phrase really is the start of what you said before Rory reacts. Vosk's small model doesn't know every word, so the grammar uses sound-alikes.
4. **Speech to text** (`voice/stt.py`) is a resident `whisper-server` child process on a random localhost port, falling back to one-shot `whisper-cli` if it can't start. The prompt carries a short vocabulary: the wake phrase, your installed games, common apps.
5. **Recovery** (`voice/recovery.py`) tells apart silence, wake-word-only, looping and low-confidence transcripts, so Rory asks again instead of acting on noise.

## Before the planner

`agent/entry.py` answers a few things in code, with no model: "stop", starting a fresh conversation, notes, reminders and help, and a yes or no to a waiting question. Everything else goes to the planner.

There is one path after that: `agent/steps.py` is the only planner and `skills/agent.py` the only screen agent. A capability does its work through an API or hands it to the screen agent; it never starts a second planner.

## The planner and the runner

`agent/steps.py`. This is the part that decides how good Rory is, and it is built around one observation: a 4B model is good at saying *which* tools a request needs, and bad at being asked again after every step whether it is done.

1. **Allow** (`allowed_tools`). Code decides which tools this request may use at all: the session (desktop or Game Mode), rules you taught it ("never send messages"), and which services are up. A tool that isn't allowed isn't in the schema, so the model can't pick it.
2. **Plan.** One model call returns `{"kind", "parts": [...], "steps": [{"part", "tool", "args"}]}`: whether you want something done or only to know something, the separate things you asked for, and which of them each step does. The JSON schema lists every allowed tool with its own argument types, so an unknown tool or argument can't be written. Three extra steps exist: `decide_next` (stop and plan again with what was found), `answer` and `ask_user`.
3. **Check the plan.** A step the request didn't ask for is turned down. A tool that may only run when it was asked for says so itself (`if_asked`, for example "wants Steam to go offline"), and the model answers that as one short yes-or-no question; most plans have no such step and skip it. Code turns down a game nobody named and holds back a text planned right after a look-up. None of this looks for English words in the request, so it works the same in other languages. What came before it still runs, and the rest is planned by itself.
4. **Run.** Code runs the steps in order. A hiccup (a timeout, "not ready yet") is tried once more. Independent steps go on after a failure. Where a tool can read the real state back, it does.
5. **Plan again** only for a reason: a step failed, `decide_next`, parts of the request with nothing done for them, or a check of the screen after clicking. There are limits on plans, repairs and actions.
6. **Say** (`agent/say.py`). The reply is put together from the results by code: what was done, what failed and why. The model only words answers to questions. So "done" can't be made up; what can still go wrong is doing the wrong thing.

Around it (`agent/engine.py`): approvals survive a restart, a "no" ends that step and nothing works around it, game names are matched against your installed library ("Did you mean...?"), and money requests are refused before any planning.

A cloud model plans with its own tool calls instead of the schema. Everything else is the same code.

## Tools

Three layers:

1. **Capabilities** (`capabilities/`): 86 tools, one per thing a person would say. These, and tools added through `voicepilot.sdk`, are the only ones the model is offered. Each declares a group, a JSON schema for its arguments and a permission (`read`, `reversible`, `sensitive`). A tool with several actions can list which only look (`reads`) and which must be approved (`asks`). Everything else the planner needs to know about a tool is declared with it too: when it may run (`if_asked`), what kind of tool it is (`traits`) and how to put its arguments right (`tidy`). [The list](tools.md) is written from the code.
2. **Raw tools:** Steam, Gamescope, desktop, audio, notes. Capabilities call these depending on the session. A capability that can't work here says it is unavailable and why, and Rory explains it.
3. **Backends:** two MCP servers I wrote (`integrations/steam_mcp`, `integrations/gamescope_mcp`), which run inside the service but also on their own for any MCP client; [kwin-mcp](https://pypi.org/project/kwin-mcp/) for the KDE desktop; PipeWire, BlueZ, NetworkManager, Chrome DevTools for the browser, evdev/uinput and libei for input.

Every call goes through `Tool.call()` and ends as one of five outcomes (`core/outcome.py`): **done**, **unverified** (it ran, but reading the state back doesn't show it), **unavailable** (the tool or its service isn't there; it is left out and the rest goes on), **declined** (a no, or something that doesn't exist; nothing works around it) or **failed** (marked `retry` when it was only a hiccup). The planner acts on the outcome alone, never on the wording. A tool that crashes is a failed step, not a failed request.

`core/health.py` is the one record of which services are down. A service that fails is left alone for 2 s, then 10 s, then a minute, up to an hour, and each outage is one line in the log. A sign-in or a changed setting ends the wait. `api status` lists what is down under `services_down`.

`core/llm.py` is the one way to a model: which model does what, the cloud and its fallback, GPU or CPU, and what an error means.

`integrations/mcp_bridge.py` watches over servers that run as their own process: they are started when needed, restarted when they stop, and a call that changes something is never sent twice after a lost connection. A result says `verified: true` (read back), `false` (it didn't stick) or `null` (accepted, but nothing reports it). Gamescope settings are read back from the feedback Gamescope itself publishes where there is one.

The rule behind the layers: use a real API first, the screen only for what no API covers. Reading Steam's state or setting a PipeWire route is faster and more reliable than finding a button. When the screen is needed (`ui_look`, `ui_click`), OCR (RapidOCR) reads it first, together with the accessibility tree on KDE. The vision model gets the screenshot only when neither finds the target. Every `ui_click` is followed by a check that something on screen changed.

## Memory policy

This is how FPS is protected:

- The text model stays loaded for `llm_keep_alive` (3 min) after the last command, so follow-ups skip the 2 to 4 s load. Then it unloads.
- The intent, vision and agent roles share one model name when possible, so there is only one load. All calls use the same context size, because Ollama reloads a model if the options differ.
- `inference: auto` means GPU when no game is running. Next to a game it means GPU only if the model and some spare memory fit beside it, otherwise the CPU with `cpu_threads_in_game` threads. The vision model may use the GPU in-game, because it runs while a game sits in a menu.
- With `bigger_model` switched on (off by default), a bigger model (`agent_model_desktop`) is used on the desktop with no game, if it fits in the free video memory (`core/hardware.py`). In a game, the small one.
- The service itself runs at `Nice=10`, idle I/O class, `MemoryHigh=2G`, `MemoryMax=3G`.
- Switching Rory off (`enabled: false`) stops the mic and wake word and unloads every model.

## Local API

`api/server.py` is a small `http.server` on `127.0.0.1:39242`. Every call is `POST /api/<method>` with a JSON body and an `X-VP-Token` header. The port and token are written to `$XDG_RUNTIME_DIR/voice-pilot.json` at startup. `python3 -m voicepilot.cli api status` shows how to call it.

## The panel

`decky-plugin/dist/index.js` is the whole interface, and `decky-plugin/main.py` is the list of calls it may make, relayed to the local API. `panel/` runs both without Decky: `static/host.js` stands in for the few Decky components on plain HTML (with [Preact](https://preactjs.com) instead of Steam's React), and two hosts open it.

- `panel/steam.py` evaluates it in Steam's Quick Access page over the local debugging port. It first checks that the page's origin is Steam's own, because any page can pick a title. The page can only hand messages to Rory; it never sees the token. Nothing in Steam is patched or written to disk, and it is removed when it isn't wanted.
- `panel/app.py` shows it in a Qt web view that can't leave that one page.

## Data on disk

`~/.config/voice-pilot/config.json` for settings. `~/.local/share/voice-pilot/` for the task database (`rory.db`), request log, learned action cache, notes, benchmark results and, only if `debug` is on, your recordings and transcripts.

## What I'd change

- The skill layer (`skills/`) and the capability layer (`capabilities/`) overlap. The capabilities are the future, the skills are what they call into.
- Intent classification and the agent are the same model. A smaller dedicated model would be faster.
- The held-back tasks show where it still goes wrong ([benchmarks](benchmarks.md)).
