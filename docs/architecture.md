# Architecture

This is how Rory is put together and why. File names are relative to `voicepilot/`.

## The goal that shapes everything

The game you're playing comes first. Rory shares a PC with a game, often on a TV, and a dropped frame is worse than a slow answer. So most decisions below trade speed or accuracy for staying small.

## One service, many triggers

`daemon.py` is one Python process, run as a systemd user service. It owns:

- the microphone and the triggers: push-to-talk button (`voice/ptt.py`), wake word (`voice/wake.py`), the Decky panel, and the HTTP API (`api/server.py`)
- one task at a time. A new command cancels the running one. "Stop" cancels and starts nothing (`core/tasks.py`)
- the progress pill (`hud/`), a separate tiny process that exits when idle

## Voice in

1. **Capture** (`voice/audio.py`, `voice/mic.py`) records 16 kHz mono from PipeWire.
2. **Silero VAD** (`voice/vad.py`) decides when you stopped. The default is 1.2 s of quiet, up to 2 s if your last words sound unfinished ("and", "then"). Fans and game audio don't count as speech. An energy threshold didn't work for me.
3. **Wake word** is two stages. Vosk with a tiny grammar listens all the time (a few percent of one core). When it fires, Whisper checks that the phrase really is the start of what you said before Rory reacts. Vosk's small model doesn't know every word, so the grammar uses sound-alikes.
4. **Speech to text** (`voice/stt.py`) is a resident `whisper-server` child process on a random localhost port, falling back to one-shot `whisper-cli` if it can't start. The prompt carries a short vocabulary: the wake phrase, your installed games, common apps.
5. **Recovery** (`voice/recovery.py`) tells apart silence, wake-word-only, looping and low-confidence transcripts, so Rory asks again instead of acting on noise.

## The fast path

`router/` handles requests that a rule or a learned command already covers, with no model and in under 0.1 s. "Volume down", "pause", and things you taught it. Anything else, and anything that sounds like several steps ("and then", "after that"), goes to the agent.

## The agent loop

`agent/loop.py`. This is the part I changed the most, and it's the part that decides how good Rory is.

1. **Select** (`agent/select.py`). A short model call picks 1 to 3 tool groups out of 12, and writes a checklist only if you chained things. This keeps the tool list small enough for a 4B model.
2. **State** (`agent/state.py`). A compact snapshot before every decision: focused window, open windows, Steam page, running game, audio state. The running game leads the context: if a game is running and you don't say "Steam", "settings" means the game's own.
3. **Move.** The model picks exactly one move: call a tool, mark the checklist item done, ask you a question, or finish.
4. **Observe.** The real tool result comes back. Repeating the same call that changed nothing is blocked. Three in a row stop the task.
5. **Check.** An item is only done after a goal check and, when it was on screen, a screen check. Tools that can verify themselves re-read the real state (for example, read the volume back).
6. **Say.** One short spoken sentence. If nothing was verified, the reply says so and success words are stripped.

Around the loop (`agent/engine.py`): approvals are resumable across restarts, declines end the task, game names are resolved against your installed library ("Did you mean...?", never turning a launch into an install or a web search), and money requests are refused before any planning. The older plan-then-execute engine (v3 to v5) is still there behind `engine: "plan"` in the config.

## Tools

Three layers:

1. **Capabilities** (`capabilities/`): 59 tools, one per thing a person would say. These are the only tools the model is offered. Each declares a group, a JSON-schema for arguments and a permission class (`read`, `reversible`, `sensitive`).
2. **Registered tools** (244 in all): Steam, Gamescope, desktop, audio, notes. Capabilities dispatch to these depending on the session (KDE desktop or Gamescope). A capability that can't work here returns `unsupported` with a reason, and Rory explains it.
3. **Backends:** two MCP servers I wrote (`integrations/steam_mcp`, `integrations/gamescope_mcp`), [kwin-mcp](https://pypi.org/project/kwin-mcp/) for the KDE desktop, PipeWire, BlueZ, Chrome DevTools for the browser, evdev/uinput and libei for input.

The rule behind the layers: use a real API first, the screen only for what no API covers. Reading Steam's state or setting a PipeWire route is faster and more reliable than finding a button. When the screen is needed (`ui_look`, `ui_click`), the vision model gets a screenshot, and OCR (RapidOCR) helps it name what it sees. Every click is followed by a check that something on screen changed.

## Memory policy

This is how FPS is protected:

- The text model stays loaded for `llm_keep_alive` (3 min) after the last command, so follow-ups skip the 2 to 4 s load. Then it unloads.
- The intent, vision and agent roles share one model name when possible, so there is only one load. All calls use the same context size, because Ollama reloads a model if the options differ.
- `inference: auto` means GPU when no game is running and CPU while one is, with `cpu_threads_in_game` threads. The vision model may use the GPU in-game, because it runs while a game sits in a menu.
- On the desktop with no game, a bigger model (`agent_model_desktop`) is used. In a game, the small one.
- The service itself runs at `Nice=10`, idle I/O class, `MemoryHigh=2G`, `MemoryMax=3G`.
- Switching Rory off (`enabled: false`) stops the mic and wake word and unloads every model.

## Local API

`api/server.py` is a small `http.server` on `127.0.0.1:39242`. Every call is `POST /api/<method>` with a JSON body and an `X-VP-Token` header. The port and token are written to `$XDG_RUNTIME_DIR/voice-pilot.json` at startup. `python3 -m voicepilot.cli api status` shows how to call it. The Decky plugin (`decky-plugin/main.py`) is a thin relay to this API.

## Data on disk

`~/.config/voice-pilot/config.json` for settings. `~/.local/share/voice-pilot/` for the task database (`rory.db`), request log, learned action cache, notes, benchmark results and, only if `debug` is on, your recordings and transcripts.

## What I'd change

- The skill layer (`skills/`) and the capability layer (`capabilities/`) overlap. The capabilities are the future, the skills are what they call into.
- Intent classification and the agent are the same model. A smaller dedicated model would be faster.
- The benchmark results say the weak spot is choosing the right tool, not executing it ([benchmarks](benchmarks.md)).
