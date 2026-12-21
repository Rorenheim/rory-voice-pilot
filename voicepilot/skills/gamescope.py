"""Game Mode (gamescope) display controls.

Steam's Quick Access "Performance" panel drives gamescope by setting properties on the root
window of gamescope's Xwayland display; Rory sets the same ones with xprop:

  GAMESCOPE_FPS_LIMIT            frame limit (0 = off)
  GAMESCOPE_NEW_SCALING_FILTER   linear 0, nearest 1, fsr 2, nis 3, pixel 4
  GAMESCOPE_NEW_SCALING_SCALER   auto 0, integer 1, fit 2, fill 3, stretch 4
  GAMESCOPE_FSR_SHARPNESS        0 (sharpest) .. 20 (softest)
  GAMESCOPE_VRR_ENABLED          variable refresh rate 1/0
  GAMESCOPE_ALLOW_TEARING        1/0
  GAMESCOPE_COMPOSITE_FORCE      force composition 1/0
  GAMESCOPE_COLOR_NIGHT_MODE     3 floats: amount, hue, saturation
HDR uses the gamescopectl convar hdr_enabled. Steam may set its own values again when you
change them in its panel; the last writer wins.

On the KDE desktop there is no gamescope: VRR goes through kscreen-doctor; frame limits and
scaling filters are reported as Game Mode only.
"""

from __future__ import annotations

import logging
import re
import struct
import subprocess

from voicepilot.control import session

log = logging.getLogger("voicepilot")

FILTERS = {"linear": 0, "bilinear": 0, "nearest": 1, "fsr": 2, "amd": 2, "nis": 3, "nvidia": 3, "pixel": 4, "sgsr": 5}
SCALERS = {"auto": 0, "integer": 1, "fit": 2, "fill": 3, "stretch": 4}
SETTINGS = ("fps limit", "scaling filter", "scaler", "sharpness", "vrr", "tearing", "hdr", "night mode",
            "force composition")


def _on(value: str) -> bool | None:
    low = value.lower()
    if re.search(r"\b(on|enable|enabled|yes|true|1)\b", low):
        return True
    if re.search(r"\b(off|disable|disabled|no|false|0)\b", low):
        return False
    return None


def _xprop(atom: str, values: list[int]) -> tuple[bool, str]:
    env = session.env()
    argv = ["xprop", "-root", "-f", atom, "32c", "-set", atom, ",".join(str(int(v)) for v in values)]
    try:
        proc = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()[:200]
    log.info("gamescope: %s = %s (DISPLAY=%s)", atom, values, env.get("DISPLAY"))
    return True, ""


def _desktop(setting: str, value: str) -> tuple[bool, str]:
    if setting == "vrr":
        want = _on(value)
        if want is None:
            return False, "Say VRR on or off."
        out = subprocess.run(["kscreen-doctor", "-o"], capture_output=True, text=True, timeout=5).stdout
        outputs = re.findall(r"Output: \S*\s*\d+\s+(\S+)", re.sub(r"\x1b\[[0-9;]*m", "", out))
        if not outputs:
            return False, "No display found."
        policy = "automatic" if want else "never"
        for name in outputs:
            subprocess.run(["kscreen-doctor", f"output.{name}.vrrpolicy.{policy}"], capture_output=True, timeout=5)
        return True, f"Variable refresh rate {'on' if want else 'off'} on {', '.join(outputs)}."
    if setting == "hdr":
        return False, "On the desktop, use “turn HDR on/off”."
    return False, f"{setting.capitalize()} is a Game Mode setting; start Steam's Game Mode first."


def apply(setting: str, value: str) -> tuple[bool, str]:
    setting = setting.lower().strip()
    value = (value or "").strip()
    for name in SETTINGS:
        if name in setting or setting in name:
            setting = name
            break
    if session.session() != "gamescope":
        return _desktop(setting, value)
    number = re.search(r"\d+(\.\d+)?", value)
    if setting == "fps limit":
        fps = 0 if (_on(value) is False or "unlimited" in value.lower() or "no limit" in value.lower()) else \
            int(float(number.group())) if number else None
        if fps is None:
            return False, "What frame limit? For example 40 or 60, or off."
        ok, err = _xprop("GAMESCOPE_FPS_LIMIT", [fps])
        return ok, (f"Frame limit {'off' if fps == 0 else f'{fps} fps'}." if ok else err)
    if setting == "scaling filter":
        key = next((k for k in FILTERS if k in value.lower()), None)
        if key is None:
            return False, "Which filter: FSR, NIS, linear, nearest or pixel?"
        ok, err = _xprop("GAMESCOPE_NEW_SCALING_FILTER", [FILTERS[key]])
        return ok, (f"Scaling filter {key.upper() if key in ('fsr', 'nis') else key}." if ok else err)
    if setting == "scaler":
        key = next((k for k in SCALERS if k in value.lower()), None)
        if key is None:
            return False, "Which scaling: auto, integer, fit, fill or stretch?"
        ok, err = _xprop("GAMESCOPE_NEW_SCALING_SCALER", [SCALERS[key]])
        return ok, (f"Scaling mode {key}." if ok else err)
    if setting == "sharpness":
        if not number:
            return False, "Sharpness from 0 (softest) to 20 (sharpest)?"
        sharp = max(0, min(20, int(float(number.group()))))
        ok, err = _xprop("GAMESCOPE_FSR_SHARPNESS", [20 - sharp])  # gamescope: 0 = sharpest
        return ok, (f"Upscaling sharpness {sharp} of 20." if ok else err)
    if setting in ("vrr", "tearing", "force composition"):
        want = _on(value)
        if want is None:
            return False, f"Say {setting} on or off."
        atom = {"vrr": "GAMESCOPE_VRR_ENABLED", "tearing": "GAMESCOPE_ALLOW_TEARING",
                "force composition": "GAMESCOPE_COMPOSITE_FORCE"}[setting]
        ok, err = _xprop(atom, [1 if want else 0])
        return ok, (f"{setting.upper() if setting == 'vrr' else setting.capitalize()} {'on' if want else 'off'}." if ok else err)
    if setting == "night mode":
        want = _on(value)
        amount = 0.0 if want is False else (float(number.group()) / 100 if number else 0.5)
        bits = [struct.unpack("<I", struct.pack("<f", v))[0] for v in (max(0.0, min(1.0, amount)), 0.04, 0.8)]
        ok, err = _xprop("GAMESCOPE_COLOR_NIGHT_MODE", bits)
        return ok, (f"Night mode {'off' if amount == 0 else f'{int(amount * 100)}%'}." if ok else err)
    if setting == "hdr":
        want = _on(value)
        if want is None:
            return False, "Say HDR on or off."
        proc = session.gamescopectl(["hdr_enabled", "1" if want else "0"])
        ok = proc.returncode == 0
        return ok, (f"HDR {'on' if want else 'off'}." if ok else (proc.stderr or "gamescopectl failed")[:200])
    return False, "I can change: " + ", ".join(SETTINGS) + "."
