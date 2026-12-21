"""Deadlock (app 1422450) adapter: its own audio settings, logs, and what Rory can do with it.

Settings live in Steam userdata: <Steam>/userdata/<account>/1422450/local/cfg/machine_convars.vcfg
(KeyValues text, "key"  "value"). The game rewrites this file when it exits, so changes are only
made while it is closed; every write keeps a timestamped backup.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import time

from voicepilot.agent.tools import tool
from voicepilot.integrations import steam

APPID = "1422450"
NAME = "Deadlock"
AUDIO_KEYS = {
    "snd_gamevolume": "game sound volume 0..1",
    "snd_musicvolume": "music volume 0..1",
    "snd_voipvolume": "voice chat volume 0..1",
    "snd_gamevoicevolume": "in-game voice lines volume 0..1",
    "dsp_volume": "effects volume 0..1",
    "snd_gain": "overall gain 0..1",
    "snd_mute_losefocus": "true = the game goes silent whenever it is not the focused window",
    "citadel_previous_umuted_audio_level": "volume restored when unmuting",
}
CAPABILITIES = {
    "game/deadlock/status": "supported",
    "game/deadlock/audio_settings/read": "supported",
    "game/deadlock/audio_settings/write": "supported",
    "game/deadlock/logs": "limited",
    "game/deadlock/graphics_settings": "unsupported",
}


def config_file() -> str | None:
    files = sorted(glob.glob(os.path.join(steam.STEAM_ROOT, "userdata", "*", APPID, "*", "cfg",
                                          "machine_convars.vcfg")), key=os.path.getmtime, reverse=True)
    return files[0] if files else None


def _read() -> dict:
    path = config_file()
    if not path:
        return {}
    text = open(path, encoding="utf-8", errors="replace").read()
    return dict(re.findall(r'^\s*"([^"]+)"\s+"([^"]*)"\s*$', text, re.M))


def _running() -> bool:
    from voicepilot.skills import games

    return any(str(g["appid"]) == APPID for g in games.running())


@tool("deadlock_audio_settings", "game", "Deadlock's own sound settings (volumes, mute when unfocused) and "
      "anything in them that would make the game silent.")
def audio_settings() -> dict:
    values = _read()
    if not values:
        return {"ok": False, "error": "Deadlock's settings file was not found (never launched on this account?)"}
    audio = {k: values.get(k) for k in AUDIO_KEYS if k in values}
    problems = []
    for key in ("snd_gamevolume", "snd_gain", "dsp_volume"):
        try:
            if key in audio and float(audio[key]) <= 0.01:
                problems.append(f"{key} is {audio[key]} ({AUDIO_KEYS[key]}): the game is silent. Fix: "
                                f"deadlock_set_audio_setting {key} to a value above 0 (works while the game is closed)")
        except ValueError:
            pass
    if str(audio.get("snd_mute_losefocus", "")).lower() == "true":
        problems.append("snd_mute_losefocus is true: Deadlock goes silent whenever another window has focus "
                        "(overlay, second monitor, alt-tab)")
    return {"ok": True, "settings": audio, "problems": problems, "meaning": AUDIO_KEYS, "file": config_file(),
            "game_running": _running()}


def _verify_setting(args: dict, _r: dict) -> tuple[bool, str]:
    now = _read().get(args.get("key", ""))
    return now == _norm(args.get("key", ""), args.get("value")), f"{args.get('key')} = {now}"


def _norm(key: str, value) -> str:
    if key == "snd_mute_losefocus":
        return "true" if str(value).lower() in ("1", "true", "yes", "on") else "false"
    try:
        number = max(0.0, min(1.0, float(value)))
        return f"{number:g}"
    except (TypeError, ValueError):
        return str(value)


@tool("deadlock_set_audio_setting", "game", "Change Deadlock's own in-game sound settings (master/game volume, music, voice chat, effects, "
      "mute when unfocused). key = one of "
      + ", ".join(AUDIO_KEYS) + "; value = 0..1 for volumes, true/false for snd_mute_losefocus. "
      "Deadlock must be closed (it rewrites the file when it exits); the old file is backed up.",
      {"key": {"type": "string", "enum": list(AUDIO_KEYS)}, "value": {"type": "string"}}, ["key", "value"],
      permission="reversible", verify=_verify_setting)
def set_audio_setting(key: str, value: str) -> dict:
    if key not in AUDIO_KEYS:
        return {"ok": False, "error": f"key must be one of {list(AUDIO_KEYS)}"}
    if _running():
        return {"ok": False, "error": "Deadlock is running; it would overwrite the change on exit. Close it first."}
    path = config_file()
    if not path:
        return {"ok": False, "error": "settings file not found"}
    new = _norm(key, value)
    text = open(path, encoding="utf-8").read()
    before = _read().get(key)
    shutil.copy2(path, f"{path}.rory-{time.strftime('%Y%m%d-%H%M%S')}.bak")
    pattern = re.compile(rf'^(\s*"{re.escape(key)}"\s+)"[^"]*"', re.M)
    if pattern.search(text):
        text = pattern.sub(lambda m: f'{m.group(1)}"{new}"', text, count=1)
    else:
        text = re.sub(r'("convars"\s*\{)', lambda m: f'{m.group(1)}\n\t\t"{key}"\t\t"{new}"', text, count=1)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return {"ok": True, "before": before, "after": _read().get(key)}


@tool("deadlock_recent_logs", "game", "Recent Steam/Proton log lines about Deadlock (launch, compatibility, "
      "audio device errors). grep = optional filter word.", {"grep": {"type": "string"}})
def recent_logs(grep: str = "") -> dict:
    found = []
    for name in ("console-linux.txt", "compat_log.txt", "gameprocess_log.txt"):
        path = os.path.join(steam.STEAM_ROOT, "logs", name)
        try:
            lines = open(path, encoding="utf-8", errors="replace").read().splitlines()[-3000:]
        except OSError:
            continue
        hits = [l for l in lines if APPID in l or "deadlock" in l.lower()]
        if grep:
            hits = [l for l in hits if grep.lower() in l.lower()]
        found += [f"{name}: {l[:200]}" for l in hits[-8:]]
    proton = os.path.expanduser(f"~/steam-{APPID}.log")
    if os.path.exists(proton):
        lines = open(proton, encoding="utf-8", errors="replace").read().splitlines()[-4000:]
        audio = [l for l in lines if re.search(r"(alsa|pulse|audio|mmdevapi|xaudio|err:)", l, re.I)]
        found += [f"proton: {l[:200]}" for l in audio[-10:]]
    return {"ok": True, "lines": found[-20:], "note": "" if found else "no recent log lines about Deadlock; "
            "for a full Proton log, launch with PROTON_LOG=1 %command%"}


@tool("game_capabilities", "game", "Answers \"what can you do with <game>?\": the list of what Rory can do "
      "with a game, from its adapter and the capability index. Use this for that question instead of "
      "inspecting the game. game = name or app id.", {"game": {"type": "string"}}, ["game"])
def game_capabilities(game: str) -> dict:
    from voicepilot.agent import store

    found = steam.find_game(game)
    if not found:
        return {"ok": False, "error": f"no installed game matches {game}"}
    slug = re.sub(r"[^a-z0-9]+", "", found["name"].lower())
    rows = store.rows("SELECT path, status, detail FROM capabilities WHERE path LIKE ?", f"game/{slug}/%")
    generic = {"launch/close (Steam)": "supported", "launch options, Proton version (Steam)": "supported",
               "per-app audio routing, mute, volume (PipeWire)": "supported"}
    return {"ok": True, "game": found["name"], "adapter": {r["path"]: r["status"] for r in rows} or
            ({k: v for k, v in CAPABILITIES.items()} if found["appid"] == APPID else "no adapter yet"),
            "generic": generic}
