# Change the core

For changes that belong in Rory itself. If you only want a new tool or service, [write a tool](write-a-tool.md) or [connect a service](connect-a-service.md): you won't have to keep up with changes in here.

Read [architecture](architecture.md) first. Three rules keep the core reliable:

1. **Code decides what is allowed, the model only picks.** A tool that must not be used for a request is left out of the schema, not forbidden in the prompt.
2. **A tool says what really happened.** Read the state back, and return `ok: false` if it didn't change.
3. **The game comes first.** Nothing may keep a model loaded or take video memory while a game runs without the user's choice.

## Tools that ship with Rory

These live in `voicepilot/capabilities/__init__.py` with the `@cap` decorator, next to the others. A tool in a new group also needs a line in `GROUPS`. Add a task for it to `voicepilot/bench/sim_tasks.py`, run the benchmark before and after ([benchmarks](benchmarks.md)), because a new tool can confuse the model about the old ones, and write the list again with `python3 -m voicepilot.cli tools > docs/tools.md`.

## Lower-level tools

Anything in `voicepilot/integrations/` or `voicepilot/adapters/` registers with `@tool(name, domain, description, params, required, permission, verify, available)` from `voicepilot/agent/tools.py`. These are not shown to the model directly. A capability calls them with `call("tool_name", ...)`. Use this layer for the raw operations and the capability layer for the sentence-sized ones. If you add a new integration module, add it to the list in `load()` at the bottom of `agent/tools.py`.

`voicepilot/adapters/deadlock.py` is a complete example of a per-game adapter: it reads and writes that game's own audio settings, backs up the file first, and says what it can't do.

## Use your own front end

The service has a local HTTP API (`api/server.py`) on `127.0.0.1:39242`. Port and token are in `$XDG_RUNTIME_DIR/voice-pilot.json`.

```bash
python3 -m voicepilot.cli api status
```

The panel's backend (`decky-plugin/main.py`) is a good template: read the state file, `POST /api/<method>` with `X-VP-Token`, show the result. Anything that can make a local HTTP request can drive Rory: a phone app on your network (behind your own tunnel), a stream deck, a different overlay.

The progress pill (`hud/`) listens on a unix socket for JSON lines like `{"stage": "thinking", "title": "open cuphead", "step": 1, "steps": 3}`. You can replace it by writing something else that reads the same socket.

## Change the model, the wake word or the voice

- **Model.** Any Ollama model: `python3 -m voicepilot.cli models set agent_model NAME`. Any server with the OpenAI chat format: see [models](models.md#cloud-models). For another kind of server, add a module to `voicepilot/cloud/`; `compatible.py` is the shortest one.
- **Wake word.** `voice/wake.py` has the phrases and a two-stage check. Pick a word that Vosk's small model can spell, or use sound-alikes, then let Whisper confirm.
- **Language.** Everything is English today: the Whisper `.en` model, the Vosk model, the Kokoro and Piper voices, the prompts, and the regexes in the fast path. A different language means changing all of those. I haven't tried.
- **Voice out.** `voice/tts.py` runs Piper as a subprocess and plays the result. Replace `speak()` with anything that can say a sentence and be cancelled.
