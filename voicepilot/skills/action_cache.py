"""Remember a successful action and replay it when the same request meets the same UI.

The cache stores the skill, fields, optional resolved Steam pick, optional screen steps,
and a UI fingerprint (Steam route + control labels, or a cheap screenshot digest).
A later matching request skips OCR, vision, and the model when the fingerprint is unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time

from voicepilot.core import config

log = logging.getLogger("voicepilot")

CACHE = os.path.join(config.HOME, ".local", "share", "voice-pilot", "action_cache.json")
_MAX = 80
_lock = threading.Lock()
_CACHEABLE = {"steam_setting", "steam_settings", "steam_ui", "steam_page", "open_steam",
              "gamescope", "steam_client", "screen_task", "change_setting"}


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def fingerprint() -> str:
    try:
        from voicepilot.skills import steamdom

        if steamdom.available():
            return "steam:" + steamdom.fingerprint()
    except Exception:  # noqa: BLE001
        pass
    try:
        from PIL import Image
        from voicepilot.perceive import screen

        path = os.path.join(config.RUNTIME_DIR, "rory-cache.png")
        screen.save(path)
        with Image.open(path) as img:
            digest = bytes(b // 16 for b in img.resize((32, 18)).convert("L").tobytes()).hex()
        try:
            os.remove(path)
        except OSError:
            pass
        return "screen:" + digest
    except Exception:  # noqa: BLE001
        return ""


def _load() -> dict:
    try:
        with open(CACHE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {"items": []}
    except (OSError, ValueError):
        return {"items": []}


def _save(data: dict) -> None:
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)
    os.replace(tmp, CACHE)


def lookup(text: str) -> dict | None:
    key = normalize(text)
    if not key:
        return None
    with _lock:
        items = _load().get("items") or []
    hit = next((item for item in items if item.get("key") == key), None)
    if not hit:
        return None
    now = fingerprint()
    if not now or now != hit.get("fingerprint"):
        return None
    return hit


def matches_route(hit: dict, skill: str, intent: dict | None = None) -> bool:
    """False when a stored action no longer matches the skill or settings tab just routed."""
    if not hit:
        return False
    stored = hit.get("skill") or ""
    if stored and skill and stored != skill:
        return False
    if skill == "steam_settings":
        want = str((intent or {}).get("target") or "").lower()
        got = str((hit.get("fields") or {}).get("target") or "").lower()
        if want and got and want != got:
            return False
    return True


def store(text: str, skill: str, fields: dict | None = None, result: str = "",
          resolved: dict | None = None, steps: list | None = None) -> None:
    if skill not in _CACHEABLE:
        return
    key = normalize(text)
    if not key:
        return
    item = {
        "key": key,
        "text": text,
        "skill": skill,
        "fields": {k: v for k, v in (fields or {}).items() if v and k != "action"},
        "resolved": resolved or {},
        "steps": steps or [],
        "fingerprint": fingerprint(),
        "result": result,
        "time": int(time.time()),
    }
    with _lock:
        data = _load()
        items = [row for row in data.get("items") or [] if row.get("key") != key]
        items.insert(0, item)
        data["items"] = items[:_MAX]
        _save(data)
    log.info("action cache stored %r -> %s", text, skill)


def replay(hit: dict) -> tuple[bool, str]:
    """Run a cached action without OCR or a model call."""
    skill = hit.get("skill") or ""
    fields = hit.get("fields") or {}
    text = hit.get("text") or ""
    if skill == "steam_setting":
        from voicepilot.skills import steam_settings
        from voicepilot.skills.common import use_gpu

        resolved = hit.get("resolved") or steam_settings.match_request(text)
        if resolved:
            return steam_settings.apply_resolved(text, resolved, use_gpu())
        return steam_settings.change(text, use_gpu())
    if skill in ("steam_settings", "open_steam"):
        from voicepilot.skills.common import open_steam_settings
        from voicepilot.core.tasks import current_token

        return open_steam_settings(text, {"action": skill, **fields}, current_token())
    if skill == "gamescope":
        from voicepilot.skills import gamescope

        return gamescope.apply(fields.get("target") or text, fields.get("text") or fields.get("goal") or "")
    if skill == "steam_page":
        from voicepilot.skills import steam_skills

        class _Ctx:
            def field(self, *names):
                for name in names:
                    if fields.get(name):
                        return fields[name]
                return text
        return steam_skills.steam_page(_Ctx())
    steps = hit.get("steps") or []
    if steps:
        return _replay_steps(steps)
    return False, ""


def _replay_steps(steps: list) -> tuple[bool, str]:
    from voicepilot.control.uinput import devices
    from voicepilot.core.tasks import current_token

    token = current_token()
    held = any(step.get("action") == "pad" for step in steps)
    if held:
        devices.hold_pad()
    try:
        return _replay_held(steps, token, devices)
    finally:
        if held:
            devices.release_pad()


def _replay_held(steps, token, devices) -> tuple[bool, str]:
    for step in steps:
        token.check()
        action = step.get("action")
        if action in ("click", "double_click", "right_click"):
            x, y = float(step.get("x") or 0.5), float(step.get("y") or 0.5)
            if action == "double_click":
                devices.click(x, y)
                token.sleep(0.08)
                devices.click(x, y)
            else:
                devices.click(x, y, button="right" if action == "right_click" else "left")
        elif action == "key":
            devices.key(str(step.get("key") or ""))
        elif action == "pad":
            devices.pad_button(str(step.get("key") or "a"))
        elif action == "scroll":
            devices.scroll(0.5, 0.5, -4 if step.get("down", True) else 4)
        token.sleep(0.25)
    return True, "Done."
