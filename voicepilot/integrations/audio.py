"""PipeWire audio through pactl (pipewire-pulse): devices, per-app streams, routing.

Every change re-reads the state and returns before/after; verify() checks the real result.
The backend is swappable (BACKEND) so the benchmark can run against a fake PipeWire.
"""

from __future__ import annotations

import json
import re
import subprocess

from voicepilot.agent.tools import tool


class Pactl:
    def run(self, *args: str, timeout: float = 5) -> str:
        out = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=timeout)
        if out.returncode != 0:
            raise RuntimeError((out.stderr or out.stdout or "pactl failed").strip())
        return out.stdout

    def json(self, *args: str):
        return json.loads(self.run("-f", "json", *args) or "[]")

    def sinks(self) -> list[dict]:
        return self.json("list", "sinks")

    def sink_inputs(self) -> list[dict]:
        return self.json("list", "sink-inputs")

    def default_sink(self) -> str:
        return self.run("get-default-sink").strip()

    def info(self) -> dict:
        return self.json("info") or {}

    def move(self, index: int, sink: str) -> None:
        self.run("move-sink-input", str(index), sink)

    def set_default(self, sink: str) -> None:
        self.run("set-default-sink", sink)

    def mute_stream(self, index: int, mute: bool) -> None:
        self.run("set-sink-input-mute", str(index), "1" if mute else "0")

    def mute_sink(self, sink: str, mute: bool) -> None:
        self.run("set-sink-mute", sink, "1" if mute else "0")

    def stream_volume(self, index: int, percent: int) -> None:
        self.run("set-sink-input-volume", str(index), f"{int(percent)}%")


BACKEND = Pactl()


def _percent(volume: dict) -> int:
    try:
        return int(str(next(iter(volume.values()))["value_percent"]).rstrip("%"))
    except Exception:  # noqa: BLE001
        return -1


def _sink_view(sink: dict, default: str) -> dict:
    return {"name": sink["name"], "description": sink.get("description"), "state": sink.get("state"),
            "muted": bool(sink.get("mute")), "volume": _percent(sink.get("volume") or {}),
            "default": sink["name"] == default,
            "port_available": (sink.get("active_port") or "") == "" or any(
                p.get("name") == sink.get("active_port") and p.get("availability") != "not available"
                for p in sink.get("ports") or [])}


def _stream_view(stream: dict, sinks_by_index: dict) -> dict:
    p = stream.get("properties") or {}
    sink = sinks_by_index.get(stream.get("sink"), {})
    return {"index": stream["index"], "app": p.get("application.name") or p.get("application.process.binary"),
            "binary": p.get("application.process.binary"), "media": p.get("media.name"),
            "pid": p.get("application.process.id"), "sink": sink.get("name"),
            "sink_description": sink.get("description"), "muted": bool(stream.get("mute")),
            "volume": _percent(stream.get("volume") or {}), "corked": bool(stream.get("corked"))}


def snapshot() -> dict:
    sinks = BACKEND.sinks()
    default = BACKEND.default_sink()
    by_index = {s["index"]: s for s in sinks}
    return {"default_sink": default,
            "sinks": [_sink_view(s, default) for s in sinks],
            "streams": [_stream_view(s, by_index) for s in BACKEND.sink_inputs()]}


def find_streams(app: str) -> list[dict]:
    want = (app or "").lower().replace(" ", "")
    out = []
    for s in snapshot()["streams"]:
        hay = " ".join(str(s.get(k) or "") for k in ("app", "binary", "media")).lower().replace(" ", "")
        if want and want in hay:
            out.append(s)
    if not out and want:
        # Proton games often show up as wine/steam stream names; match by the game's process id.
        from voicepilot.skills import games

        pids = {str(g["pid"]) for g in games.running() if want in g["name"].lower().replace(" ", "")}
        out = [s for s in snapshot()["streams"] if str(s.get("pid")) in pids]
    return out


_FILLER = {"my", "the", "a", "an", "to", "on", "output", "device", "audio", "sound", "out", "of", "usb"}
_SAME = [{"headset", "headphone", "headphones", "earphones", "earbuds", "phones"}, {"tv", "television", "hdmi"},
         {"speaker", "speakers"}, {"monitor", "screen", "display"}]


def _tokens(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _FILLER:
            continue
        out.add(w)
        for group in _SAME:
            if w in group:
                out |= group
    return out


def _sink(name: str) -> dict | None:
    """A device by exact name, by description, or by its words ("my headset" -> USB Headset)."""
    want = (name or "").lower().strip()
    sinks = snapshot()["sinks"]
    exact = next((s for s in sinks if s["name"].lower() == want), None) or \
        next((s for s in sinks if want and want in (s["description"] or "").lower()), None)
    if exact or not want:
        return exact
    said = _tokens(want)
    scored = sorted(((len(said & _tokens(f"{s['description']} {s['name']}")), s) for s in sinks),
                    key=lambda x: -x[0])
    return scored[0][1] if scored and scored[0][0] > 0 else None


def _no_device(name: str) -> dict:
    return {"ok": False, "error": f"no output device matching {name!r}",
            "devices": [s["description"] for s in snapshot()["sinks"]]}


@tool("audio_get_devices", "audio", "List output devices (sinks): name, description, state, muted, volume, "
      "which one is the default, whether its port is available.")
def get_devices() -> dict:
    snap = snapshot()
    return {"ok": True, "default_sink": snap["default_sink"], "sinks": snap["sinks"]}


@tool("audio_get_app_streams", "audio", "List apps currently playing audio and the device each is routed to. "
      "app = filter by app/game name (optional).", {"app": {"type": "string"}})
def get_app_streams(app: str = "") -> dict:
    snap = snapshot()
    streams = find_streams(app) if app else snap["streams"]
    sinks = {s["name"]: s for s in snap["sinks"]}
    problems = []
    for s in streams:
        who, out = s.get("app") or f"stream {s['index']}", sinks.get(s.get("sink") or "", {})
        if s.get("muted"):
            problems.append(f"{who}'s stream is muted (audio_set_app_mute)")
        if s.get("volume") == 0:
            problems.append(f"{who}'s stream volume is 0 (audio_set_app_volume)")
        if out and not out.get("port_available"):
            problems.append(f"{who} plays on {out.get('description')}, which is unplugged (audio_route_app)")
        if out.get("muted"):
            problems.append(f"{who} plays on {out.get('description')}, which is muted (audio_set_device_mute)")
    return {"ok": True, "streams": streams, "problems": problems, "note": "" if streams else
            (f"No audio stream from '{app}'. The game may not be running, may be silent right now, "
             "or its audio failed to start." if app else "No app is playing audio.")}


def _verify_route(args: dict, _result: dict) -> tuple[bool, str]:
    streams = find_streams(args.get("app", ""))
    target = _sink(args.get("sink", ""))
    if not streams or not target:
        return False, "stream or device not found after the change"
    wrong = [s for s in streams if s["sink"] != target["name"]]
    return (not wrong), ("all streams on " + target["name"]) if not wrong else f"{len(wrong)} stream(s) elsewhere"


@tool("audio_route_app", "audio", "Move an app's audio streams to an output device. app = app/game name, "
      "sink = device name or description.", {"app": {"type": "string"}, "sink": {"type": "string"}},
      ["app", "sink"], permission="reversible", verify=_verify_route)
def route_app(app: str, sink: str) -> dict:
    streams = find_streams(app)
    target = _sink(sink)
    if not streams:
        return {"ok": False, "error": f"no audio stream from {app}"}
    if not target:
        return _no_device(sink)
    before = [s["sink"] for s in streams]
    for s in streams:
        BACKEND.move(s["index"], target["name"])
    return {"ok": True, "before": before, "after": [s["sink"] for s in find_streams(app)]}


def _verify_default(args: dict, _r: dict) -> tuple[bool, str]:
    target = _sink(args.get("sink", ""))
    now = BACKEND.default_sink()
    return bool(target) and now == target["name"], f"default is {now}"


@tool("audio_set_default_device", "audio", "Make a device the default output. sink = name or description.",
      {"sink": {"type": "string"}}, ["sink"], permission="reversible", verify=_verify_default)
def set_default_device(sink: str) -> dict:
    target = _sink(sink)
    if not target:
        return _no_device(sink)
    before = BACKEND.default_sink()
    BACKEND.set_default(target["name"])
    return {"ok": True, "before": before, "after": BACKEND.default_sink()}


def _verify_app_mute(args: dict, _r: dict) -> tuple[bool, str]:
    streams = find_streams(args.get("app", ""))
    want = bool(args.get("mute"))
    ok = bool(streams) and all(s["muted"] == want for s in streams)
    return ok, f"muted={[s['muted'] for s in streams]}"


@tool("audio_set_app_mute", "audio", "Mute or unmute an app's audio. app = name, mute = true/false.",
      {"app": {"type": "string"}, "mute": {"type": "boolean"}}, ["app", "mute"],
      permission="reversible", verify=_verify_app_mute)
def set_app_mute(app: str, mute: bool) -> dict:
    streams = find_streams(app)
    if not streams:
        return {"ok": False, "error": f"no audio stream from {app}"}
    before = [s["muted"] for s in streams]
    if all(m == bool(mute) for m in before):
        return {"ok": True, "before": before, "after": before, "note": "already " + ("muted" if mute else "unmuted")}
    for s in streams:
        BACKEND.mute_stream(s["index"], bool(mute))
    return {"ok": True, "before": before, "after": [s["muted"] for s in find_streams(app)]}


def _verify_device_mute(args: dict, _r: dict) -> tuple[bool, str]:
    target = _sink(args.get("sink", "")) if args.get("sink") else _sink(BACKEND.default_sink())
    ok = bool(target) and target["muted"] == bool(args.get("mute"))
    return ok, f"muted={target and target['muted']}"


@tool("audio_set_device_mute", "audio", "Mute or unmute an output device. sink = name or description "
      "(empty = the default device), mute = true/false.", {"sink": {"type": "string"}, "mute": {"type": "boolean"}},
      ["mute"], permission="reversible", verify=_verify_device_mute)
def set_device_mute(mute: bool, sink: str = "") -> dict:
    target = _sink(sink) if sink else _sink(BACKEND.default_sink())
    if not target:
        return _no_device(sink)
    before = target["muted"]
    if before == bool(mute):
        return {"ok": True, "before": before, "after": before, "note": "already " + ("muted" if mute else "unmuted")}
    BACKEND.mute_sink(target["name"], bool(mute))
    return {"ok": True, "before": before, "after": _sink(target["name"])["muted"]}


def _verify_app_volume(args: dict, _r: dict) -> tuple[bool, str]:
    streams = find_streams(args.get("app", ""))
    want = int(args.get("percent", -1))
    ok = bool(streams) and all(abs(s["volume"] - want) <= 1 for s in streams)
    return ok, f"volume={[s['volume'] for s in streams]}"


@tool("audio_set_app_volume", "audio", "Set an app's own volume in percent (0-150).",
      {"app": {"type": "string"}, "percent": {"type": "integer"}}, ["app", "percent"],
      permission="reversible", verify=_verify_app_volume)
def set_app_volume(app: str, percent: int) -> dict:
    streams = find_streams(app)
    if not streams:
        return {"ok": False, "error": f"no audio stream from {app}"}
    percent = max(0, min(150, int(percent)))
    before = [s["volume"] for s in streams]
    if all(abs(v - percent) <= 1 for v in before):
        return {"ok": True, "before": before, "after": before, "note": f"already at {percent}%"}
    for s in streams:
        BACKEND.stream_volume(s["index"], percent)
    return {"ok": True, "before": before, "after": [s["volume"] for s in find_streams(app)]}


def _verify_server(_a: dict, _r: dict) -> tuple[bool, str]:
    try:
        info = BACKEND.info()
        return True, f"server {info.get('server_name', 'up')}"
    except Exception as error:  # noqa: BLE001
        return False, str(error)


@tool("audio_restart_services", "audio", "Restart PipeWire and WirePlumber (all audio cuts out for a moment). "
      "Only when the audio server itself is broken.", permission="sensitive", verify=_verify_server)
def restart_services() -> dict:
    out = subprocess.run(["systemctl", "--user", "restart", "wireplumber", "pipewire", "pipewire-pulse"],
                         capture_output=True, text=True, timeout=20)
    return {"ok": out.returncode == 0, "error": out.stderr.strip()[:200]}


@tool("audio_server_status", "audio", "Is the audio server (PipeWire) running and answering?")
def server_status() -> dict:
    ok, detail = _verify_server({}, {})
    return {"ok": True, "running": ok, "detail": detail}
