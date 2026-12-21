"""API keys for the cloud agent, in ~/.config/voice-pilot/cloud.json (mode 0600).

An environment variable (ANTHROPIC_API_KEY, OPENAI_API_KEY) wins over the saved key."""

from __future__ import annotations

import json
import os

from voicepilot.core import config

ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "compatible": "RORY_CLOUD_KEY"}


def _path() -> str:
    return os.path.join(config.CONFIG_DIR, "cloud.json")


def _read() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data: dict) -> None:
    os.makedirs(config.CONFIG_DIR, exist_ok=True)
    path = _path()
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.chmod(path + ".tmp", 0o600)
    os.replace(path + ".tmp", path)


def get(provider: str) -> str:
    env = ENV.get(provider)
    if env and os.environ.get(env, "").strip():
        return os.environ[env].strip()
    return str(_read().get(provider) or "").strip()


def from_env(provider: str) -> bool:
    env = ENV.get(provider)
    return bool(env and os.environ.get(env, "").strip())


def set(provider: str, key: str) -> None:  # noqa: A001 - module-level verb, used as keys.set
    if provider not in ENV:
        raise ValueError(f"{provider} does not use an API key")
    key = str(key or "").strip()
    if not key:
        raise ValueError("the key is empty")
    data = _read()
    data[provider] = key
    _write(data)


def clear(provider: str) -> None:
    data = _read()
    if data.pop(provider, None) is not None:
        _write(data)


def mask(key: str) -> str:
    return ("…" + key[-4:]) if key else ""
