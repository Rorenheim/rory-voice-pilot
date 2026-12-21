"""Gamescope MCP server: Game Mode compositor state and controls.

Run: python3 -m voicepilot.integrations.gamescope_mcp.server   (stdio)

Gamescope is controlled through X properties on the root window of its own Xwayland display
(the same atoms Steam's Game Mode writes) and `gamescopectl` convars. Every set tool reads the
atom back and returns before / after / verified. Outside a gamescope session every tool answers
status "unsupported" with the reason; nothing pretends to succeed.
"""

from __future__ import annotations

import os
import re
import subprocess
import time

from mcp.server.mcpserver import MCPServer

from voicepilot.control import session

server = MCPServer("rory-gamescope", instructions="Game Mode (gamescope) display and session controls.")

FILTERS = {"linear": 0, "nearest": 1, "fsr": 2, "nis": 3, "pixel": 4}
SCALERS = {"auto": 0, "integer": 1, "fit": 2, "fill": 3, "stretch": 4}
WATCH = ("GAMESCOPE_FPS_LIMIT", "GAMESCOPE_NEW_SCALING_FILTER", "GAMESCOPE_NEW_SCALING_SCALER",
         "GAMESCOPE_FSR_SHARPNESS", "GAMESCOPE_VRR_ENABLED", "GAMESCOPE_VRR_CAPABLE", "GAMESCOPE_VRR_IN_USE",
         "GAMESCOPE_ALLOW_TEARING", "GAMESCOPE_COMPOSITE_FORCE", "GAMESCOPE_HDR_OUTPUT_FEEDBACK",
         "GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK", "GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUSED_APP_GFX",
         "GAMESCOPE_FOCUSED_WINDOW", "GAMESCOPE_DISPLAY_IS_EXTERNAL", "GAMESCOPE_COLOR_NIGHT_MODE")


def _unsupported(reason: str = "") -> dict:
    return {"ok": False, "status": "unsupported",
            "reason": reason or "No gamescope session is running (this is the KDE desktop). Start Game Mode."}


def _active() -> bool:
    return session.session() == "gamescope"


def _control_display() -> dict:
    """Env for Steam's control display (atoms live on gamescope's first Xwayland, where Steam runs)."""
    env = session.env()
    gs = session._gamescope_env()  # noqa: SLF001 - shared helper
    env["DISPLAY"] = gs.get("DISPLAY") or env.get("DISPLAY") or ":0"
    return env


def _atoms() -> dict:
    out = subprocess.run(["xprop", "-root", *WATCH], env=_control_display(), capture_output=True, text=True, timeout=4)
    found = {}
    for line in out.stdout.splitlines():
        m = re.match(r"(GAMESCOPE_\w+)\(\w+\) = (.*)", line)
        if m:
            values = [v.strip() for v in m.group(2).split(",")]
            nums = []
            for v in values:
                try:
                    nums.append(float(v) if "." in v else int(v))
                except ValueError:
                    nums.append(v)
            found[m.group(1)] = nums[0] if len(nums) == 1 else nums
    return found


def _set_atom(atom: str, values: list) -> str:
    fmt = "32c" if all(isinstance(v, int) for v in values) else "32f"
    proc = subprocess.run(["xprop", "-root", "-f", atom, fmt, "-set", atom, ",".join(str(v) for v in values)],
                          env=_control_display(), capture_output=True, text=True, timeout=4)
    return "" if proc.returncode == 0 else (proc.stderr or proc.stdout).strip()[:200]


def _change(atom: str, values: list, check) -> dict:
    if not _active():
        return _unsupported()
    before = _atoms().get(atom)
    error = _set_atom(atom, values)
    if error:
        return {"ok": False, "error": error, "before": before}
    time.sleep(0.25)
    after = _atoms().get(atom)
    return {"ok": True, "before": before, "after": after, "verified": bool(check(after)),
            "check": f"{atom} reads {after}"}


def _gamescopectl(*args: str) -> tuple[int, str]:
    try:
        proc = subprocess.run(["gamescopectl", *args], env=session.env(), capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, str(error)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


@server.tool(meta={"permission": "read"})
def get_sessions() -> dict:
    """List running gamescope processes and their displays."""
    pids = session.gamescope_pids()
    return {"ok": True, "sessions": [{"pid": p, "cmdline": session._cmdline(p)[:200]} for p in pids],  # noqa: SLF001
            "active_session": session.session()}


@server.tool(meta={"permission": "read"})
def get_active_session() -> dict:
    """Which session is live: 'gamescope' (Steam Game Mode) or 'desktop' (KDE), with its display."""
    if not _active():
        return {"ok": True, "session": "desktop", "game_mode": False}
    env = _control_display()
    return {"ok": True, "session": "gamescope", "game_mode": True, "display": env.get("DISPLAY"),
            "wayland_socket": session.gamescope_socket()}


@server.tool(meta={"permission": "read"})
def get_application() -> dict:
    """The app gamescope is showing now: its Steam app id (0 = Steam UI) and window."""
    if not _active():
        return _unsupported()
    atoms = _atoms()
    appid = atoms.get("GAMESCOPE_FOCUSED_APP")
    name = None
    if appid:
        from voicepilot.integrations import steam

        game = steam.find_game(str(appid))
        name = game["name"] if game else None
    return {"ok": True, "focused_appid": appid, "focused_app": name or ("Steam" if appid in (0, 769) else None),
            "focused_window": atoms.get("GAMESCOPE_FOCUSED_WINDOW")}


@server.tool(meta={"permission": "read"})
def get_display_state() -> dict:
    """FPS limit, scaling filter and scaler, FSR sharpness, VRR, tearing, HDR output, refresh rate."""
    if not _active():
        return _unsupported()
    a = _atoms()
    inv_f = {v: k for k, v in FILTERS.items()}
    inv_s = {v: k for k, v in SCALERS.items()}
    code, hdr = _gamescopectl("hdr_enabled")
    return {"ok": True, "fps_limit": a.get("GAMESCOPE_FPS_LIMIT", 0) or "off",
            "scaling_filter": inv_f.get(a.get("GAMESCOPE_NEW_SCALING_FILTER"), a.get("GAMESCOPE_NEW_SCALING_FILTER")),
            "scaler": inv_s.get(a.get("GAMESCOPE_NEW_SCALING_SCALER"), a.get("GAMESCOPE_NEW_SCALING_SCALER")),
            "fsr_sharpness": a.get("GAMESCOPE_FSR_SHARPNESS"), "vrr_enabled": a.get("GAMESCOPE_VRR_ENABLED"),
            "vrr_capable": a.get("GAMESCOPE_VRR_CAPABLE"), "vrr_in_use": a.get("GAMESCOPE_VRR_IN_USE"),
            "tearing_allowed": a.get("GAMESCOPE_ALLOW_TEARING"), "hdr_output": a.get("GAMESCOPE_HDR_OUTPUT_FEEDBACK"),
            "hdr_enabled": hdr if code == 0 else None,
            "refresh_hz": a.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"),
            "external_display": a.get("GAMESCOPE_DISPLAY_IS_EXTERNAL")}


@server.tool(meta={"permission": "read"})
def get_performance() -> dict:
    """What gamescope reports about performance (frame limit, VRR in use). Frame times need MangoHud."""
    if not _active():
        return _unsupported()
    a = _atoms()
    return {"ok": True, "fps_limit": a.get("GAMESCOPE_FPS_LIMIT", 0) or "off", "vrr_in_use": a.get("GAMESCOPE_VRR_IN_USE"),
            "refresh_hz": a.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"),
            "frame_times": "unsupported: gamescope does not publish frame times; enable the MangoHud overlay"}


@server.tool(meta={"permission": "read"})
def capture_screenshot() -> dict:
    """Save a gamescope screenshot of what is on screen now; returns the file path."""
    if not _active():
        return _unsupported()
    before = set(os.listdir("/tmp")) if os.path.isdir("/tmp") else set()
    code, out = _gamescopectl("screenshot")
    time.sleep(0.5)
    new = sorted(f for f in (set(os.listdir("/tmp")) - before) if f.startswith("gamescope"))
    return {"ok": code == 0, "path": f"/tmp/{new[-1]}" if new else None, "output": out[:200]}


@server.tool(meta={"permission": "reversible"})
def set_fps_limit(fps: int) -> dict:
    """Limit the frame rate. fps = 0 for no limit, otherwise e.g. 30, 40, 60."""
    fps = max(0, int(fps))
    return _change("GAMESCOPE_FPS_LIMIT", [fps], lambda after: (after or 0) == fps)


@server.tool(meta={"permission": "reversible"})
def set_scaling(filter: str = "", scaler: str = "", sharpness: int = -1) -> dict:  # noqa: A002 - MCP arg name
    """Upscaling: filter = fsr, nis, linear, nearest or pixel; scaler = auto, integer, fit, fill or stretch;
    sharpness = 0 (sharpest) .. 20 for FSR/NIS. Give any of them."""
    results = {}
    if filter:
        key = filter.lower().strip()
        if key not in FILTERS:
            return {"ok": False, "error": f"filter must be one of {list(FILTERS)}"}
        results["filter"] = _change("GAMESCOPE_NEW_SCALING_FILTER", [FILTERS[key]], lambda a: a == FILTERS[key])
    if scaler:
        key = scaler.lower().strip()
        if key not in SCALERS:
            return {"ok": False, "error": f"scaler must be one of {list(SCALERS)}"}
        results["scaler"] = _change("GAMESCOPE_NEW_SCALING_SCALER", [SCALERS[key]], lambda a: a == SCALERS[key])
    if sharpness >= 0:
        value = max(0, min(20, int(sharpness)))
        results["sharpness"] = _change("GAMESCOPE_FSR_SHARPNESS", [value], lambda a: a == value)
    if not results:
        return {"ok": False, "error": "give filter, scaler or sharpness"}
    if any(r.get("status") == "unsupported" for r in results.values()):
        return _unsupported()
    return {"ok": all(r.get("ok") for r in results.values()),
            "verified": all(r.get("verified") for r in results.values()), "changes": results}


@server.tool(meta={"permission": "reversible"})
def set_vrr(enabled: bool) -> dict:
    """Turn variable refresh rate (FreeSync/VRR) on or off."""
    want = 1 if enabled else 0
    return _change("GAMESCOPE_VRR_ENABLED", [want], lambda a: a == want)


@server.tool(meta={"permission": "reversible"})
def set_tearing(allowed: bool) -> dict:
    """Allow or forbid screen tearing (lower latency when allowed)."""
    want = 1 if allowed else 0
    return _change("GAMESCOPE_ALLOW_TEARING", [want], lambda a: a == want)


@server.tool(meta={"permission": "reversible"})
def set_hdr(enabled: bool) -> dict:
    """Turn HDR output on or off (needs an HDR display)."""
    if not _active():
        return _unsupported()
    _c, before = _gamescopectl("hdr_enabled")
    code, out = _gamescopectl("hdr_enabled", "1" if enabled else "0")
    if code != 0:
        return {"ok": False, "error": out[:200], "before": before}
    time.sleep(0.3)
    _c, after = _gamescopectl("hdr_enabled")
    return {"ok": True, "before": before, "after": after,
            "verified": ("1" in after or "true" in after.lower()) == bool(enabled), "check": f"hdr_enabled: {after}"}


@server.tool(meta={"permission": "read"})
def verify_configuration(fps_limit: int = -1, filter: str = "", scaler: str = "", vrr: int = -1,  # noqa: A002
                         tearing: int = -1) -> dict:
    """Re-read the display state and compare with the given expected values (-1 / "" = don't check)."""
    if not _active():
        return _unsupported()
    a = _atoms()
    checks = {}
    if fps_limit >= 0:
        checks["fps_limit"] = (a.get("GAMESCOPE_FPS_LIMIT", 0) or 0) == fps_limit
    if filter:
        checks["filter"] = a.get("GAMESCOPE_NEW_SCALING_FILTER") == FILTERS.get(filter.lower())
    if scaler:
        checks["scaler"] = a.get("GAMESCOPE_NEW_SCALING_SCALER") == SCALERS.get(scaler.lower())
    if vrr >= 0:
        checks["vrr"] = a.get("GAMESCOPE_VRR_ENABLED") == vrr
    if tearing >= 0:
        checks["tearing"] = a.get("GAMESCOPE_ALLOW_TEARING") == tearing
    return {"ok": True, "verified": all(checks.values()) if checks else None, "checks": checks}


if __name__ == "__main__":
    server.run("stdio")
