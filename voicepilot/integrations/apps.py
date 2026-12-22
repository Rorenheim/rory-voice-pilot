"""Installed Linux apps, from their .desktop files (system, user, Flatpak, Snap)."""

from __future__ import annotations

import configparser
import functools
import glob
import os
import re
import shlex
import shutil

DIRS = ("~/.local/share/applications", "~/.local/share/flatpak/exports/share/applications",
        "/var/lib/flatpak/exports/share/applications", "/usr/local/share/applications", "/usr/share/applications",
        "/var/lib/snapd/desktop/applications")


def installed() -> list[dict]:
    """[{"name", "exe", "args", "command"}] for every app a menu would show."""
    out: dict[str, dict] = {}
    for directory in DIRS:
        for path in glob.glob(os.path.join(os.path.expanduser(directory), "*.desktop")):
            entry = read(path)
            if entry and entry["name"].lower() not in out:
                out[entry["name"].lower()] = entry
    return list(out.values())


def read(path: str) -> dict | None:
    parser = configparser.RawConfigParser(strict=False)
    try:
        parser.read(path, encoding="utf-8")
        d = parser["Desktop Entry"]
    except (configparser.Error, KeyError, OSError, UnicodeDecodeError):
        return None
    if d.get("type") != "Application" or "true" in (d.get("nodisplay", "").lower(), d.get("hidden", "").lower()):
        return None
    try:  # field codes (%u, %F ...) stand for files the launcher passes; there are none here
        parts = [p for p in shlex.split(d.get("exec", "")) if not re.fullmatch(r"%\w|@@\w?", p)]
    except ValueError:
        return None
    if not parts or not d.get("name"):
        return None
    exe = shutil.which(parts[0]) or parts[0]
    return {"name": d["name"], "exe": exe, "args": shlex.join(parts[1:]), "command": shlex.join([exe, *parts[1:]]),
            "game": "game" in d.get("categories", "").lower()}


@functools.lru_cache(maxsize=64)
def by_command(command: str) -> dict | None:
    """The installed app this command line starts (the editor behind /usr/share/cursor/cursor), if there is one."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    if not words:
        return None
    exe = os.path.realpath(shutil.which(words[0]) or words[0])
    base = os.path.basename(exe).lower()
    apps = [a for a in installed() if base not in _RUNNERS]
    return next((a for a in apps if os.path.realpath(a["exe"]) == exe), None) or \
        next((a for a in apps if os.path.basename(a["exe"]).lower() == base), None)


_RUNNERS = {"env", "sh", "bash", "python", "python3", "flatpak", "wine", "proton", "gamescope", "steam"}


def find(name: str) -> dict | None:
    want = re.sub(r"\W+", " ", name).strip().lower()
    apps = installed()
    if not want:
        return None
    same = [a for a in apps if re.sub(r"\W+", " ", a["name"]).strip().lower() == want]
    if same:
        return same[0]
    near = [a for a in apps if set(want.split()) <= set(re.sub(r"\W+", " ", a["name"]).lower().split())]
    return min(near, key=lambda a: len(a["name"])) if near else None
