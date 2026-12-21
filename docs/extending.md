# Building on Rory

Rory is a small set of parts you can take apart. This page shows the three changes people will most likely want. I checked that the first example registers and runs. The rest I wrote from reading the code, not by trying it.

## Add a tool Rory can use

A tool is a Python function with a name, a description the model reads, a JSON-schema for its arguments, and a permission class.

The simplest place is `voicepilot/capabilities/__init__.py`. Tools there are the only ones the model is offered.

```python
from voicepilot.capabilities import cap, S, B, enum

@cap("lights", "system",                       # name, group
     "Turn the living-room lights on or off.", # what the model reads. Be plain and specific.
     {"state": enum("on", "off")},             # arguments
     ["state"],                                # required
     "reversible")                             # permission
def _lights(state):
    # do the thing, then return a small dict. Always include "ok".
    ok = my_light_api(state)
    return {"ok": ok, "state": state}
```

Rules that make a tool work well with a 4B model:

- **One tool per thing a person would say.** Not one tool per API call.
- **Descriptions are the prompt.** Say what it does and when not to use it ("not a game: use game_close").
- **Return little.** The model sees the result on every later turn. Keep it to what it needs.
- **Return `ok: false` and a plain reason** when it fails. The model reads it and tries something else, or tells you.
- **Pick the permission honestly.**
  - `read`: only looks
  - `reversible`: changes something you can change back
  - `sensitive`: deletes, sends, restarts, account or system changes. Rory asks out loud first, every time
- **Add a check if you can.** A `verify(args, result) -> (ok, observed)` that re-reads the real state means Rory only says "done" when it is. Registering through `voicepilot.agent.tools.tool` accepts `verify=` and `available=` (a function that says whether the tool works right now). Capabilities can use the same fields through the lower-level `Tool` class.
- **Say when it can't work here.** Return `unsupported(reason)`, as the other capabilities do on the wrong session type.

A tool in a **new group** also needs an entry in `GROUPS` at the top of the same file, with a one-line description. The model chooses groups from those lines, so they matter.

Check it:

```bash
python3 -c "from voicepilot import capabilities as c; print(c.call('lights', state='on'))"   # no model involved
python3 -m voicepilot.cli say "turn the lights on"                                             # the whole path
```

Then run the unit tests and the held-out benchmark ([benchmarks](benchmarks.md)). A new tool can confuse the model about the old ones. Measure before and after.

### Lower-level tools

Anything in `voicepilot/integrations/` or `voicepilot/adapters/` registers with `@tool(name, domain, description, params, required, permission, verify, available)` from `voicepilot/agent/tools.py`. These are not shown to the model directly. A capability calls them with `call("tool_name", ...)`. Use this layer for the raw operations and the capability layer for the sentence-sized ones. If you add a new integration module, add it to the list in `load()` at the bottom of `agent/tools.py`.

`voicepilot/adapters/deadlock.py` is a complete example of a per-game adapter: it reads and writes that game's own audio settings, backs up the file first, and says what it can't do.

## Use your own front end

The service has a local HTTP API (`api/server.py`) on `127.0.0.1:39242`. Port and token are in `$XDG_RUNTIME_DIR/voice-pilot.json`.

```bash
python3 -m voicepilot.cli api status
```

The Decky plugin (`decky-plugin/main.py`) is about 260 lines and a good template: read the state file, `POST /api/<method>` with `X-VP-Token`, show the result. Anything that can make a local HTTP request can drive Rory: a phone app on your network (behind your own tunnel), a stream deck, a different overlay.

The progress pill (`hud/`) listens on a unix socket for JSON lines like `{"stage": "thinking", "title": "open cuphead", "step": 1, "steps": 3}`. You can replace it by writing something else that reads the same socket.

## Change the model, the wake word or the voice

- **Model.** `core/llm.py` talks to Ollama's `/api/chat`. To use another server, change `_post` and `chat` there and keep the same JSON-schema output. The agent only needs: messages in, tool calls or schema-shaped JSON out.
- **Wake word.** `voice/wake.py` has the phrases and a two-stage check. Pick a word that Vosk's small model can spell, or use sound-alikes, then let Whisper confirm.
- **Language.** Everything is English today: the Whisper `.en` model, the Vosk model, the Piper voice, the prompts, and the regexes in the fast path. A different language means changing all of those. I haven't tried.
- **Voice out.** `voice/tts.py` runs Piper as a subprocess and plays the result. Replace `speak()` with anything that can say a sentence and be cancelled.

## Contribute it back

If it works for other people, open a pull request. See [CONTRIBUTING.md](../CONTRIBUTING.md).
