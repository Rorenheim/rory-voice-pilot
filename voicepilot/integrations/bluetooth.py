"""Bluetooth: paired devices, their battery, pairing a new one, and "switch the sound to X", including a Bluetooth headset that is
paired but not connected yet: connect it, wait for its audio device, make it the default and move what is
playing. PipeWire is the same in Game Mode, so this works there too."""

from __future__ import annotations

import os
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
        level = re.search(r"Battery Percentage: \S+ \((\d+)\)", info)
        out.append({"mac": m.group(1), "name": m.group(2), "connected": "Connected: yes" in info,
                    "battery": _percent(level.group(1)) if level else None,
                    "audio": bool(re.search(r"Audio Sink|0000110b|Headset|A2DP", info, re.I))
                    or bool(_AUDIO_HINTS.search(m.group(2)))})
    return out


def _percent(value) -> int | None:
    """A battery level, or None: some keyboards report 206 percent."""
    try:
        number = round(float(value))
    except (TypeError, ValueError):
        return None
    return number if 0 <= number <= 100 else None


def batteries() -> list[dict]:
    """[{name, mac, kind, percent}] for wireless devices, from UPower. percent is None when the value makes no sense."""
    try:
        dump = subprocess.run(["upower", "--dump"], capture_output=True, text=True, timeout=4,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    out = []
    for block in re.split(r"\n(?=Device: |Daemon:)", dump):
        if not block.startswith("Device: ") or "DisplayDevice" in block:
            continue
        got = dict(re.findall(r"^ +(model|serial|percentage): +(.+?)\s*$", block, re.M))
        kind = re.search(r"^  ([a-z][a-z -]*)$", block, re.M)
        level = None if "should be ignored" in block else _percent(str(got.get("percentage", "")).split("%")[0])
        out.append({"name": got.get("model", ""), "mac": got.get("serial", "").upper(),
                    "kind": kind.group(1).strip() if kind else "", "percent": level})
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


@tool("bluetooth_battery", "audio", "Battery level of wireless devices: headphones, controller, keyboard, mouse.",
      {"device": {"type": "string"}})
def battery(device: str = "") -> dict:
    known = {d["mac"]: {"name": d["name"], "percent": d["battery"], "connected": d["connected"]} for d in paired()}
    for b in batteries():
        row = known.setdefault(b["mac"] or b["name"], {"name": b["name"], "percent": None, "connected": True})
        row["percent"] = b["percent"] if b["percent"] is not None else row["percent"]
        row["kind"] = b["kind"]
    rows = list(known.values())
    if device:
        dev = find(device)
        want = _tokens(device)
        rows = [known[dev["mac"]]] if dev else [r for r in rows if want & (_tokens(r["name"]) | _tokens(r.get("kind", "")))]
        if not rows:
            return {"ok": False, "error": f"no wireless device like {device!r}"}
    if not device:
        rows = [r for r in rows if r["connected"]]
    said = []
    for r in rows:
        said.append(f"{r['name']} is at {r['percent']} percent" if r["percent"] is not None else
                    f"{r['name']} doesn't report a usable battery level" if r["connected"] else
                    f"{r['name']} isn't connected, so I can't read its battery")
    return {"ok": True, "devices": rows, "message": (". ".join(said) + ".") if said else "No wireless device is connected."}


def _nearby(seconds: int = 10) -> list[dict]:
    """Devices in pairing mode around here that are not paired yet. Nameless ones are left out."""
    _ctl("--timeout", str(seconds), "scan", "on", timeout=seconds + 5)
    have = {d["mac"] for d in paired()}
    found = []
    for line in _ctl("devices").splitlines():
        m = re.match(r"Device ([0-9A-F:]{17}) (.+)", line.strip())
        if m and m.group(1) not in have and m.group(2).replace("-", ":").upper() != m.group(1):
            found.append({"mac": m.group(1), "name": m.group(2)})
    return found


@tool("bluetooth_scan", "audio", "Bluetooth devices nearby that could be paired.")
def scan() -> dict:
    found = [d["name"] for d in _nearby()]
    return {"ok": True, "devices": found,
            "message": f"I can see {', '.join(found[:6])}. Say pair and the name." if found else
            "I can't see a new device. Put it in pairing mode and ask again."}


@tool("bluetooth_pair", "audio", "Pair a new Bluetooth device by its name.",
      {"device": {"type": "string"}}, ["device"], permission="sensitive")
def pair(device: str) -> dict:
    want = _tokens(device)
    found = _nearby()
    # every word must be in the name: the user said yes to this device, not to whatever is nearby
    hits = [d for d in found if want and want <= _tokens(d["name"])]
    if len(hits) != 1:
        names = [d["name"] for d in hits or found]
        return {"ok": False, "devices": names,
                "error": ("I can see " + ", ".join(names[:6]) + "; say pair and the exact name") if names else
                "I can't see it: is it in pairing mode?"}
    dev = hits[0]
    # this agent can't show or type a code, so a device that needs one is refused instead of paired unchecked
    said = _ctl("--agent", "NoInputNoOutput", "--timeout", "20", "pair", dev["mac"], timeout=25)
    if not any(d["mac"] == dev["mac"] for d in paired()):
        pin = re.search(r"AuthenticationFailed|AuthenticationRejected|passkey|pin code", said, re.I)
        return {"ok": False, "error": f"{dev['name']} " + ("needs a code to pair, which I don't support; use the system's "
                                                          "Bluetooth settings" if pin else "didn't pair")}
    _ctl("trust", dev["mac"])
    _ctl("connect", dev["mac"], timeout=15)
    now = next((d for d in paired() if d["mac"] == dev["mac"]), {})
    return {"ok": True, "device": dev["name"], "connected": bool(now.get("connected")), "verified": True}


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
