# Building on Rory

Rory is a small set of parts you can take apart. This page shows the changes people will most likely want.

## Add a tool Rory can use

You don't need to fork anything. Put a file in `~/.config/voice-pilot/tools/`:

```python
from voicepilot.sdk import tool

@tool("desk_lamp", "Turn the desk lamp on or off.",   # what the model reads. Be plain and specific.
      {"state": ["on", "off"]},                       # str, int, float, bool, a list of choices, or a JSON schema
      done="The lamp is {state}.", failed="switch the lamp")
def desk_lamp(state):
    ok = my_light_api(state)
    return {"ok": ok, "verified": True}
```

Restart the service and say "turn the desk lamp on". `python3 -m voicepilot.cli doctor` shows whether the file was loaded, and the error if not. For tools you want to share, make a package with an entry point in the group `rory.tools`; [examples/rory-example-plugin](../examples/rory-example-plugin) is a complete one.

Your file runs with your rights, like any program. Rory doesn't load a file that other users can write to, but it can't tell you whether code from somebody else is safe.

What a tool returns:

| Key | Meaning |
|---|---|
| `ok` | whether it worked |
| `verified` | `True`: you read the state back. `None` or missing: accepted, but nothing reports it |
| `message` | for a tool that looks something up: the answer, in words |
| `error` | on failure: why, in words a person can hear |

`voicepilot.sdk` is the stable part. Everything else in the package may change between versions.

Rules that make a tool work well with a 4B model:

- **One tool per thing a person would say.** Not one tool per API call.
- **Descriptions are the prompt.** Say what it does and when not to use it ("not a game: use game_close").
- **Return little.** The model sees the result on every later turn. Keep it to what it needs.
- **Return `ok: false` and a plain reason** when it fails. The model reads it and tries something else, or tells you.
- **Pick the permission honestly.**
  - `read`: only looks
  - `reversible`: changes something you can change back
  - `sensitive`: deletes, sends, restarts, account or system changes. Rory asks out loud first, every time
- **Read the state back if you can**, and return `verified`. Then "done" means done.
- **Several actions in one tool?** Name the argument `action` and use `reads=(...)` for those that only look and `asks=(...)` for those that need a yes.
- **Say when it can't work here.** Pass `available=`, a function that says whether the tool works right now.

Try it without a microphone:

```bash
python3 -m voicepilot.cli say "turn the desk lamp on"
```

### Tools that ship with Rory

These live in `voicepilot/capabilities/__init__.py` with the `@cap` decorator, next to the others. A tool in a new group also needs a line in `GROUPS`. Add a task for it to `voicepilot/bench/sim_tasks.py`, run the benchmark before and after ([benchmarks](benchmarks.md)), because a new tool can confuse the model about the old ones, and write the list again with `python3 -m voicepilot.cli tools > docs/tools.md`.

### Lower-level tools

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
- **Language.** Everything is English today: the Whisper `.en` model, the Vosk model, the Piper voice, the prompts, and the regexes in the fast path. A different language means changing all of those. I haven't tried.
- **Voice out.** `voice/tts.py` runs Piper as a subprocess and plays the result. Replace `speak()` with anything that can say a sentence and be cancelled.

## Contribute it back

If it works for other people, open a pull request. See [CONTRIBUTING.md](../CONTRIBUTING.md).
