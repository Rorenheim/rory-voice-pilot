"""Display settings on the KDE desktop (kscreen-doctor): resolution, refresh rate, HDR, scale, output on/off.
Every change reverts by itself after 15 s unless the user says "keep it", so a blank screen fixes itself.
In Game Mode the display belongs to Gamescope and Steam: the gamescope_* and Steam display tools apply."""

from __future__ import annotations

import json
import re
import subprocess
import threading

from voicepilot.agent.tools import tool

REVERT_S = 15
_pending: dict = {"timer": None, "undo": None}
_lock = threading.Lock()


def _session() -> str:
    from voicepilot.control import session

    try:
        return session.session()
    except Exception:  # noqa: BLE001
        return "unknown"


def _outputs() -> list[dict]:
    try:
        raw = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=6).stdout
        return [o for o in json.loads(raw).get("outputs") or []]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def _view(o: dict) -> dict:
    mode = next((m for m in o.get("modes") or [] if str(m.get("id")) == str(o.get("currentModeId"))), {})
    return {"name": o.get("name"), "enabled": bool(o.get("enabled")), "mode": mode.get("name"),
            "refresh": round(float(mode.get("refreshRate") or 0)), "scale": o.get("scale"),
            "hdr": o.get("hdr"), "vrr": o.get("vrrPolicy")}


def _apply(args: list[str]) -> bool:
    try:
        return subprocess.run(["kscreen-doctor", *args], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@tool("display_get", "system", "The desktop's screens: resolution, refresh rate, scale, HDR, and the modes "
      "each supports (KDE desktop; in Game Mode use the gamescope tools).")
def display_get() -> dict:
    if _session() == "gamescope":
        return {"ok": False, "error": "Game Mode: use the gamescope or Steam display tools"}
    outs = _outputs()
    return {"ok": bool(outs), "outputs": [{**_view(o), "modes": sorted({m["name"].split("@")[0] for m in
                                                                        o.get("modes") or []})[:12]}
                                          for o in outs if o.get("enabled")]}


def _pick_mode(o: dict, resolution: str, refresh: int) -> dict | None:
    want_res = (resolution or "").lower().replace(" ", "")
    want_res = {"4k": "3840x2160", "1440p": "2560x1440", "1080p": "1920x1080", "720p": "1280x720"}.get(want_res, want_res)
    current = _view(o)
    want_res = want_res or (current["mode"] or "").split("@")[0]
    modes = [m for m in o.get("modes") or [] if m["name"].split("@")[0] == want_res]
    if not modes:
        return None
    if refresh:
        return min(modes, key=lambda m: abs(float(m["refreshRate"]) - refresh))
    return max(modes, key=lambda m: float(m["refreshRate"]))


@tool("display_vrr", "system", "Variable refresh rate on the desktop's screens.", {"enabled": {"type": "boolean"}},
      ["enabled"], permission="reversible")
def display_vrr(enabled: bool) -> dict:
    screens = [o for o in _outputs() if o.get("enabled")]
    if not screens:
        return {"ok": False, "error": "kscreen-doctor reports no screen"}
    policy = "automatic" if enabled else "never"
    done = all([_apply([f"output.{o['name']}.vrrpolicy.{policy}"]) for o in screens])
    return {"ok": done, **({} if done else {"error": "the screen doesn't support VRR"})}


@tool("display_screenshot", "system", "Save a screenshot in Pictures/Screenshots.", permission="reversible")
def display_screenshot() -> dict:
    from voicepilot.skills import htpc

    ok, message = htpc.screenshot()
    return {"ok": bool(ok), "message": message}


def keep() -> bool:
    with _lock:
        timer, _pending["timer"], _pending["undo"] = _pending["timer"], None, None
    if timer:
        timer.cancel()
        return True
    return False


def revert() -> bool:
    with _lock:
        undo, timer = _pending["undo"], _pending["timer"]
        _pending["timer"] = _pending["undo"] = None
    if timer:
        timer.cancel()
    return bool(undo) and _apply(undo)


@tool("display_set", "system", "Change a desktop screen: resolution ('1080p', '4k', '2560x1440'), refresh "
      "rate (Hz), hdr (true/false), scale (1, 1.25, 1.5, 2). It switches back by itself after 15 seconds unless "
      "the user says 'keep it'. output = the screen's name when there are several.",
      {"resolution": {"type": "string"}, "refresh": {"type": "integer"}, "hdr": {"type": "boolean"},
       "scale": {"type": "number"}, "output": {"type": "string"}}, permission="reversible")
def display_set(resolution: str = "", refresh: int = 0, hdr: bool | None = None, scale: float | None = None,
                output: str = "") -> dict:
    if _session() == "gamescope":
        return {"ok": False, "error": "Game Mode: use the gamescope or Steam display tools"}
    outs = [o for o in _outputs() if o.get("enabled")]
    o = next((x for x in outs if output and output.lower() in x["name"].lower()), outs[0] if outs else None)
    if o is None:
        return {"ok": False, "error": "no screen found"}
    before = _view(o)
    name = o["name"]
    args, undo = [], []
    if resolution or refresh:
        mode = _pick_mode(o, resolution, int(refresh or 0))
        if mode is None:
            return {"ok": False, "error": f"{name} has no {resolution or ''} {refresh or ''} mode".strip(),
                    "modes": sorted({m["name"] for m in o.get("modes") or []})[:15]}
        args.append(f"output.{name}.mode.{mode['id']}")
        undo.append(f"output.{name}.mode.{o.get('currentModeId')}")
    if hdr is not None:
        args.append(f"output.{name}.hdr.{'enable' if hdr else 'disable'}")
        undo.append(f"output.{name}.hdr.{'enable' if before['hdr'] else 'disable'}")
    if scale:
        args.append(f"output.{name}.scale.{scale}")
        undo.append(f"output.{name}.scale.{before['scale']}")
    if not args:
        return {"ok": False, "error": "nothing to change"}
    if not _apply(args):
        return {"ok": False, "error": "kscreen-doctor refused the change"}
    keep()  # a newer change replaces the older pending one
    timer = threading.Timer(REVERT_S, revert)
    timer.daemon = True
    with _lock:
        _pending.update(timer=timer, undo=undo)
    timer.start()
    after = _view(next((x for x in _outputs() if x["name"] == name), o))
    return {"ok": True, "before": before, "after": after,
            "note": f"Tell the user: it switches back in {REVERT_S} seconds unless they say 'keep it'."}


_KEEP = re.compile(r"^\W*(keep (it|this|that|the (display|resolution|screen|change))|looks good|that'?s fine)\W*$", re.I)
_UNDO = re.compile(r"^\W*(switch (it )?back|revert( it)?|undo( that| it)?|go back)\W*$", re.I)
