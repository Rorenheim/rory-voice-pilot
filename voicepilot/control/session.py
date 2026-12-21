"""Live graphical session: Gamescope Game Mode or the KDE desktop."""

from __future__ import annotations

import logging
import os
import re
import stat
import subprocess

from voicepilot.core import config

log = logging.getLogger("voicepilot")

_ENV_KEYS = (
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "XDG_RUNTIME_DIR",
    "GAMESCOPE_WAYLAND_DISPLAY",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "DBUS_SESSION_BUS_ADDRESS",
    "LIBEI_SOCKET",
)


def _runtime() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or config.RUNTIME_DIR


def _read_environ(pid: int) -> dict[str, str]:
    try:
        with open(f"/proc/{pid}/environ", "rb") as handle:
            raw = handle.read()
    except OSError:
        return {}
    out = {}
    for item in raw.split(b"\0"):
        if b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        try:
            out[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
        except Exception:
            continue
    return out


def _proc_name(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/comm", "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _cmdline(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            return handle.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        return ""


def _user_pids() -> list[int]:
    uid = os.getuid()
    found = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            if os.stat(f"/proc/{pid}").st_uid != uid:
                continue
        except OSError:
            continue
        found.append(pid)
    return found


_DESKTOPS = {"kwin_wayland", "kwin_x11", "gnome-shell", "mutter", "Hyprland", "sway", "cosmic-comp", "niri",
             "wayfire", "labwc", "xfwm4", "cinnamon", "weston"}


def _is_nested(pid: int) -> bool:
    """A gamescope window on a desktop (a game's launch option, or started by hand) is not Game Mode.
    Game Mode's gamescope has Steam inside it; a nested one has Steam or the desktop above it."""
    parent, hops = _ppid(pid), 0
    while parent and parent > 1 and hops < 30:
        if _proc_name(parent) in _DESKTOPS | {"steam", "plasmashell", "reaper", "pressure-vessel", "konsole"}:
            return True
        parent, hops = _ppid(parent), hops + 1
    args = _cmdline(pid).split(" -- ", 1)[0].split()
    if re.search(r"--backend[ =](headless|wayland|sdl)\b", " ".join(args)):
        return True  # it draws into a window or nowhere; Game Mode owns the screen
    if "--steam" in args or "-e" in args:
        return False
    return any(_proc_name(p) in _DESKTOPS for p in _user_pids())


def gamescope_pids() -> list[int]:
    """Game Mode's compositor processes; nested gamescope windows are left out."""
    return [p for p in all_gamescope_pids() if not _is_nested(p)]


def all_gamescope_pids() -> list[int]:
    pids = []
    for pid in _user_pids():
        name = _proc_name(pid)
        cmd = _cmdline(pid)
        base = os.path.basename(cmd.split(" ", 1)[0]) if cmd else ""
        if name == "gamescope" or base == "gamescope":
            pids.append(pid)
    return pids


def _ppid(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        rest = text[text.rfind(")") + 2 :].split()
        return int(rest[1])
    except (OSError, IndexError, ValueError):
        return None


def _gamescope_family() -> list[int]:
    roots = set(gamescope_pids())
    if not roots:
        return []
    family = set(roots)
    changed = True
    while changed:
        changed = False
        for pid in _user_pids():
            if pid in family:
                continue
            parent = _ppid(pid)
            if parent in family:
                family.add(pid)
                changed = True
    return sorted(family)


def _gamescope_env() -> dict[str, str]:
    """Prefer env from Gamescope clients; the compositor process may hide its environ."""
    collected: dict[str, str] = {}
    ranked: list[tuple[int, dict[str, str]]] = []
    for pid in _gamescope_family():
        env = _read_environ(pid)
        if not env:
            continue
        score = 0
        if env.get("GAMESCOPE_WAYLAND_DISPLAY"):
            score += 2
        if (env.get("WAYLAND_DISPLAY") or "").startswith("gamescope-"):
            score += 2
        if env.get("DISPLAY"):
            score += 1
        ranked.append((score, env))
    for _score, env in sorted(ranked, key=lambda item: item[0]):
        collected.update(env)
    return collected


def _is_socket(path: str) -> bool:
    try:
        return stat.S_ISSOCK(os.stat(path).st_mode)
    except OSError:
        return False


def _runtime_sockets(prefix: str) -> list[str]:
    runtime = _runtime()
    names = []
    try:
        entries = os.listdir(runtime)
    except OSError:
        return names
    for name in sorted(entries):
        if name.endswith(".lock"):
            continue
        if name == prefix or name.startswith(prefix):
            if _is_socket(os.path.join(runtime, name)):
                names.append(name)
    return names


def _gamescope_display_name(value: str) -> bool:
    name = (value or "").strip()
    return bool(name) and name.startswith("gamescope-") and name.count("-") == 1


def gamescope_socket() -> str | None:
    """Wayland socket name clients and gamescopectl should use, if Game Mode is up."""
    if not gamescope_pids():
        return None
    for pid in gamescope_pids():
        env = _read_environ(pid)
        for key in ("GAMESCOPE_WAYLAND_DISPLAY", "WAYLAND_DISPLAY"):
            value = (env.get(key) or "").strip()
            if _gamescope_display_name(value) and _is_socket(os.path.join(_runtime(), value)):
                return value
    sockets = [name for name in _runtime_sockets("gamescope-") if _gamescope_display_name(name)]
    if sockets:
        return sockets[0]
    for name in ("gamescope-0", "gamescope-1"):
        if _is_socket(os.path.join(_runtime(), name)):
            return name
    return "gamescope-0"


def gamescope_ei_socket() -> str | None:
    """libei/EIS socket Gamescope creates as {wayland name}-ei."""
    sock = gamescope_socket()
    if not sock:
        return None
    name = f"{sock}-ei"
    if _is_socket(os.path.join(_runtime(), name)):
        return name
    env_name = (os.environ.get("LIBEI_SOCKET") or "").strip()
    if env_name and _is_socket(os.path.join(_runtime(), os.path.basename(env_name))):
        return os.path.basename(env_name)
    for candidate in ("gamescope-0-ei", "gamescope-1-ei"):
        if _is_socket(os.path.join(_runtime(), candidate)):
            return candidate
    return name


def session() -> str:
    return "gamescope" if gamescope_pids() else "desktop"


def _systemd_env() -> dict[str, str]:
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "show-environment"],
            capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if proc.returncode != 0:
        return {}
    out = {}
    for line in proc.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key] = value
    return out


def _desktop_wayland() -> str | None:
    sockets = _runtime_sockets("wayland-")
    if "wayland-1" in sockets:
        return "wayland-1"
    if "wayland-0" in sockets:
        return "wayland-0"
    return sockets[0] if sockets else None


def env() -> dict[str, str]:
    """Environment for GUI children. Resolved on every call so session switches work."""
    merged = dict(os.environ)
    merged.update({k: v for k, v in _systemd_env().items() if v})
    runtime = _runtime()
    merged["XDG_RUNTIME_DIR"] = runtime
    sock = gamescope_socket()
    if sock:
        gs_env = _gamescope_env()
        merged.update({k: gs_env[k] for k in _ENV_KEYS if gs_env.get(k)})
        merged["GAMESCOPE_WAYLAND_DISPLAY"] = sock
        merged["WAYLAND_DISPLAY"] = sock
        display = gs_env.get("STEAM_GAME_DISPLAY_0") or gs_env.get("DISPLAY") or merged.get("DISPLAY") or ":0"
        merged["DISPLAY"] = display
        merged["XDG_CURRENT_DESKTOP"] = gs_env.get("XDG_CURRENT_DESKTOP") or "gamescope"
        ei = gamescope_ei_socket()
        if ei:
            merged["LIBEI_SOCKET"] = ei
        return merged
    wayland = merged.get("WAYLAND_DISPLAY") or _desktop_wayland()
    if wayland and not _is_socket(os.path.join(runtime, wayland)):
        wayland = _desktop_wayland()
    if wayland:
        merged["WAYLAND_DISPLAY"] = wayland
    if not merged.get("DISPLAY"):
        merged["DISPLAY"] = ":0"
    merged.pop("GAMESCOPE_WAYLAND_DISPLAY", None)
    merged.pop("LIBEI_SOCKET", None)
    return merged


def apply() -> dict[str, str]:
    """Copy the live session env into this process so later children inherit it."""
    current = env()
    for key in _ENV_KEYS:
        value = current.get(key)
        if value:
            os.environ[key] = value
        elif key in ("GAMESCOPE_WAYLAND_DISPLAY", "LIBEI_SOCKET"):
            os.environ.pop(key, None)
    return current


def run(argv: list[str], timeout: float = 6, **kwargs) -> subprocess.CompletedProcess:
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    return subprocess.run(argv, env=env(), timeout=timeout, **kwargs)


def popen(argv: list[str], **kwargs) -> subprocess.Popen:
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    kwargs.setdefault("start_new_session", True)
    return subprocess.Popen(argv, env=env(), **kwargs)


def gamescopectl(args: list[str], timeout: float = 6) -> subprocess.CompletedProcess:
    sock = gamescope_socket() or ("gamescope-0" if gamescope_pids() else None)
    if not sock:
        raise RuntimeError("Gamescope is not running.")
    current = env()
    current["GAMESCOPE_WAYLAND_DISPLAY"] = sock
    return subprocess.run(
        ["gamescopectl", *args],
        env=current,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
