"""Installed Steam games (via htpc_core) and the game that is running now."""

import difflib
import os
import re
import signal
import subprocess
import sys
import time

from voicepilot.core import config

_HTPC = os.path.join(config.HOME, ".local", "share", "htpc-control")
if os.path.isdir(os.path.join(_HTPC, "htpc_core")) and _HTPC not in sys.path:
    sys.path.insert(0, _HTPC)

_TOOL_WORDS = ("proton", "steam linux runtime", "steamworks common", "redistributable", "easyanticheat runtime", "battleye runtime")
_APPID = re.compile(r"AppId=(\d+)")
_cache: tuple[float, list[dict]] = (0.0, [])


def installed() -> list[dict]:
    """[{appid, name}] for installed games, without Proton and runtimes. Cached for 60 s."""
    global _cache
    if time.monotonic() - _cache[0] < 60 and _cache[1]:
        return _cache[1]
    from htpc_core import games as htpc_games

    snap = htpc_games.snapshot()
    found = {}
    for library in snap.get("libraries", []):
        for game in library.get("games", []):
            name = str(game.get("name") or "")
            if not game.get("installed") or any(word in name.lower() for word in _TOOL_WORDS):
                continue
            found[str(game["appid"])] = {"appid": str(game["appid"]), "name": name}
    result = sorted(found.values(), key=lambda g: g["name"].lower())
    _cache = (time.monotonic(), result)
    return result


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.lower().replace("&", "and")).strip()


def candidates(query: str, limit: int = 8) -> list[dict]:
    """Games ranked by how well their name matches what was said."""
    q = _norm(query)
    if not q:
        return []
    scored = []
    for game in installed():
        name = _norm(game["name"])
        ratio = difflib.SequenceMatcher(None, q, name).ratio()
        if q in name or name in q:
            ratio += 0.5
        words = set(q.split())
        if words:
            ratio += 0.3 * len(words & set(name.split())) / len(words)
        scored.append((ratio, game))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [dict(game, score=round(score, 3)) for score, game in scored[:limit]]


def _procs() -> dict[int, tuple[int, str]]:
    """pid -> (ppid, cmdline)"""
    out = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as handle:
                stat = handle.read().decode("utf-8", "replace")
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                cmd = handle.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except (OSError, IndexError, ValueError):
            continue
        out[int(entry)] = (ppid, cmd)
    return out


def running() -> list[dict]:
    """[{appid, pid, name}] for every game Steam has started (one reaper per game)."""
    names = {g["appid"]: g["name"] for g in installed()}
    found = []
    for pid, (_ppid, cmd) in _procs().items():
        if "reaper" not in cmd.split(" ", 1)[0] or "SteamLaunch" not in cmd:
            continue
        match = _APPID.search(cmd)
        if match and match.group(1) != "0":
            appid = match.group(1)
            found.append({"appid": appid, "pid": pid, "name": names.get(appid, f"App {appid}")})
    return found


def game_running() -> bool:
    return bool(running())


def launch(appid: str) -> None:
    from voicepilot.control import session

    session.popen(["steam", f"steam://rungameid/{appid}"])


def close(reaper_pid: int, grace: float = 10.0) -> bool:
    """SIGTERM the game's whole process tree, SIGKILL whatever is left after grace seconds."""
    procs = _procs()
    children: dict[int, list[int]] = {}
    for pid, (ppid, _cmd) in procs.items():
        children.setdefault(ppid, []).append(pid)
    tree, stack = [], [reaper_pid]
    while stack:
        pid = stack.pop()
        tree.append(pid)
        stack.extend(children.get(pid, []))
    # Leaves first, reaper last, so the game gets to handle SIGTERM itself.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in reversed(tree):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        deadline = time.monotonic() + (grace if sig == signal.SIGTERM else 2)
        while time.monotonic() < deadline:
            if not any(os.path.exists(f"/proc/{pid}") for pid in tree):
                return True
            time.sleep(0.25)
    return not any(os.path.exists(f"/proc/{pid}") for pid in tree)
