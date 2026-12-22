"""Installed Steam games and the game that is running now."""

import difflib
import os
import re
import signal
import time

_NOT_GAMES = {"228980"}  # Steamworks Common Redistributables
_TOOL_WORDS = ("proton", "steam linux runtime", "steamworks common", "redistributable", "easyanticheat runtime", "battleye runtime")
_APPID = re.compile(r"AppId=(\d+)")
_cache: tuple[float, list[dict]] = (0.0, [])


def installed() -> list[dict]:
    """[{appid, name}] for installed games, without Proton and runtimes. Cached for 60 s."""
    global _cache
    if time.monotonic() - _cache[0] < 60 and _cache[1]:
        return _cache[1]
    from voicepilot.integrations import steam

    found = {}
    for game in steam.installed():
        if not game["installed"] or game["appid"] in _NOT_GAMES or any(w in game["name"].lower() for w in _TOOL_WORDS):
            continue
        found[game["appid"]] = {"appid": game["appid"], "name": game["name"]}
    result = sorted(found.values(), key=lambda g: g["name"].lower())
    _cache = (time.monotonic(), result)
    return result


def sizes() -> dict[str, float]:
    """App id -> GB on disk, from Steam's own app manifests."""
    import glob
    import os

    from voicepilot.integrations import steam

    out = {}
    for lib in steam.libraries():
        for path in glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf")):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                continue
            size = re.search(r'"SizeOnDisk"\s+"(\d+)"', text)
            if size:
                out[re.search(r"_(\d+)\.acf$", path).group(1)] = round(int(size.group(1)) / 1e9, 1)
    return out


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


# ---- resolving a spoken game name ------------------------------------------------------------
_SOUND = str.maketrans({"d": "t", "b": "p", "g": "k", "c": "k", "q": "k", "z": "s", "v": "f", "w": "u"})
_ARTICLES = {"the", "a", "an", "game", "my"}


def sound_key(text: str) -> str:
    """A rough sound-alike key: voiced/unvoiced pairs merge, vowels after the first letter drop, word gaps
    vanish ("that lock" and "deadlock" both become "tlk"). Language-agnostic enough for mishearings."""
    words = [w for w in _norm(text).split() if w not in _ARTICLES]
    s = "".join(words).replace("ph", "f").replace("th", "t").replace("ck", "k").replace("x", "ks")
    s = s.translate(_SOUND)
    if not s:
        return ""
    out = s[0] + re.sub(r"[aeiouy]", "", s[1:])
    return re.sub(r"(.)\1+", r"\1", out)


def _short_name(name: str) -> str:
    return re.split(r"\s*[:\u2013\u2014-]\s+", name)[0].strip()


def _aliases() -> dict[str, str]:
    """Mishearings the user confirmed: normalized words -> appid."""
    try:
        from voicepilot.agent import store

        rows = store.rows("SELECT key, value FROM environment_facts WHERE key LIKE 'speech_alias:%'")
    except Exception:  # noqa: BLE001 - no memory store yet
        return {}
    return {r["key"].split(":", 1)[1]: str(r["value"]) for r in rows}


def learn_alias(said: str, game: dict) -> None:
    """Remember that these words meant this game (after the user confirmed or corrected it)."""
    key = _norm(said)
    if not key or key == _norm(game["name"]) or key == _norm(_short_name(game["name"])):
        return
    try:
        from voicepilot.agent import store

        store.execute("INSERT OR REPLACE INTO environment_facts (key, value, source, updated) VALUES (?,?,?,?)",
                      f"speech_alias:{key}", str(game["appid"]), "confirmed", time.time())
    except Exception:  # noqa: BLE001
        pass


def _similarity(said: str, name: str) -> float:
    q, n = _norm(said), _norm(name)
    text = difflib.SequenceMatcher(None, q, n).ratio()
    words = set(q.split()) - _ARTICLES
    if words:
        text = max(text, 0.6 * text + 0.4 * len(words & set(n.split())) / len(words))
    ks, kn = sound_key(said), sound_key(name)
    sound = difflib.SequenceMatcher(None, ks, kn).ratio() if ks and kn else 0.0
    return max(text, 0.9 * sound)


def resolve(said: str, library: list[dict] | None = None) -> dict:
    """What game did the user mean? {"status": exact|likely|ambiguous|none, "game", "options", "nearest"}.
    Only installed games count; callers decide to launch (exact), ask (likely/ambiguous) or explain (none)."""
    library = installed() if library is None else library
    key = _norm(said)
    if not key:
        return {"status": "none", "game": None, "options": [], "nearest": None}
    joined = key.replace(" ", "")
    for game in library:
        names = (_norm(game["name"]), _norm(_short_name(game["name"])))
        if key in names or joined in (n.replace(" ", "") for n in names) or key == str(game.get("appid")):
            return {"status": "exact", "game": game, "options": [game], "nearest": game}
    alias = _aliases().get(key) if library is not None else None
    if alias:
        hit = next((g for g in library if str(g["appid"]) == alias), None)
        if hit:
            return {"status": "exact", "game": hit, "options": [hit], "nearest": hit, "alias": True}
    scored = sorted(((max(_similarity(said, g["name"]), _similarity(said, _short_name(g["name"]))), g)
                     for g in library), key=lambda p: p[0], reverse=True)
    if not scored:
        return {"status": "none", "game": None, "options": [], "nearest": None}
    best, game = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    close = [g for score, g in scored[:3] if score >= 0.62 and best - score < 0.08]
    if best >= 0.62 and len(close) > 1:
        return {"status": "ambiguous", "game": None, "options": close, "nearest": game, "score": round(best, 2)}
    if best >= 0.62 and best - second >= 0.08:
        return {"status": "likely", "game": game, "options": [game], "nearest": game, "score": round(best, 2)}
    return {"status": "none", "game": None, "options": [], "nearest": game if best >= 0.45 else None,
            "score": round(best, 2)}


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


_OWN_SHORTCUT = 1 << 31  # app ids from here on are programs the user added to Steam, not Steam's games


def running() -> list[dict]:
    """[{appid, pid, name}] for every game Steam has started (one reaper per game). An app the user added to
    Steam (a browser, an editor) is no game: nothing about it is a game's settings, and no frames are at stake."""
    return [r for r in started() if not r["app"]]


def started() -> list[dict]:
    """Everything Steam has started: games, and with "app": True the other programs."""
    from voicepilot.integrations import apps

    names = {g["appid"]: g["name"] for g in installed()}
    found = []
    for pid, (_ppid, cmd) in _procs().items():
        if "reaper" not in cmd.split(" ", 1)[0] or "SteamLaunch" not in cmd:
            continue
        match = _APPID.search(cmd)
        if match and match.group(1) != "0":
            appid = match.group(1)
            program = apps.by_command(cmd.split(" -- ", 1)[1].strip()) if int(appid) >= _OWN_SHORTCUT and " -- " in cmd else None
            found.append({"appid": appid, "pid": pid, "name": names.get(appid) or (program or {}).get("name") or f"App {appid}",
                          "app": bool(program and not program["game"])})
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
