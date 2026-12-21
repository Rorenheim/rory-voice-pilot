"""What the cloud models cost this month, and the user's monthly limit (config cloud.monthly_limit_usd, 0 = none).

Only counts are kept, never prompts. Prices are US dollars per million tokens. A model without a known price can
be given one (config cloud.price = {"input": 1.0, "output": 4.0}); with a limit set, a model whose price is unknown
is not used, because the limit could not be kept."""

from __future__ import annotations

import json
import os
import threading
import time

from voicepilot.cloud.errors import CloudError
from voicepilot.core import config

# prefix -> (input, output, cache read); platform.claude.com pricing, 2026-12-21. Longest prefix wins.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20), "claude-opus-5-6": (4.0, 20.0, 0.20), "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-opus-5": (5.0, 25.0, 0.50), "claude-sonnet-5-6": (2.0, 10.0, 0.10), "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
CACHE_WRITE = 1.25  # five-minute cache writes cost a quarter more than input
_lock = threading.Lock()


def _path() -> str:
    return os.path.join(config.CONFIG_DIR, "cloud-usage.json")


def _read() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _settings() -> dict:
    data = config.load().get("cloud")
    return data if isinstance(data, dict) else {}


def price(provider: str, model: str) -> tuple[float, float, float] | None:
    if provider == "codex":
        return 0.0, 0.0, 0.0  # part of the ChatGPT plan
    own = _settings().get("price")
    if isinstance(own, dict) and own.get("input") is not None and own.get("output") is not None:
        return float(own["input"]), float(own["output"]), float(own.get("cache_read", own["input"]))
    hits = [k for k in PRICES if model.startswith(k)]
    return PRICES[max(hits, key=len)] if hits and provider == "anthropic" else None


def limit() -> float:
    try:
        return max(0.0, float(_settings().get("monthly_limit_usd") or 0))
    except (TypeError, ValueError):
        return 0.0


def month() -> dict:
    """This month's totals: {"usd", "calls", "input", "output", "unpriced_calls"}."""
    empty = {"usd": 0.0, "calls": 0, "input": 0, "output": 0, "unpriced_calls": 0}
    return {**empty, **(_read().get(time.strftime("%Y-%m")) or {})}


def check(provider: str, model: str) -> None:
    """Raise CloudError when the limit is reached, before the call is made."""
    top = limit()
    if not top or provider == "codex":
        return
    if price(provider, model) is None:
        raise CloudError(f"there is a monthly limit, but no known price for {model}; set cloud.price or remove the limit")
    if month()["usd"] >= top:
        raise CloudError(f"this month's cloud limit of ${top:.2f} is used up")


def add(provider: str, model: str, usage: dict | None) -> None:
    usage = usage or {}
    n = {k: int(usage.get(k) or 0) for k in ("input", "output", "cache_read", "cache_write")}
    rate = price(provider, model)
    usd = 0.0 if rate is None else (n["input"] * rate[0] + n["cache_write"] * rate[0] * CACHE_WRITE
                                    + n["cache_read"] * rate[2] + n["output"] * rate[1]) / 1e6
    with _lock:
        data = _read()
        now = {**month(), }
        now["usd"] = round(now["usd"] + usd, 6)
        now["calls"] += 1
        now["input"] += n["input"] + n["cache_read"] + n["cache_write"]
        now["output"] += n["output"]
        now["unpriced_calls"] += rate is None
        data[time.strftime("%Y-%m")] = now
        os.makedirs(config.CONFIG_DIR, exist_ok=True)
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: data[k] for k in sorted(data)[-12:]}, f)
        os.replace(tmp, _path())
