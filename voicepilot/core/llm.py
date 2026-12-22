"""The one gateway to language models: which model answers, on this PC or in the cloud, and what happens when it can't.

Callers name a role, not a model:
  agent   planning, checking and wording answers; the user's agent model, or the larger desktop one when it fits
  quick   small text jobs (picking a name from a list); the quick-commands model
  eyes    looking at a screenshot; the agent's model when it can see, else the vision model
A cloud provider takes a call when the user's cloud settings allow that role (see in_cloud). When it fails and
"fall back to the local model" is on, the same call runs here, and so do the next ones until it is worth another try.

Every local answer is streamed, so cancelling a task stops the generation at once. Models stay loaded for
"llm_keep_alive" after the last call; release_all() drops them.
"""

from __future__ import annotations

import copy
import json
import logging
import math
import re
import threading
import time
import urllib.error
import urllib.request

from voicepilot.control import session
from voicepilot.core import config, health
from voicepilot.core.tasks import abandonable, current_token
from voicepilot.skills import games

log = logging.getLogger("voicepilot")
DEFAULT = "qwen3.5:4b"
CLOUD = "cloud model"  # its name in core/health.py
CTX = 8192        # one context size for everything the agent's model does: Ollama reloads a model when this changes
QUICK_CTX = 4096  # the quick model, when it is a different one
_task_model: str | None = None  # set per task by choose(): a bigger model on the desktop when no game runs


class ModelError(RuntimeError):
    """No model could answer; the text says why, in words for the user."""


# ---- which model -------------------------------------------------------------------------------------------
def _setting(name: str) -> str:
    return str(config.load().get(name) or "").strip()


def action_model() -> str:
    return _setting("llm_model") or DEFAULT


def vision_model() -> str:
    return _setting("vision_model") or DEFAULT


def agent_model() -> str:
    return _setting("agent_model") or vision_model()


def current() -> str:
    """The agent's model for the task that is running."""
    return _task_model or agent_model()


def use(name: str | None) -> None:
    global _task_model
    _task_model = name


def choose(snap: dict) -> None:
    """Per task: the bigger model on the desktop when the user switched it on and it fits, else the small one."""
    big = _setting("agent_model_desktop") if config.load().get("bigger_model") else ""
    if big and not snap.get("running_game") and snap.get("session") != "gamescope":
        from voicepilot.core import hardware

        use(big if hardware.fits(big) else None)
    else:
        use(None)


def for_role(role: str) -> str:
    if role == "quick":
        return action_model()
    if role == "eyes" and not can_see(current()):
        return vision_model()
    return current()


def _on_gpu(name: str, pictures: bool = False) -> bool:
    cfg = config.load()
    mode = str(cfg.get("inference") or "auto")
    if mode != "auto":
        return mode != "cpu"
    try:  # auto: next to a game only if there is enough memory for both
        from voicepilot.core import hardware

        if not games.running():
            return True
        # Looking at a menu happens while the game waits, so the user may lend the card to it for a moment.
        return bool(pictures and cfg.get("vision_gpu_in_game")) or hardware.fits(name, in_game=True)
    except Exception:  # noqa: BLE001
        return True


def _options(name: str, pictures: bool = False) -> dict:
    """What decides how a model is loaded. The same for every call to it, or Ollama loads it again."""
    options = {"temperature": 0, "num_ctx": CTX if name in (current(), agent_model(), vision_model()) else QUICK_CTX}
    if not _on_gpu(name, pictures):
        options.update(num_gpu=0, num_thread=int(config.load().get("cpu_threads_in_game") or 6))
    return options


def constrained() -> bool:
    """True while a game is running or Game Mode (Gamescope) is the live session."""
    if games.game_running():
        return True
    try:
        return session.session() == "gamescope"
    except Exception:  # noqa: BLE001
        return False


# ---- asking ------------------------------------------------------------------------------------------------
_cloud_settings: dict = {}
_seen_here: tuple[float, str, bool] = (0.0, "", False)


def _here() -> bool:
    """Whether the local model can answer. The many small choices (role "small": yes or no, which one, which control)
    stay with it even when a cloud model plans: a cloud turn takes seconds, and it doesn't say how sure it is."""
    global _seen_here
    when, name, there = _seen_here
    if name != current() or time.monotonic() - when > 60:
        try:
            there = current() in installed_models()
        except Exception:  # noqa: BLE001 - not running: the cloud model answers these too
            there = False
        _seen_here = (time.monotonic(), current(), there)
    return there


def in_cloud(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, num_predict: int = 700,
             timeout: float = 120, role: str = "agent") -> dict | None:
    """The turn from the cloud model. None: this one is for the local model (nothing set up, the user's settings keep
    this kind of call here, or the cloud model is down and may be stood in for)."""
    global _cloud_settings
    from voicepilot import cloud

    pictures = any(m.get("images") for m in messages)
    if role == "small" and cloud.active() and _here():
        return None
    if not (cloud.takes(images=pictures) if pictures or role == "quick" else cloud.active()):
        return None
    if dict(cloud.settings()) != _cloud_settings:  # other settings, other chances
        _cloud_settings = dict(cloud.settings())
        health.clear(CLOUD)
    if cloud.fallback_local() and not health.usable(CLOUD):
        return None
    try:
        out = cloud.chat(messages, tools, schema, num_predict, timeout)
    except cloud.CloudError as error:
        health.failed(CLOUD, str(error))
        if not cloud.fallback_local():
            raise
        log.info("using the local model for this turn")
        return None
    health.worked(CLOUD)
    return out


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, num_predict: int = 700,
         timeout: float = 120, local: bool = False, role: str = "agent") -> dict:
    """One model turn. Returns {"content": str, "tool_calls": [{"name", "arguments"}], "cut": bool}.
    local=True keeps it on this PC, whatever the cloud settings say."""
    out = None if local else in_cloud(messages, tools, schema, num_predict, timeout, role)
    if out is not None:
        return out
    pictures = any(m.get("images") for m in messages)
    name = for_role(role)
    body = {"model": name, "messages": messages, "think": False,
            "keep_alive": config.load().get("llm_keep_alive", "3m"),
            "options": {**_options(name, pictures), "num_predict": int(num_predict)}}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    data = abandonable(_post, body, timeout, current_token())
    message = data.get("message") or {}
    from voicepilot.train import record

    record.write(body, message)
    return {"content": _answer_part(message), "tool_calls": _calls(message), "cut": data.get("done_reason") == "length"}


def json_call(messages: list[dict], schema: dict, num_predict: int = 500, local: bool = False, role: str = "agent",
              timeout: float = 120) -> dict:
    """A turn that must answer in JSON. {} when the model answered, but not with anything readable."""
    from voicepilot import cloud
    from voicepilot.cloud.convert import parse_json

    out = chat(messages, schema=schema, num_predict=num_predict, timeout=timeout, local=local, role=role)
    data = parse_json(out["content"])
    if data is not None:
        return data
    log.warning("the model gave no readable answer (cut short: %s): %r", out.get("cut"), out["content"][:200])
    if out.get("cut") or not out["content"]:  # it ran out of room, or thought instead of answering
        out = chat(messages, schema=schema, num_predict=max(1024, num_predict * 3), timeout=timeout,
                   local=local or cloud.fallback_local(), role=role)
        data = parse_json(out["content"])
    return data or {}


LETTERS = "ABCDEFGHIJKLMNOP"


def pick(system: str, user: str, n: int, role: str = "small", timeout: float = 60) -> list[float]:
    """Which of n lettered options (A, B, ...) the model picks, as a probability for each: how sure it is comes free
    with the answer. All zeros when it gave none of the letters."""
    letters = LETTERS[:n]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    out = in_cloud(messages, None, {"type": "object", "properties": {"choice": {"type": "string", "enum": list(letters)}},
                                    "required": ["choice"], "additionalProperties": False}, 30, timeout, role)
    if out is not None:  # a cloud model answers without telling how sure it was
        from voicepilot.cloud.convert import parse_json

        said = str((parse_json(out["content"]) or {}).get("choice") or "")
        return [float(c == said) for c in letters]
    name = for_role(role)
    body = {"model": name, "messages": messages, "think": False, "keep_alive": config.load().get("llm_keep_alive", "3m"),
            "options": {**_options(name), "num_predict": 1}, "logprobs": True, "top_logprobs": 20}
    return _letters(abandonable(_post, body, timeout, current_token()), n)


def _letters(data: dict, n: int) -> list[float]:
    letters = LETTERS[:n]
    found = dict.fromkeys(letters, 0.0)
    for row in (data.get("logprobs") or [{}])[0].get("top_logprobs") or []:
        letter = str(row.get("token") or "").strip().upper()
        if letter in found:
            found[letter] += math.exp(float(row.get("logprob") or -99))
    total = sum(found.values())
    if not total:  # this Ollama tells no probabilities: the letter itself
        said = _answer_part(data.get("message") or {})[:1].upper()
        return [float(c == said) for c in letters]
    return [p / total for p in found.values()]


_DECIDER = ("You are a careful decision assistant. Use the state and decision schema in the user message to make the requested "
            "decisions. For every field, choose exactly one answer symbol (e.g. A, B, C, ...) from its listed options and return "
            "one valid JSON object mapping each field name to its chosen symbol. Use the field names and symbols exactly as "
            "given. Do not include explanations, Markdown, or extra text.")


def decide(state: str, question: str, options: list[str]) -> list[float]:
    """How likely each option is the right answer. A decision model (Intern-Decision, config `decision_model`) answers in the
    layout it was trained on; without one the agent model picks a letter."""
    from voicepilot import cloud

    name = str(config.load().get("decision_model") or "")
    if not name or cloud.active():
        lines = "\n".join(f"{LETTERS[i]}: {o}" for i, o in enumerate(options))
        return pick(f"{question} Answer with the letter only.", f"{state}\n\n{lines}", len(options))
    lines = "\n".join(f"    {LETTERS[i]} = {i}: {o}" for i, o in enumerate(options))
    said = ("Return one answer for every field using the supplied answer symbols.\n\n## State\n" + json.dumps(state, ensure_ascii=False)
            + f"\n## Decision schema\nanswer: {question}\n{lines}")
    body = {"model": name, "messages": [{"role": "system", "content": _DECIDER}, {"role": "user", "content": said},
                                        {"role": "assistant", "content": '{\n    "answer": "'}],
            "think": False, "keep_alive": config.load().get("llm_keep_alive", "3m"),
            "options": {**_options(name), "num_predict": 1}, "logprobs": True, "top_logprobs": 20}
    return _letters(abandonable(_post, body, 60, current_token()), len(options))


def _answer_part(message: dict) -> str:
    """The answer without the thinking some models put around it, or hide it in."""
    text = re.sub(r"<think>.*?</think>", "", message.get("content") or "", flags=re.S | re.I)
    text = re.sub(r"</?think>", "", text, flags=re.I).strip()
    if text or message.get("tool_calls"):
        return text
    thought = message.get("thinking") or ""
    return thought[thought.rfind("{"):].strip() if "{" in thought else ""


def _calls(message: dict) -> list[dict]:
    calls = []
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        calls.append({"name": fn.get("name", ""), "arguments": args if isinstance(args, dict) else {}})
    return calls


def pick_game(said: str, options: list[dict]) -> int:
    """Index into options of the game the user meant, or -1."""
    listing = "\n".join(f"{i}: {g['name']}" for i, g in enumerate(options))
    data = json_call(
        [{"role": "system", "content": "Pick the game the user meant from the numbered list. "
          "Speech recognition may have misheard the name. Choose the closest match. "
          "Answer -1 only if none of the names are related."},
         {"role": "user", "content": f"User said: {said}\n\n{listing}"}],
        {"type": "object", "properties": {"index": {"type": "integer"}}, "required": ["index"]},
        num_predict=20, role="quick", timeout=60)
    try:
        index = int(data.get("index", -1))
    except (TypeError, ValueError):
        return -1
    return index if 0 <= index < len(options) else -1


# ---- Ollama ------------------------------------------------------------------------------------------------
def _request(path: str, body: dict | None, timeout: float):
    url = config.load()["ollama_url"].rstrip("/") + path
    return urllib.request.urlopen(urllib.request.Request(
        url, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"}),
        timeout=timeout)


def _post(body: dict, timeout: float, token=None) -> dict:
    """/api/chat, streamed and put back together. Closing the connection (on cancel) stops the generation."""
    token = token or current_token()
    try:
        response = _request("/api/chat", {**body, "stream": True}, timeout)
    except urllib.error.HTTPError as error:
        refused = _refused(error, body["model"])
        if error.code != 400 or not isinstance(body.get("format"), dict):
            raise refused from error
        # A schema it can't turn into a grammar. Leave out the one choice it names and ask again; if it names none,
        # plain JSON still answers, and the callers check what comes back.
        return _post({**body, "format": _without_refused(body["format"], str(refused)) or "json"}, timeout, token)
    except TimeoutError as error:
        raise ModelError("the local model took too long to answer") from error
    except OSError as error:
        raise ModelError("the local model isn't running. Start Ollama, or pick a cloud model in Settings") from error
    text, thinking, calls, reason, chances = [], [], [], "", []
    remove = token.on_cancel(response.close)
    try:
        for line in response:
            token.check()
            if not line.strip():
                continue
            part = json.loads(line)
            if part.get("error"):
                raise ModelError(f"the local model stopped: {str(part['error'])[:300]}")
            message = part.get("message") or {}
            text.append(message.get("content") or "")
            thinking.append(message.get("thinking") or "")
            calls += message.get("tool_calls") or []
            chances += part.get("logprobs") or []
            if part.get("done"):
                reason = part.get("done_reason") or ""
                break
    except TimeoutError as error:
        raise ModelError("the local model took too long to answer") from error
    except (OSError, ValueError, AttributeError) as error:
        token.check()  # a cancel closed the connection: that is Cancelled, not an error
        raise ModelError("the connection to the local model broke off") from error
    finally:
        remove()
        response.close()
    return {"message": {"content": "".join(text), "thinking": "".join(thinking), "tool_calls": calls},
            "done_reason": reason, "logprobs": chances}


def _refused(error: urllib.error.HTTPError, name: str) -> ModelError:
    try:
        text = error.read().decode("utf-8", "replace")
        why = str(json.loads(text).get("error") or text)
    except (ValueError, OSError, AttributeError):
        why = ""
    log.warning("ollama refused %s: %s %s", name, error.code, why[:600])
    if error.code == 404:
        return ModelError(f"the local model {name} isn't installed. Pick another one in Settings, or run: ollama pull {name}")
    return ModelError(f"the local model didn't accept the request ({' '.join(why.split())[:300] or error.code})")


def _without_refused(schema: dict, why: str) -> dict | None:
    """The schema minus the "anyOf" choice (one tool, for the planner) that the error points to."""
    found = re.search(r"#((?:/[^/\s:]+)*?)/anyOf/(\d+)", why)
    if not found:
        return None
    schema = copy.deepcopy(schema)
    at = schema
    try:
        for key in found.group(1).split("/")[1:]:
            at = at[int(key)] if isinstance(at, list) else at[key]
        gone = at["anyOf"].pop(int(found.group(2)))
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if not at["anyOf"]:
        return None
    log.warning("left out of this plan, its schema was refused: %s",
                ((gone.get("properties") or {}).get("tool") or {}).get("enum") or "one choice")
    return schema


# ---- loading and unloading ---------------------------------------------------------------------------------
def prewarm() -> None:
    """Load the agent's model in the background while the user is still speaking."""
    from voicepilot import cloud

    if cloud.active():
        return
    name = current()
    body = {"model": name, "keep_alive": config.load().get("llm_keep_alive", "3m"), "options": _options(name)}

    def run():
        try:
            _request("/api/generate", body, 60).read()
        except Exception as exc:  # noqa: BLE001 - warming is best effort
            log.debug("llm prewarm failed: %s", exc)

    threading.Thread(target=run, daemon=True, name="llm-prewarm").start()


def unload(name: str) -> None:
    if not name:
        return
    try:
        _request("/api/generate", {"model": name, "keep_alive": 0}, 10).read()
    except Exception:  # noqa: BLE001
        pass


def release_all() -> None:
    """Drop every model Rory uses (Rory switched off, or a game needs the memory)."""
    for name in {_setting(k) for k in ("llm_model", "vision_model", "agent_model", *(("agent_model_desktop",) if config.load().get("bigger_model") else ()))} | {current()}:
        unload(name)


_sees: dict[str, bool] = {}


def can_see(name: str) -> bool:
    """Whether Ollama says this model takes pictures."""
    if name not in _sees:
        try:
            with _request("/api/show", {"model": name}, 3) as response:
                _sees[name] = "vision" in (json.load(response).get("capabilities") or [])
        except Exception:  # noqa: BLE001 - not known now: ask again next time
            return False
    return _sees[name]


def installed_models() -> list[str]:
    try:
        with _request("/api/tags", None, 3) as response:
            return sorted(m["name"] for m in json.load(response).get("models") or [])
    except Exception:  # noqa: BLE001
        return []
