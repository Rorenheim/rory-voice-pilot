"""Ollama client. Streams every answer so a cancelled task stops generation at once.

Memory policy: the text model stays loaded for config "llm_keep_alive" (3 min) after the
last call, so follow-up commands skip the load. The vision model is loaded only by the
screen agent and unloaded when its task ends. release_all() drops everything."""

import json
import logging
import re
import urllib.request

from voicepilot.core import config
from voicepilot.skills import games
from voicepilot.control import session

log = logging.getLogger("voicepilot")

def _post(path: str, body: dict, timeout: float) -> dict:
    cfg = config.load()
    request = urllib.request.Request(
        cfg["ollama_url"].rstrip("/") + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _json_from_text(text: str) -> str:
    """Pull the last JSON object out of leftover thinking, if the model hid the answer there."""
    blob = re.sub(r"</?think>", "", text or "", flags=re.I)
    start = blob.rfind("{")
    end = blob.rfind("}")
    if start < 0 or end <= start:
        return ""
    candidate = blob[start:end + 1].strip()
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError:
        return ""
    return candidate if isinstance(data, dict) else ""


def _stream(body: dict, timeout: float) -> tuple[str, str, str]:
    """POST /api/chat with stream=true. Returns (content, thinking, done_reason).
    Closing the response (on cancel) makes Ollama stop generating."""
    from voicepilot.core.tasks import current_token

    token = current_token()
    token.check()
    cfg = config.load()
    request = urllib.request.Request(
        cfg["ollama_url"].rstrip("/") + "/api/chat",
        data=json.dumps(dict(body, stream=True)).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    content, thinking, reason = [], [], ""
    response = urllib.request.urlopen(request, timeout=timeout)
    remove = token.on_cancel(response.close)
    try:
        for line in response:
            token.check()
            if not line.strip():
                continue
            part = json.loads(line)
            message = part.get("message") or {}
            content.append(message.get("content") or "")
            thinking.append(message.get("thinking") or "")
            if part.get("done"):
                reason = part.get("done_reason") or ""
                break
    except (OSError, ValueError):
        token.check()  # a cancel closed the stream: raise Cancelled, not a network error
        raise
    finally:
        remove()
        response.close()
    return "".join(content), "".join(thinking), reason


def keep_alive_for(model: str) -> str | int:
    cfg = config.load()
    if model and model == str(cfg.get("vision_model") or "") and model not in (action_model(), agent_model()):
        return "2m"  # between screen-agent steps; the agent unloads it when the task ends
    return cfg.get("llm_keep_alive", "3m")


TEXT_CTX = 4096  # one context size for the text model: Ollama reloads it if this changes


def _options(model: str, use_gpu: bool, num_ctx: int) -> dict:
    """Load-relevant options. They must match between calls or Ollama reloads the model."""
    if model == agent_model():
        from voicepilot.agent.model import CTX

        num_ctx = CTX  # one size for every role sharing this model, so it loads once
    elif model == action_model():
        num_ctx = TEXT_CTX
    options = {"temperature": 0, "num_ctx": int(num_ctx)}
    if not use_gpu:
        options["num_gpu"] = 0  # every layer on the CPU; VRAM untouched
        options["num_thread"] = int(config.load()["cpu_threads_in_game"])
    return options


def prewarm(use_gpu: bool) -> None:
    """Load the text model in the background while the user is still speaking."""
    import threading

    model = action_model()
    body = {"model": model, "keep_alive": keep_alive_for(model),
            "options": _options(model, use_gpu, TEXT_CTX)}

    def run():
        try:
            _post("/api/generate", body, 60)
        except Exception as exc:  # warming is best effort
            log.debug("llm prewarm failed: %s", exc)

    threading.Thread(target=run, daemon=True, name="llm-prewarm").start()


def chat(model: str, messages: list[dict], schema: dict, use_gpu: bool, timeout: float = 120,
         keep_alive: int | str | None = None, num_ctx: int = 2048, num_predict: int = 1536,
         attempts: int = 2) -> dict:
    from voicepilot import cloud

    if cloud.takes(images=any(m.get("images") for m in messages)):
        try:
            return cloud.json_call(messages, schema, num_predict=num_predict, timeout=timeout)
        except cloud.CloudError as error:
            if not cloud.fallback_local():
                raise RuntimeError(str(error)) from error
            log.warning("cloud call failed, using the local model: %s", error)
    body = {
        "model": model,
        "messages": messages,
        "format": schema,
        "think": False,
        "keep_alive": keep_alive_for(model) if keep_alive is None else keep_alive,
        "options": _options(model, use_gpu, num_ctx),
    }
    if model != action_model():
        num_predict = max(int(num_predict), 1024)  # some vision models think first even with think=false
    body["options"]["num_predict"] = int(num_predict)  # some models still "think" first; keep that bounded
    log.info("llm: model=%s gpu=%s keep_alive=%s", model, use_gpu, body["keep_alive"])
    content = ""
    for _attempt in range(max(1, int(attempts))):
        raw, thinking, reason = _stream(body, timeout)
        raw, thinking = raw.strip(), thinking.strip()
        content = re.sub(r"<think>.*?</think>", "", raw, flags=re.S | re.I).strip()
        if not content or content == "{}":
            content = _json_from_text(raw) or _json_from_text(thinking) or _json_from_text(raw + "\n" + thinking)
        if content and content != "{}":
            break
        log.warning("llm gave an empty answer (%s); retrying", reason)
    if not content or content == "{}":
        raise RuntimeError("the language model gave an empty answer")
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        log.warning("llm returned bad JSON: %s", content[:300])
        recovered = {}
        for key in ("action", "game", "text", "goal", "app", "target", "contact", "key", "scene", "reason"):
            found = re.search(rf'"{key}"\s*:\s*"([^"]*)"', content)
            if found:
                recovered[key] = found.group(1)
        for key in ("x", "y", "x2", "y2", "amount"):
            found = re.search(rf'"{key}"\s*:\s*(-?\d+)', content)
            if found:
                recovered[key] = int(found.group(1))
        if recovered.get("action"):
            return recovered
        summary = re.search(r'"summary"\s*:\s*"(.*)', content, re.S)
        if summary:
            text = summary.group(1)
            text = text.rsplit('"', 1)[0] if text.endswith('"') or '",' in text[-4:] else text
            text = text.replace('\\"', '"').replace("\\n", " ").strip()
            if text:
                return {"summary": text}
        raise RuntimeError("the language model gave an unreadable answer")
    return data if isinstance(data, dict) else {}


def unload(model: str) -> None:
    """Make sure a model is out of memory (used when a run is cancelled mid-way)."""
    if not model:
        return
    try:
        _post("/api/generate", {"model": model, "keep_alive": 0}, 10)
    except Exception:
        pass


def release_all() -> None:
    """Drop every model Rory uses (Rory switched off, or a game needs the memory)."""
    cfg = config.load()
    for model in {str(cfg.get(k) or "").strip() for k in ("llm_model", "vision_model", "agent_model")}:
        unload(model)


unload_all = release_all


def constrained() -> bool:
    """True while a game is running or Game Mode (Gamescope) is the live session."""
    if games.game_running():
        return True
    try:
        return session.session() == "gamescope"
    except Exception:
        return False


def agent_model() -> str:
    """Multi-step, screen and repair work: the stronger (vision) model the user picked."""
    cfg = config.load()
    return str(cfg.get("agent_model") or cfg.get("vision_model") or action_model())


def vision_model() -> str:
    """Screenshot looks only. Kept off the 4B action path."""
    cfg = config.load()
    return str(cfg.get("vision_model") or "qwen3.5:4b")


_sees: dict[str, bool] = {}


def can_see(model: str) -> bool:
    """Whether Ollama says this model takes pictures."""
    if model not in _sees:
        import json as _json
        import urllib.request as _url

        request = _url.Request(config.load()["ollama_url"].rstrip("/") + "/api/show", _json.dumps({"model": model}).encode(),
                               {"Content-Type": "application/json"})
        try:
            with _url.urlopen(request, timeout=3) as response:
                _sees[model] = "vision" in (_json.load(response).get("capabilities") or [])
        except Exception:  # noqa: BLE001 - not known now: ask again next time
            return False
    return _sees[model]


def installed_models() -> list[str]:
    import json as _json
    import urllib.request as _url

    try:
        with _url.urlopen(config.load()["ollama_url"].rstrip("/") + "/api/tags", timeout=3) as response:
            return sorted(m["name"] for m in _json.load(response).get("models") or [])
    except Exception:  # noqa: BLE001
        return []


def action_model() -> str:
    """Intent and planning stay on the small model."""
    cfg = config.load()
    return str(cfg.get("llm_model") or "qwen3.5:4b")


PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "steps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["steps"],
}


def plan(goal: str, running: str, use_gpu: bool) -> list[str]:
    """Write a short action list before any screenshot."""
    data = chat(
        action_model(),
        [
            {"role": "system", "content":
             "Write a short action list for a PC voice assistant. "
             "Return JSON {\"steps\": [\"...\", \"...\"]}. "
             "Use 2 to 6 short steps. Last step is done. "
             "Known Steam menus do not need screenshots: open settings, select Controller, open Library. "
             "In a game, a step can be open the pause menu or select Options. "
             f"Running game: {running or 'none'}"},
            {"role": "user", "content": goal},
        ],
        PLAN_SCHEMA,
        use_gpu,
        timeout=45,
        num_ctx=2048,
        num_predict=200,
    )
    steps = []
    for item in data.get("steps") or []:
        text = str(item or "").strip()
        if text:
            steps.append(text)
    return steps[:6]


PICK_SCHEMA = {
    "type": "object",
    "properties": {"index": {"type": "integer"}},
    "required": ["index"],
}


def pick_game(said: str, options: list[dict], use_gpu: bool) -> int:
    """Index into options of the game the user meant, or -1."""
    cfg = config.load()
    listing = "\n".join(f"{i}: {g['name']}" for i, g in enumerate(options))
    data = chat(
        cfg["llm_model"],
        [
            {"role": "system", "content": "Pick the game the user meant from the numbered list. "
             "Speech recognition may have misheard the name. Choose the closest match. "
             "Answer -1 only if none of the names are related."},
            {"role": "user", "content": f"User said: {said}\n\n{listing}"},
        ],
        PICK_SCHEMA,
        use_gpu,
        timeout=60,
    )
    try:
        index = int(data.get("index", -1))
    except (TypeError, ValueError):
        return -1
    return index if 0 <= index < len(options) else -1
