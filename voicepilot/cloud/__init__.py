"""Cloud models for the main agent and screenshot calls, instead of the local Ollama model.

config "cloud": {"provider": "" | "anthropic" | "openai" | "codex", "model": "", "effort": "low",
                 "fallback_local": true}
  anthropic: Claude with an Anthropic Console API key.
  openai:    an OpenAI API key.
  codex:     a ChatGPT plan through the official Codex CLI (`codex login`).
  compatible: any server with the OpenAI chat format, at config cloud.base_url (cloud/compatible.py).
cloud.scope decides whether the small text calls go there too ("all") or stay on the local model ("agent").

chat() has the same contract as voicepilot.agent.model.chat: {"content": str, "tool_calls": [...]}."""

from __future__ import annotations

import json
import logging
import time

from voicepilot.cloud import keys, spend
from voicepilot.cloud.errors import CloudError
from voicepilot.core import config

log = logging.getLogger("voicepilot")
PROVIDERS = ("anthropic", "openai", "codex", "compatible")
LABELS = {"": "Local (Ollama)", "anthropic": "Claude (Anthropic API key)", "openai": "OpenAI (API key)",
          "codex": "ChatGPT plan (Codex CLI)", "compatible": "Other server (OpenAI format)"}
EFFORTS = ("", "low", "medium", "high")

__all__ = ["CloudError", "active", "chat", "json_call", "status", "use", "PROVIDERS", "LABELS"]


def _backend(provider: str):
    if provider == "anthropic":
        from voicepilot.cloud import anthropic_api as backend
    elif provider == "openai":
        from voicepilot.cloud import openai_api as backend
    elif provider == "codex":
        from voicepilot.cloud import codex as backend
    elif provider == "compatible":
        from voicepilot.cloud import compatible as backend
    else:
        raise CloudError(f"unknown cloud provider {provider!r}")
    return backend


def settings() -> dict:
    data = config.load().get("cloud")
    return data if isinstance(data, dict) else {}


def provider() -> str:
    value = str(settings().get("provider") or "").strip().lower()
    return value if value in PROVIDERS else ""


def model(name: str | None = None) -> str:
    name = name or provider()
    chosen = str(settings().get("model") or "").strip()
    return chosen or (_backend(name).DEFAULT_MODEL if name else "")


def ready(name: str) -> bool:
    if name == "compatible":  # a key is optional there
        return bool(settings().get("base_url") and settings().get("model"))
    if name in keys.ENV:
        return bool(keys.get(name))
    if name == "codex":
        from voicepilot.cloud import codex

        return codex.installed() and codex.signed_in()
    return False


def active() -> str:
    """The provider in use, or "" when the local model should answer (none picked, or not signed in)."""
    name = provider()
    return name if name and ready(name) else ""


def takes(images: bool = False) -> bool:
    """Whether the cloud model answers this call: screenshots only if allowed, small text calls only in scope "all"."""
    if not active():
        return False
    if images:
        return bool(settings().get("send_screenshots", True))
    return str(settings().get("scope") or "agent") == "all"


def fallback_local() -> bool:
    return bool(settings().get("fallback_local", True))


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None,
         num_predict: int = 700, timeout: float = 120) -> dict:
    """One model turn in the cloud. Raises CloudError when the provider can't answer."""
    from voicepilot.core.tasks import abandonable

    name = provider()
    if not name:
        raise CloudError("no cloud provider selected")
    if not settings().get("send_screenshots", True) and any(m.get("images") for m in messages):
        raise CloudError("screenshots stay on this PC (cloud.send_screenshots is off)")
    spend.check(name, model(name))
    backend = _backend(name)
    effort = str(settings().get("effort") or "")
    # Cloud models reason before answering; Rory's local num_predict budgets are too small for that.
    max_tokens = max(4096, int(num_predict) * 4)
    started = time.monotonic()
    args = (model(name), messages, tools, schema, max_tokens, max(float(timeout), 60.0), effort)
    if name == "codex":  # codex kills its own process on cancel
        out = backend.chat(*args)
    else:
        out = abandonable(backend.chat, *args)
    spend.add(name, args[0], out.pop("usage", None))
    log.info("cloud: %s %s %.1fs tools=%d calls=%d", name, args[0] or "(default)", time.monotonic() - started,
             len(tools or []), len(out.get("tool_calls") or []))
    return out


def json_call(messages: list[dict], schema: dict, num_predict: int = 500, timeout: float = 120) -> dict:
    from voicepilot.cloud import convert

    out = chat(messages, schema=schema, num_predict=num_predict, timeout=timeout)
    data = convert.parse_json(out["content"])
    if data is None:
        raise CloudError("the cloud model gave an unreadable answer")
    return data


def use(name: str, model_name: str | None = None, effort: str | None = None) -> dict:
    name = "" if name in ("", "local", "ollama", "off") else name
    if name and name not in PROVIDERS:
        raise ValueError(f"provider must be one of: local, {', '.join(PROVIDERS)}")
    changes: dict = {"provider": name}
    if model_name is not None:
        changes["model"] = model_name.strip()
    elif name != provider():
        changes["model"] = ""  # a model name belongs to one provider
    if name == "compatible" and not settings().get("base_url"):
        raise ValueError("set the server's address first: cloud set base_url https://...")
    if effort is not None:
        if effort not in EFFORTS:
            raise ValueError("effort must be low, medium, high or empty")
        changes["effort"] = effort
    config.update({"cloud": changes})
    return status()


OPTIONS = {"base_url": str, "scope": str, "send_screenshots": bool, "monthly_limit_usd": float, "fallback_local": bool,
           "price": dict}


def configure(**options) -> dict:
    """Change the other cloud settings (panel, API and `cli cloud set`)."""
    from voicepilot.cloud import compatible

    changes = {}
    for key, value in options.items():
        if key not in OPTIONS:
            raise ValueError("settings are: " + ", ".join(OPTIONS))
        if key == "base_url":
            value = compatible.check_url(str(value).strip()) if str(value or "").strip() else ""
        elif key == "scope" and value not in ("agent", "all"):
            raise ValueError("scope is agent or all")
        elif OPTIONS[key] is bool:
            value = value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "on", "yes")
        elif key == "monthly_limit_usd":
            value = float(value or 0)
            if not 0 <= value < 100000:
                raise ValueError("the limit is an amount in US dollars, 0 for none")
        elif key == "price" and value is not None:
            value = {k: float(value[k]) for k in ("input", "output")}
        changes[key] = value
    if changes:
        config.update({"cloud": changes})
    return status()


def status() -> dict:
    """What the settings panel shows. Never includes a key, only its last four characters."""
    from voicepilot.cloud import codex

    name = provider()
    providers = {}
    for p in keys.ENV:
        key = keys.get(p)
        providers[p] = {"label": LABELS[p], "key": keys.mask(key), "from_env": keys.from_env(p), "ready": bool(key),
                        "default_model": _backend(p).DEFAULT_MODEL}
    providers["compatible"]["ready"] = ready("compatible")
    has_codex = codex.installed()
    providers["codex"] = {"label": LABELS["codex"], "installed": has_codex,
                          "ready": has_codex and codex.signed_in(), "default_model": codex.DEFAULT_MODEL}
    return {
        "provider": name,
        "label": LABELS[name],
        "model": model(name) if name else "",
        "effort": str(settings().get("effort") or ""),
        "fallback_local": fallback_local(),
        "base_url": str(settings().get("base_url") or ""),
        "scope": str(settings().get("scope") or "agent"),
        "send_screenshots": bool(settings().get("send_screenshots", True)),
        "monthly_limit_usd": spend.limit(),
        "this_month": spend.month(),
        "active": bool(name and providers[name]["ready"]),
        "providers": providers,
    }


def test() -> dict:
    """One tool-call turn and one JSON call; returns timings (used by `cli cloud test`)."""
    spec = [{"type": "function", "function": {
        "name": "open_app", "description": "Open an app by name",
        "parameters": {"type": "object", "properties": {"app": {"type": "string"}}, "required": ["app"]}}}]
    started = time.monotonic()
    turn = chat([{"role": "system", "content": "You control a PC. Use a tool when one fits."},
                 {"role": "user", "content": "open steam"}], spec, num_predict=200, timeout=90)
    tool_s = time.monotonic() - started
    started = time.monotonic()
    data = json_call([{"role": "user", "content": "Reply with ok true."}],
                     {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}, 100, 90)
    return {"tool_turn": turn, "tool_s": round(tool_s, 2), "json": data,
            "json_s": round(time.monotonic() - started, 2)}


def describe(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)
