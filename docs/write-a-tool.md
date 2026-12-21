# Write a tool

For anyone who wants Rory to do something new. You need a little Python. You don't need to fork Rory or read its code.

## The shortest one

Put a file in `~/.config/voice-pilot/tools/`:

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

## What a tool returns

| Key | Meaning |
|---|---|
| `ok` | whether it worked |
| `verified` | `True`: you read the state back. `None` or missing: accepted, but nothing reports it |
| `message` | for a tool that looks something up: the answer, in words |
| `error` | on failure: why, in words a person can hear |

`voicepilot.sdk` is the stable part. Everything else in the package may change between versions.

## What makes a tool work with a small model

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

## Try it without a microphone

```bash
python3 -m voicepilot.cli say "turn the desk lamp on"
```

## Why this can't hurt the core

- A tool that raises an error or is broken at import is skipped and shown in `doctor`. Rory starts anyway.
- It can't take the name of a built-in tool.
- When there are many extra tools, each request is offered only the few that fit, so yours don't confuse the model about the others.
- `sensitive` tools always ask, also when a plan holds several steps.

It is still a program running with your rights: that protects Rory from mistakes, not you from bad code.
