"""Bluetooth (paired devices only) and "switch the sound to X", including a Bluetooth headset that is
paired but not connected yet: connect it, wait for its audio device, make it the default and move what is
playing. PipeWire is the same in Game Mode, so this works there too."""

from __future__ import annotations

import re
import subprocess
import time

from voicepilot.agent.tools import tool
from voicepilot.integrations import audio

_AUDIO_HINTS = re.compile(r"(buds|headphone|headset|earbud|airpods|speaker|soundbar|audio|sound|wh-|wf-|jbl|bose)",
                          re.I)


def _ctl(*args: str, timeout: float = 12) -> str:
    try:
        return subprocess.run(["bluetoothctl", *args], capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def paired() -> list[dict]:
    out = []
    for line in _ctl("devices", "Paired").splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
        if not m:
            continue
        info = _ctl("info", m.group(1), timeout=4)
        out.append({"mac": m.group(1), "name": m.group(2), "connected": "Connected: yes" in info,
                    "audio": bool(re.search(r"Audio Sink|0000110b|Headset|A2DP", info, re.I))
                    or bool(_AUDIO_HINTS.search(m.group(2)))})
    return out


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in ("my", "the", "to", "bluetooth")}


def find(name: str) -> dict | None:
    want = _tokens(name)
    best, score = None, 0
    for dev in paired():
        have = _tokens(dev["name"])
        hit = len(want & have) + (2 if dev["audio"] and want & {"headphones", "headset", "buds", "earbuds"} else 0)
        if hit > score:
            best, score = dev, hit
    if best is None and want & {"bluetooth", "headphones", "headset", "buds", "earbuds"}:
        audio_devs = [d for d in paired() if d["audio"]]
        best = audio_devs[0] if len(audio_devs) == 1 else None
    return best


@tool("bluetooth_devices", "audio", "Paired Bluetooth devices and whether each is connected.")
def devices() -> dict:
    return {"ok": True, "devices": paired()}


@tool("bluetooth_connect", "audio", "Connect a paired Bluetooth device by name (headphones, controller, ...).",
      {"device": {"type": "string"}}, ["device"], permission="reversible")
def connect(device: str) -> dict:
    dev = find(device)
    if not dev:
        return {"ok": False, "error": f"no paired device like {device!r}", "paired": [d["name"] for d in paired()]}
    if dev["connected"]:
        return {"ok": True, "device": dev["name"], "already": True}
    _ctl("connect", dev["mac"], timeout=15)
    now = next((d for d in paired() if d["mac"] == dev["mac"]), dev)
    return {"ok": now["connected"], "device": dev["name"], "verified": now["connected"],
            **({} if now["connected"] else {"error": "it didn't connect: is it on and in range?"})}


@tool("bluetooth_disconnect", "audio", "Disconnect a Bluetooth device by name.",
      {"device": {"type": "string"}}, ["device"], permission="reversible")
def disconnect(device: str) -> dict:
    dev = find(device)
    if not dev:
        return {"ok": False, "error": f"no paired device like {device!r}"}
    _ctl("disconnect", dev["mac"])
    now = next((d for d in paired() if d["mac"] == dev["mac"]), dev)
    return {"ok": not now["connected"], "device": dev["name"]}


def _move_streams(sink_name: str) -> int:
    moved = 0
    try:
        snap = audio.snapshot()
        for stream in snap.get("streams") or []:
            sid = stream.get("index") if isinstance(stream, dict) else None
            if sid is None:
                continue
            if stream.get("sink") != sink_name:
                audio.BACKEND.move(int(sid), sink_name)
                moved += 1
    except Exception:  # noqa: BLE001
        pass
    return moved


def _verify_switch(args: dict, result: dict) -> tuple[bool, str]:
    now = audio.BACKEND.default_sink()
    return now == result.get("sink_name"), f"default output is {now}"


@tool("audio_switch_output", "audio", "Switch the sound to another output: the TV/HDMI, speakers, a USB "
      "headset or Bluetooth headphones (connects them first if they are paired but off). Moves what is "
      "playing too. Use this for 'switch sound to X' / 'play through X'.",
      {"device": {"type": "string"}}, ["device"], permission="reversible", verify=_verify_switch)
def switch_output(device: str) -> dict:
    before = audio.BACKEND.default_sink()
    target = audio._sink(device)
    connected_bt = ""
    if target is None:
        dev = find(device)
        if dev is None:
            return audio._no_device(device)
        if not dev["connected"]:
            result = connect(dev["name"])
            if not result.get("ok"):
                return {"ok": False, "error": f"{dev['name']} didn't connect: is it on and in range?"}
            connected_bt = dev["name"]
        for _ in range(20):  # the Bluetooth audio device shows up a moment after connecting
            target = audio._sink(dev["name"]) or next(
                (s for s in audio.snapshot()["sinks"] if "bluez" in s["name"].lower()), None)
            if target:
                break
            time.sleep(0.5)
        if target is None:
            return {"ok": False, "error": f"{dev['name']} connected but has no sound output (is it a headset?)"}
    audio.BACKEND.set_default(target["name"])
    moved = _move_streams(target["name"])
    return {"ok": True, "before": before, "after": target["description"], "sink_name": target["name"],
            "moved_streams": moved, **({"connected": connected_bt} if connected_bt else {})}
