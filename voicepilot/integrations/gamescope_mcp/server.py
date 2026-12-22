"""Gamescope MCP server: Game Mode compositor state and controls.

Run: python3 -m voicepilot.integrations.gamescope_mcp.server   (stdio)

Gamescope is controlled through X properties on the root window of its own Xwayland display
(the same atoms Steam's Game Mode writes) and `gamescopectl` convars. Reading a property back only
proves that nobody overwrote it, so "verified" is True only when gamescope's own feedback (VRR, FSR,
HDR output, refresh rate, focused app) shows the effect. Without such feedback it is None: accepted,
effect not reported. It is False when the value did not stick. Outside a gamescope session every tool answers
outcome "unavailable" with the reason; nothing pretends to succeed.
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import time

from mcp.server.mcpserver import MCPServer

from voicepilot.control import session

server = MCPServer("rory-gamescope", instructions="Game Mode (gamescope) display and session controls.")

FILTERS = {"linear": 0, "nearest": 1, "fsr": 2, "nis": 3, "pixel": 4, "sgsr": 5}
SCALERS = {"auto": 0, "integer": 1, "fit": 2, "fill": 3, "stretch": 4}
WATCH = ("GAMESCOPE_FPS_LIMIT", "GAMESCOPE_NEW_SCALING_FILTER", "GAMESCOPE_NEW_SCALING_SCALER",
         "GAMESCOPE_FSR_SHARPNESS", "GAMESCOPE_FSR_FEEDBACK", "GAMESCOPE_VRR_ENABLED", "GAMESCOPE_VRR_CAPABLE", "GAMESCOPE_VRR_FEEDBACK",
         "GAMESCOPE_ALLOW_TEARING", "GAMESCOPE_COMPOSITE_FORCE", "GAMESCOPE_HDR_OUTPUT_FEEDBACK",
         "GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK", "GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUSED_APP_GFX",
         "GAMESCOPE_FOCUSED_WINDOW", "GAMESCOPE_DISPLAY_IS_EXTERNAL", "GAMESCOPE_COLOR_NIGHT_MODE", "GAMESCOPE_DISPLAY_HDR_ENABLED")

# Atoms gamescope reads as IEEE floats packed into 32-bit cardinals.
FLOAT_ATOMS = {"GAMESCOPE_COLOR_NIGHT_MODE", "GAMESCOPE_COLOR_SDR_GAMUT_WIDENESS",
               "GAMESCOPE_SDR_ON_HDR_CONTENT_BRIGHTNESS", "GAMESCOPE_HDR_INPUT_GAIN", "GAMESCOPE_SDR_INPUT_GAIN"}
STRING_ATOMS = {"GAMESCOPE_RESHADE_EFFECT", "GAMESCOPE_DISPLAY_MODE_LIST_EXTERNAL"}
RESHADE_DIR = os.path.expanduser("~/.local/share/gamescope/reshade/Shaders")
BLUR_MODES = {"off": 0, "conditional": 1, "always": 2}


def _unsupported(reason: str = "") -> dict:
    return {"ok": False, "outcome": "unavailable",
            "reason": reason or "No gamescope session is running (this is the KDE desktop). Start Game Mode."}


def _active() -> bool:
    return session.session() == "gamescope"


def _control_display() -> dict:
    """Env for Steam's control display (atoms live on gamescope's first Xwayland, where Steam runs)."""
    env = session.env()
    gs = session._gamescope_env()  # noqa: SLF001 - shared helper
    # Games may run on a second Xwayland; gamescope listens to its settings on the first one.
    names = [gs.get("STEAM_GAME_DISPLAY_0"), gs.get("DISPLAY"), env.get("DISPLAY"), ":0", ":1"]
    env["DISPLAY"] = _first_xwayland(tuple(dict.fromkeys(n for n in names if n)))
    return env


_found_display = ""


def _first_xwayland(names: tuple) -> str:
    """The display that carries gamescope's values. A program started from a game's side has the other one."""
    global _found_display
    for name in dict.fromkeys((_found_display, *names)):
        if not name:
            continue
        try:
            out = subprocess.run(["xprop", "-root", "GAMESCOPE_XWAYLAND_SERVER_ID", "GAMESCOPE_FOCUSED_APP"],
                                 env=dict(os.environ, DISPLAY=name), capture_output=True, text=True, timeout=2).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if re.search(r"FOCUSED_APP\(\w+\) = \d", out) and not re.search(r"SERVER_ID\(\w+\) = [1-9]", out):
            _found_display = name
            return name
    return names[0] if names else ":0"


def _f2u(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", float(value)))[0]


def _u2f(value: int) -> float:
    return round(struct.unpack("<f", struct.pack("<I", int(value) & 0xFFFFFFFF))[0], 4)


def _atoms(names=WATCH) -> dict:
    out = subprocess.run(["xprop", "-root", *names], env=_control_display(), capture_output=True, text=True, timeout=4)
    found = {}
    for line in out.stdout.splitlines():
        m = re.match(r"(GAMESCOPE\w+)\(\w+\) = (.*)", line)
        if not m:
            continue
        name, raw = m.group(1), m.group(2)
        if name in STRING_ATOMS:
            found[name] = raw.strip().strip('"')
            continue
        nums = []
        for v in (v.strip() for v in raw.split(",")):
            try:
                nums.append(float(v) if "." in v else int(v))
            except ValueError:
                nums.append(v)
        if name in FLOAT_ATOMS:
            nums = [_u2f(n) if isinstance(n, int) else n for n in nums]
        found[name] = nums[0] if len(nums) == 1 else nums
    return found


def _set_atom(atom: str, values: list) -> str:
    if atom in STRING_ATOMS:
        args = ["-f", atom, "8s", "-set", atom, str(values[0] if values else "")]
    else:
        packed = [_f2u(v) if atom in FLOAT_ATOMS else int(v) for v in values]
        args = ["-f", atom, "32c", "-set", atom, ",".join(str(v) for v in packed)]
    proc = subprocess.run(["xprop", "-root", *args], env=_control_display(), capture_output=True, text=True, timeout=4)
    return "" if proc.returncode == 0 else (proc.stderr or proc.stdout).strip()[:200]


def _remove_atom(atom: str) -> str:
    proc = subprocess.run(["xprop", "-root", "-remove", atom], env=_control_display(),
                          capture_output=True, text=True, timeout=4)
    return "" if proc.returncode == 0 else (proc.stderr or proc.stdout).strip()[:200]


def _change(atom: str, values: list, check, effect=None) -> dict:
    """Write one property. check(after) = our value is still there; effect() = (True / False / None, words) from
    gamescope's own feedback, when it has any for this setting."""
    if not _active():
        return _unsupported()
    before = _atoms((atom,)).get(atom)
    error = _set_atom(atom, values)
    if error:
        return {"ok": False, "retry": True, "error": error, "before": before}
    time.sleep(0.25)
    after = _atoms((atom,)).get(atom)
    if not check(after):
        return {"ok": False, "retry": True, "before": before, "after": after, "verified": False,
                "error": "the setting did not stick; Steam may have set its own value again"}
    seen, words = effect() if effect is not None else (None, "")
    return {"ok": seen is not False, "before": before, "after": after, "verified": seen,
            "check": words or "gamescope accepted it; it doesn't report the effect of this setting"}


def _feedback(atom: str, want, seconds: float = 1.5):
    """Wait for a feedback property to reach a value; returns (reached, last value)."""
    end = time.monotonic() + seconds
    while True:
        now = _atoms((atom,)).get(atom)
        if now == want:
            return True, now
        if time.monotonic() >= end:
            return False, now
        time.sleep(0.2)


EXTERNAL_MODES = "drm_allow_dynamic_modes_for_external_display"


def _convar(name: str) -> str | None:
    """A console variable's value: gamescope prints "name: value" and then its description."""
    code, out = _gamescopectl(name)
    m = re.search(rf"\b{re.escape(name)}: *(\S+)", re.sub(r"\x1b\[[0-9;]*m", "", out))
    return m.group(1).lower() if code == 0 and m else None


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
    hdr = _convar("hdr_enabled")
    return {"ok": True, "fps_limit": a.get("GAMESCOPE_FPS_LIMIT", 0) or "off",
            "scaling_filter": inv_f.get(a.get("GAMESCOPE_NEW_SCALING_FILTER"), a.get("GAMESCOPE_NEW_SCALING_FILTER")),
            "scaler": inv_s.get(a.get("GAMESCOPE_NEW_SCALING_SCALER"), a.get("GAMESCOPE_NEW_SCALING_SCALER")),
            "fsr_sharpness": a.get("GAMESCOPE_FSR_SHARPNESS"), "vrr_enabled": a.get("GAMESCOPE_VRR_ENABLED"),
            "vrr_capable": a.get("GAMESCOPE_VRR_CAPABLE"), "vrr_in_use": a.get("GAMESCOPE_VRR_FEEDBACK"),
            "tearing_allowed": a.get("GAMESCOPE_ALLOW_TEARING"), "hdr_output": a.get("GAMESCOPE_HDR_OUTPUT_FEEDBACK"),
            "hdr_enabled": a.get("GAMESCOPE_DISPLAY_HDR_ENABLED", hdr),
            "fsr_in_use": a.get("GAMESCOPE_FSR_FEEDBACK"),
            "refresh_hz": a.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"),
            "external_display": a.get("GAMESCOPE_DISPLAY_IS_EXTERNAL")}


@server.tool(meta={"permission": "read"})
def get_performance() -> dict:
    """What gamescope reports about performance (frame limit, VRR in use). Frame times need MangoHud."""
    if not _active():
        return _unsupported()
    a = _atoms()
    return {"ok": True, "fps_limit": a.get("GAMESCOPE_FPS_LIMIT", 0) or "off", "vrr_in_use": a.get("GAMESCOPE_VRR_FEEDBACK"),
            "refresh_hz": a.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"),
            "frame_times": "not available: gamescope does not publish frame times; enable the MangoHud overlay"}


@server.tool(meta={"permission": "read"})
def capture_screenshot() -> dict:
    """Save a gamescope screenshot of what is on screen now; returns the file path."""
    if not _active():
        return _unsupported()
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", f"rory-gamescope-{int(time.time() * 1000)}.png")
    code, out = _gamescopectl("screenshot", path)
    for _ in range(30):  # gamescope writes the file on its next frame
        if os.path.exists(path) and os.path.getsize(path) > 0:
            break
        time.sleep(0.1)
    ok = os.path.exists(path)
    return {"ok": ok, "path": path if ok else None, "output": out[:200]}


@server.tool(meta={"permission": "reversible"})
def set_fps_limit(fps: int) -> dict:
    """Limit the frame rate. fps = 0 for no limit, otherwise e.g. 30, 40, 60."""
    fps = max(0, int(fps))
    return _change("GAMESCOPE_FPS_LIMIT", [fps], lambda after: (after or 0) == fps)


@server.tool(meta={"permission": "reversible"})
def set_scaling(filter: str = "", scaler: str = "", sharpness: int = -1) -> dict:  # noqa: A002 - MCP arg name
    """Upscaling: filter = fsr, nis, sgsr, linear, nearest or pixel; scaler = auto, integer, fit, fill or stretch;
    sharpness = 0 (sharpest) .. 20 for FSR/NIS. Give any of them."""
    results = {}
    if filter:
        key = filter.lower().strip()
        if key not in FILTERS:
            return {"ok": False, "error": f"filter must be one of {list(FILTERS)}"}
        def fsr():
            on = key == "fsr" and _atoms(("GAMESCOPE_FSR_FEEDBACK",)).get("GAMESCOPE_FSR_FEEDBACK") == 1
            return (True, "FSR is upscaling now") if on else (None, "it shows when a game renders below the screen's "
                                                                    "resolution")
        results["filter"] = _change("GAMESCOPE_NEW_SCALING_FILTER", [FILTERS[key]], lambda a: a == FILTERS[key], fsr)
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
    if any(r.get("outcome") == "unavailable" for r in results.values()):
        return _unsupported()
    marks = [r.get("verified") for r in results.values()]
    return {"ok": all(r.get("ok") for r in results.values()),
            "verified": False if False in marks else None if None in marks else True, "changes": results}


@server.tool(meta={"permission": "reversible"})
def set_vrr(enabled: bool) -> dict:
    """Turn variable refresh rate (FreeSync/VRR) on or off."""
    want = 1 if enabled else 0
    if enabled and _active() and _atoms(("GAMESCOPE_VRR_CAPABLE",)).get("GAMESCOPE_VRR_CAPABLE") == 0:
        return _unsupported("This screen, or its cable or port, doesn't offer VRR to gamescope.")

    def effect():
        reached, _now = _feedback("GAMESCOPE_VRR_FEEDBACK", want)
        if reached:
            return True, f"VRR is {'in use' if want else 'off'}"
        return None, "it is allowed; it becomes active while a game is drawing" if want else "switching off"
    return _change("GAMESCOPE_VRR_ENABLED", [want], lambda a: a == want, effect)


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
    a = _atoms(("GAMESCOPE_DISPLAY_SUPPORTS_HDR", "GAMESCOPE_HDR_OUTPUT_FEEDBACK"))
    if enabled and not a.get("GAMESCOPE_DISPLAY_SUPPORTS_HDR"):
        return _unsupported("This screen doesn't report HDR support to gamescope.")
    before = a.get("GAMESCOPE_HDR_OUTPUT_FEEDBACK")
    code, out = _gamescopectl("hdr_enabled", "1" if enabled else "0")
    if code != 0:
        return {"ok": False, "error": out[:200], "before": before}
    time.sleep(0.5)
    after = _atoms(("GAMESCOPE_HDR_OUTPUT_FEEDBACK",)).get("GAMESCOPE_HDR_OUTPUT_FEEDBACK")
    return {"ok": True, "before": before, "after": after, "verified": bool(after) == bool(enabled),
            "check": f"HDR output reads {after}"}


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


# ---- apps and focus ---------------------------------------------------------------------

def _game_names() -> dict[int, str]:
    try:
        from voicepilot.skills import games

        return {int(g["appid"]): g["name"] for g in games.installed() + games.started() if str(g.get("appid", "")).isdigit()}
    except Exception:  # noqa: BLE001
        return {}


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


@server.tool(meta={"permission": "read"})
def list_apps() -> dict:
    """Apps gamescope can show right now (games and Steam), with the focused one marked."""
    if not _active():
        return _unsupported()
    a = _atoms(("GAMESCOPE_FOCUSABLE_APPS", "GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUSABLE_WINDOWS"))
    names = _game_names()
    focused = a.get("GAMESCOPE_FOCUSED_APP")
    apps = [{"appid": appid, "name": names.get(appid, "Steam" if appid == 769 else f"app {appid}"),
             "focused": appid == focused} for appid in _as_list(a.get("GAMESCOPE_FOCUSABLE_APPS")) if appid]
    return {"ok": True, "apps": apps, "focused": focused}


@server.tool(meta={"permission": "read"})
def get_focus() -> dict:
    """Which app and window gamescope shows and sends input to."""
    if not _active():
        return _unsupported()
    a = _atoms(("GAMESCOPE_FOCUSED_APP", "GAMESCOPE_FOCUSED_APP_GFX", "GAMESCOPE_FOCUSED_WINDOW"))
    appid = a.get("GAMESCOPE_FOCUSED_APP")
    return {"ok": True, "appid": appid, "name": _game_names().get(appid, "Steam" if appid == 769 else ""),
            "window": a.get("GAMESCOPE_FOCUSED_WINDOW"), "gfx_appid": a.get("GAMESCOPE_FOCUSED_APP_GFX")}


STEAM = 769  # the app id gamescope knows Steam itself by


@server.tool(meta={"permission": "reversible"})
def focus_app(app: str) -> dict:
    """Bring an app to the front by Steam app id or game name (it must already be running).
    Steam may take focus back when its own UI opens."""
    if not _active():
        return _unsupported()
    listed = list_apps().get("apps") or []
    target = None
    if str(app).strip().isdigit():
        target = int(app)
    elif str(app).strip().lower() == "steam":  # always there, even when gamescope lists only the app in front
        target = STEAM
        listed = [*listed, {"appid": STEAM, "name": "Steam"}]
    else:
        words = set(re.findall(r"\w+", str(app).lower()))
        best = max(listed, key=lambda x: len(words & set(re.findall(r"\w+", x["name"].lower()))), default=None)
        if best and words & set(re.findall(r"\w+", best["name"].lower())):
            target = best["appid"]
    if target is None or target not in [x["appid"] for x in listed]:
        return {"ok": False, "error": f"{app!r} is not running in gamescope", "apps": listed}
    result = _change("GAMESCOPECTRL_BASELAYER_APPID", [target], lambda _a: True)
    time.sleep(0.2)
    now = _atoms(("GAMESCOPE_FOCUSED_APP",)).get("GAMESCOPE_FOCUSED_APP")
    return {**result, "verified": now == target, "check": f"focused app is {now}"}


# ---- display ----------------------------------------------------------------------------

@server.tool(meta={"permission": "read"})
def get_modes() -> dict:
    """Display modes and refresh rates the connected screen offers, and the current refresh rate."""
    if not _active():
        return _unsupported()
    a = _atoms(("GAMESCOPE_DISPLAY_MODE_LIST_EXTERNAL", "GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK",
                "GAMESCOPE_DISPLAY_IS_EXTERNAL", "GAMESCOPE_VRR_CAPABLE", "GAMESCOPE_DISPLAY_SUPPORTS_HDR"))
    modes = sorted(set(re.findall(r"\d+x\d+@\d+", str(a.get("GAMESCOPE_DISPLAY_MODE_LIST_EXTERNAL") or ""))))
    return {"ok": True, "modes": modes, "refresh_hz": a.get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK"),
            "external": a.get("GAMESCOPE_DISPLAY_IS_EXTERNAL"), "vrr_capable": a.get("GAMESCOPE_VRR_CAPABLE"),
            "hdr_capable": a.get("GAMESCOPE_DISPLAY_SUPPORTS_HDR")}


@server.tool(meta={"permission": "reversible"})
def set_refresh_rate(hz: int) -> dict:
    """Run the screen at this refresh rate (e.g. 60, 120). 0 = back to the screen's default."""
    if not _active():
        return _unsupported()
    hz = max(0, int(hz))
    external = _atoms(("GAMESCOPE_DISPLAY_IS_EXTERNAL",)).get("GAMESCOPE_DISPLAY_IS_EXTERNAL") == 1
    atom = "GAMESCOPE_DYNAMIC_REFRESH_EXTERNAL" if external else "GAMESCOPE_DYNAMIC_REFRESH"

    def reads() -> tuple[bool, object]:
        end = time.monotonic() + 2.5
        while True:
            now = _atoms(("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK",)).get("GAMESCOPE_DISPLAY_REFRESH_RATE_FEEDBACK")
            if (now is not None and abs(int(now) - hz) <= 1) or time.monotonic() >= end:
                return now is not None and abs(int(now) - hz) <= 1, now
            time.sleep(0.25)

    result = _change(atom, [hz], lambda a: a == hz)
    if not hz or not result.get("ok"):
        return result
    good, now = reads()
    if not good and external and _convar(EXTERNAL_MODES) == "false":
        # gamescope refuses to switch TVs and monitors unless this is on (its default is off)
        _gamescopectl(EXTERNAL_MODES, "true")
        _set_atom(atom, [0])
        time.sleep(0.2)
        result = _change(atom, [hz], lambda a: a == hz)
        good, now = reads()
        result["note"] = "allowed gamescope to switch the mode of external screens (until Game Mode restarts)"
    result.update(ok=good, verified=good, check=f"the screen runs at {now} Hz")
    if not good:
        result["error"] = f"the screen stayed at {now} Hz; it may not offer {hz} Hz at this resolution"
    return result


async def _steam_js(body: str):
    from voicepilot.integrations.steam_mcp import server as steam

    return await steam.js(body)


def _run_js(body: str):
    import asyncio

    try:
        return asyncio.run(_steam_js(body))
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:200]}


@server.tool(meta={"permission": "reversible"})
def set_game_resolution(app: str, resolution: str) -> dict:
    """The resolution a game renders at in Game Mode, e.g. '1920x1080', or 'default'.
    app = Steam app id or game name. Applies the next time the game starts."""
    if not str(app).strip().isdigit():
        words = set(re.findall(r"\w+", str(app).lower()))
        hits = sorted(((len(words & set(re.findall(r"\w+", n.lower()))), appid)
                       for appid, n in _game_names().items()), reverse=True)
        if not hits or hits[0][0] == 0:
            return {"ok": False, "error": f"no installed game matches {app!r}"}
        app = str(hits[0][1])
    res = "Default" if str(resolution).lower() in ("", "default", "native", "auto") else str(resolution)
    if not re.fullmatch(r"Default|\d{3,5}x\d{3,5}", res):
        return {"ok": False, "error": "resolution must look like 1920x1080, or 'default'"}
    body = (f"if (!SteamClient.Apps.SetAppResolutionOverride) return {{missing: true}};"
            f"const before = await SteamClient.Apps.GetResolutionOverrideForApp({int(app)});"
            f"await SteamClient.Apps.SetAppResolutionOverride({int(app)}, {res!r});"
            f"const after = await SteamClient.Apps.GetResolutionOverrideForApp({int(app)});"
            f"return {{before, after}};")
    out = _run_js(body)
    if not isinstance(out, dict) or out.get("missing") or out.get("error"):
        return _unsupported(f"Steam can't set a per-game resolution here ({out})")
    after = str(out.get("after") or "")
    return {"ok": True, "appid": int(app), "before": out.get("before"), "after": after,
            "verified": after.lower() == res.lower(), "check": f"Steam reports {after or 'nothing'}"}


@server.tool(meta={"permission": "reversible"})
def set_brightness(percent: int) -> dict:
    """Screen brightness in Game Mode, 0-100 (built-in screens; most TVs ignore it)."""
    if not _active():
        return _unsupported()
    value = max(0, min(100, int(percent))) / 100
    out = _run_js(f"if (!SteamClient.System.Display.SetBrightness) return {{missing: true}};"
                  f"await SteamClient.System.Display.SetBrightness({value}); return {{ok: true}};")
    if not isinstance(out, dict) or not out.get("ok"):
        return _unsupported(f"Steam can't set brightness here ({out})")
    return {"ok": True, "after": value, "verified": None, "check": "Steam has no brightness read-back"}


@server.tool(meta={"permission": "reversible"})
def set_underscan(level: int) -> dict:
    """Shrink the picture so a TV doesn't cut off the edges: 0 = off, 1-50 = how much."""
    if not _active():
        return _unsupported()
    level = max(0, min(50, int(level)))
    out = _run_js(f"const d = SteamClient.System.Display; if (!d.SetUnderscanLevel) return {{missing: true}};"
                  f"await d.EnableUnderscan({'true' if level else 'false'}); await d.SetUnderscanLevel({level});"
                  f"return {{ok: true}};")
    if not isinstance(out, dict) or not out.get("ok"):
        return _unsupported(f"Steam can't set underscan here ({out})")
    return {"ok": True, "after": level, "verified": None, "check": "Steam has no underscan read-back"}


# ---- performance and picture ------------------------------------------------------------

@server.tool(meta={"permission": "reversible"})
def set_composite_force(enabled: bool) -> dict:
    """Force gamescope to composite every frame (fixes some overlays and tearing, costs a little latency)."""
    want = 1 if enabled else 0
    return _change("GAMESCOPE_COMPOSITE_FORCE", [want], lambda a: a == want)


@server.tool(meta={"permission": "reversible"})
def set_low_latency(enabled: bool) -> dict:
    """Gamescope's low-latency frame pacing."""
    want = 1 if enabled else 0
    return _change("GAMESCOPE_LOW_LATENCY", [want], lambda a: a == want)


@server.tool(meta={"permission": "reversible"})
def set_night_mode(strength: int) -> dict:
    """Warm the colours for the evening: strength 0 (off) to 100."""
    if not _active():
        return _unsupported()
    amount = max(0, min(100, int(strength))) / 100
    before = _as_list(_atoms(("GAMESCOPE_COLOR_NIGHT_MODE",)).get("GAMESCOPE_COLOR_NIGHT_MODE"))
    hue, saturation = (before[1], before[2]) if len(before) >= 3 and before[2] else (0.08, 1.0)
    return _change("GAMESCOPE_COLOR_NIGHT_MODE", [amount, hue, saturation],
                   lambda a: bool(_as_list(a)) and abs(_as_list(a)[0] - amount) < 0.01)


@server.tool(meta={"permission": "reversible"})
def set_color_vibrance(percent: int) -> dict:
    """How vivid ordinary (SDR) colours look: 0 = accurate, 100 = most vivid."""
    value = max(0, min(100, int(percent))) / 100
    return _change("GAMESCOPE_COLOR_SDR_GAMUT_WIDENESS", [value], lambda a: a is not None and abs(a - value) < 0.01)


@server.tool(meta={"permission": "read"})
def list_reshade_effects() -> dict:
    """ReShade effect files gamescope can apply (from ~/.local/share/gamescope/reshade/Shaders)."""
    try:
        effects = sorted(f for f in os.listdir(RESHADE_DIR) if f.endswith(".fx"))
    except OSError:
        effects = []
    return {"ok": True, "effects": effects, "folder": RESHADE_DIR}


@server.tool(meta={"permission": "reversible"})
def set_reshade(effect: str = "", technique: int = 0) -> dict:
    """Apply a ReShade effect file over the game (a name from list_reshade_effects), or '' to remove it."""
    if not _active():
        return _unsupported()
    if not effect:
        error = _remove_atom("GAMESCOPE_RESHADE_EFFECT")
        after = _atoms(("GAMESCOPE_RESHADE_EFFECT",)).get("GAMESCOPE_RESHADE_EFFECT")
        return {"ok": not error, "error": error or None, "after": after, "verified": not after}
    effects = list_reshade_effects()["effects"]
    match = next((e for e in effects if e.lower() in (effect.lower(), effect.lower() + ".fx")), None)
    if match is None:
        return {"ok": False, "error": f"no effect {effect!r}", "effects": effects}
    _set_atom("GAMESCOPE_RESHADE_TECHNIQUE_IDX", [max(0, int(technique))])
    return _change("GAMESCOPE_RESHADE_EFFECT", [match], lambda a: a == match)


@server.tool(meta={"permission": "reversible"})
def set_blur(mode: str = "off", radius: int = 0) -> dict:
    """Blur behind overlays: mode off, conditional or always; radius in pixels."""
    key = (mode or "off").lower().strip()
    if key not in BLUR_MODES:
        return {"ok": False, "error": f"mode must be one of {list(BLUR_MODES)}"}
    result = _change("GAMESCOPE_BLUR_MODE", [BLUR_MODES[key]], lambda a: a == BLUR_MODES[key])
    if radius > 0 and result.get("ok"):
        result["radius"] = _change("GAMESCOPE_BLUR_RADIUS", [int(radius)], lambda a: a == int(radius))
    return result


# ---- HDR --------------------------------------------------------------------------------

@server.tool(meta={"permission": "read"})
def get_hdr_state() -> dict:
    """Whether the screen supports HDR, whether HDR output is on, and the SDR-in-HDR settings."""
    if not _active():
        return _unsupported()
    a = _atoms(("GAMESCOPE_DISPLAY_SUPPORTS_HDR", "GAMESCOPE_HDR_OUTPUT_FEEDBACK", "GAMESCOPE_DISPLAY_HDR_ENABLED",
                "GAMESCOPE_HDR_ITM_ENABLE", "GAMESCOPE_HDR_ITM_SDR_NITS", "GAMESCOPE_HDR_ITM_TARGET_NITS",
                "GAMESCOPE_SDR_ON_HDR_CONTENT_BRIGHTNESS"))
    return {"ok": True, "supported": a.get("GAMESCOPE_DISPLAY_SUPPORTS_HDR"),
            "output_on": a.get("GAMESCOPE_HDR_OUTPUT_FEEDBACK"), "enabled": a.get("GAMESCOPE_DISPLAY_HDR_ENABLED"),
            "inverse_tone_mapping": a.get("GAMESCOPE_HDR_ITM_ENABLE"),
            "itm_sdr_nits": a.get("GAMESCOPE_HDR_ITM_SDR_NITS"), "itm_target_nits": a.get("GAMESCOPE_HDR_ITM_TARGET_NITS"),
            "sdr_content_nits": a.get("GAMESCOPE_SDR_ON_HDR_CONTENT_BRIGHTNESS")}


@server.tool(meta={"permission": "reversible"})
def set_hdr_itm(enabled: bool, sdr_nits: int = 0, target_nits: int = 0) -> dict:
    """Fake HDR for SDR games (inverse tone mapping). Optional nits: sdr_nits ~100-400, target_nits ~400-1600."""
    want = 1 if enabled else 0
    result = _change("GAMESCOPE_HDR_ITM_ENABLE", [want], lambda a: a == want)
    if result.get("ok") and sdr_nits > 0:
        result["sdr_nits"] = _change("GAMESCOPE_HDR_ITM_SDR_NITS", [int(sdr_nits)], lambda a: a == int(sdr_nits))
    if result.get("ok") and target_nits > 0:
        result["target_nits"] = _change("GAMESCOPE_HDR_ITM_TARGET_NITS", [int(target_nits)],
                                        lambda a: a == int(target_nits))
    return result


@server.tool(meta={"permission": "reversible"})
def set_sdr_brightness_in_hdr(nits: int) -> dict:
    """How bright SDR games and menus look while HDR output is on (nits, ~100-500)."""
    value = float(max(50, min(1000, int(nits))))
    return _change("GAMESCOPE_SDR_ON_HDR_CONTENT_BRIGHTNESS", [value], lambda a: a is not None and abs(a - value) < 1)


# ---- console variables ------------------------------------------------------------------

# Debug knobs, backend internals and VR plumbing are never offered to the agent.
_BLOCKED_CONVARS = re.compile(r"^(debug_|drm_debug_|log_|composite_debug|hdr_heatmap|backend|vr_|disable|"
                              r"screenshot|set_|.*_debug|shutdown|help$|version$|focus_info|paint_|script_|surface_update)", re.I)


@server.tool(meta={"permission": "read"})
def list_convars() -> dict:
    """Gamescope's runtime settings (console variables) with their descriptions."""
    if not _active():
        return _unsupported()
    code, out = _gamescopectl("help")
    found = {}
    for line in out.splitlines():
        m = re.match(r"^([a-z][a-z0-9_]+):\s*(.*)$", line.strip())
        if m and not _BLOCKED_CONVARS.match(m.group(1)):
            found[m.group(1)] = m.group(2).strip()[:140]
    return {"ok": code == 0 and bool(found), "convars": found, "raw": "" if found else out[:400]}


@server.tool(meta={"permission": "reversible"})
def set_convar(name: str, value: str) -> dict:
    """Set one gamescope console variable from list_convars (debug and log variables are not allowed)."""
    if not _active():
        return _unsupported()
    name = (name or "").strip()
    known = list_convars().get("convars") or {}
    if name not in known:
        return {"ok": False, "error": f"unknown or blocked convar {name!r}", "known": sorted(known)[:40]}
    code, out = _gamescopectl(name, str(value))
    ok = code == 0 and "not found" not in out.lower()
    return {"ok": ok, "after": str(value), "output": out[:160], "verified": None if ok else False,
            "check": "gamescope accepted the value (it doesn't report convar values back)" if ok else out[:160]}


# ---- input: lets the agent operate any menu (never gameplay) -----------------------------

_devices = None


def _input():
    """Virtual input for clients that run this server on their own. Rory itself overrides these
    tools with its daemon's devices, so there is one virtual keyboard and pad, not two."""
    global _devices
    if _devices is None:
        from voicepilot.control.uinput import Devices

        _devices = Devices()
        _devices.start()
    return _devices


@server.tool(meta={"permission": "reversible"})
def click(x: int, y: int, button: str = "left") -> dict:
    """Click a point on screen; x and y from 0 (left/top) to 1000 (right/bottom), as read off a screenshot."""
    if not _active():
        return _unsupported()
    _input().click(max(0, min(1000, int(x))) / 1000, max(0, min(1000, int(y))) / 1000, button)
    return {"ok": True, "verified": None, "check": "take a screenshot to see the result"}


@server.tool(meta={"permission": "reversible"})
def press(buttons: str, repeat: int = 1) -> dict:
    """Press controller buttons in order, e.g. 'down down a', 'b', 'lb', 'start'. repeat = 1-10 times."""
    if not _active():
        return _unsupported()
    names = [b for b in re.split(r"[\s,]+", buttons or "") if b]
    if not names:
        return {"ok": False, "error": "give buttons"}
    dev = _input()
    pressed = []
    for _ in range(max(1, min(10, int(repeat)))):
        for name in names:
            pressed.append(name if dev.pad_button(name) else f"{name}?")
            time.sleep(0.12)
    bad = [n for n in pressed if n.endswith("?")]
    return {"ok": not bad, "pressed": pressed, "error": f"unknown buttons {sorted(set(bad))}" if bad else None}


@server.tool(meta={"permission": "reversible"})
def key(keys: str) -> dict:
    """Press keyboard keys in order: 'enter', 'esc', 'tab', 'up', 'f1', 'ctrl+a'."""
    if not _active():
        return _unsupported()
    dev = _input()
    done = [k for k in re.split(r"[\s,]+", keys or "") if k and dev.key(k)]
    return {"ok": bool(done), "pressed": done}


@server.tool(meta={"permission": "reversible"})
def type_text(text: str) -> dict:
    """Type text into whatever has focus (a chat or search box)."""
    if not _active():
        return _unsupported()
    _input().type_text(str(text)[:500])
    return {"ok": True, "typed": len(str(text)[:500])}


if __name__ == "__main__":
    server.run("stdio")
