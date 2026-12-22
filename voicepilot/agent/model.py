"""The agent's model calls: Ollama /api/chat with native tool calling, cancellable, or a cloud model."""

from __future__ import annotations

import copy
import json
import logging
import re
import urllib.error
import urllib.request

from voicepilot.core import config, llm
from voicepilot.core.tasks import abandonable

log = logging.getLogger("voicepilot")
CTX = 8192
_task_model: str | None = None  # set per task by the loop: a bigger model on the desktop when no game runs
_task_ctx = CTX


def use(name: str | None, ctx: int = CTX) -> None:
    global _task_model, _task_ctx
    _task_model, _task_ctx = name, ctx


def current() -> str:
    return _task_model or llm.agent_model()


def _gpu() -> bool:
    mode = str(config.load().get("inference") or "auto")
    if mode != "auto":
        return mode != "cpu"
    try:  # auto: next to a game only if there is enough memory for both
        from voicepilot.core import hardware
        from voicepilot.skills import games

        return not games.running() or hardware.fits(current(), in_game=True)
    except Exception:  # noqa: BLE001
        return True


class ModelError(RuntimeError):
    """The local model's server refused a request; the text says why."""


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


def _post(body: dict, timeout: float) -> dict:
    url = config.load()["ollama_url"].rstrip("/") + "/api/chat"
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        refused = _refused(error, body["model"])
        if error.code != 400 or not isinstance(body.get("format"), dict):
            raise refused from error
    # A schema it can't turn into a grammar. Leave out the one choice it names and ask again; if it names none,
    # plain JSON still answers, and the callers check what comes back.
    smaller = _without_refused(body["format"], str(refused))
    return _post({**body, "format": smaller or "json"}, timeout)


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


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None,
         num_predict: int = 700, timeout: float = 120, local: bool = False) -> dict:
    """One model turn. Returns {"content": str, "tool_calls": [{"name", "arguments"}]}.
    With a cloud provider set and signed in (config "cloud"), the turn runs there instead."""
    from voicepilot import cloud

    pictures = any(m.get("images") for m in messages)
    if not local and cloud.active() and (not pictures or cloud.takes(images=True)):
        try:
            return cloud.chat(messages, tools, schema, num_predict, timeout)
        except cloud.CloudError as error:
            if not cloud.fallback_local():
                raise
            log.warning("cloud agent failed, using the local model for this turn: %s", error)
    options = {"temperature": 0, "num_ctx": _task_ctx, "num_predict": num_predict}
    if not _gpu():
        options.update(num_gpu=0, num_thread=int(config.load().get("cpu_threads_in_game") or 6))
    body = {"model": current(), "messages": messages, "stream": False, "think": False,
            "keep_alive": config.load().get("llm_keep_alive", "3m"), "options": options}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    data = abandonable(_post, body, timeout)
    message = data.get("message") or {}
    from voicepilot.train import record

    record.write(body, message)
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
    return {"content": (message.get("content") or "").strip(), "tool_calls": calls}


def json_call(messages: list[dict], schema: dict, num_predict: int = 500, local: bool = False) -> dict:
    out = chat(messages, schema=schema, num_predict=num_predict, local=local)
    try:
        return json.loads(out["content"] or "{}")
    except ValueError:
        log.warning("agent model returned non-JSON: %r", out["content"][:200])
        return {}


def choose(snap: dict) -> None:
    """Bigger model and context on the desktop with no game running; the small one while gaming."""
    from voicepilot.core import config

    cfg = config.load()
    gaming = bool(snap.get("running_game")) or snap.get("session") == "gamescope"
    big = str(cfg.get("agent_model_desktop") or "").strip()
    if big and not gaming:
        from voicepilot.core import hardware

        big = big if hardware.fits(big) else ""
    use(None if gaming or not big else big, 8192)
