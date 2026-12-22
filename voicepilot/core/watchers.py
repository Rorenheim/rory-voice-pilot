"""Things that happen later: the sleep timer and per-game settings. One loop, idle while neither is in use.

Sleep timer: the yes is given when it is set. A minute before, a card and a spoken warning; "stop", "cancel" or the
talk button calls it off. It never acts late (PC off or asleep at the time), never without a way to warn, and
"when the downloads are finished" never acts on a download list it can't read.

Game settings: FPS limit, HDR and sound output, set when the game starts and put back when it ends, but only values
nobody changed in between. The old values are on disk first, so they survive a crash.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta

from voicepilot.agent import store
from voicepilot.core import when as when_

log = logging.getLogger("voicepilot")

WARN_S = 60
LATE_S = 120        # later than this and the moment has passed
SETTLED_S = 45      # the downloads must stay finished this long
DOING = {"sleep": "go to sleep", "restart": "restart", "shutdown": "shut down"}
ASK = {"sleep": "Put the PC to sleep", "restart": "Restart the PC", "shutdown": "Shut down the PC"}
TOOL = {"sleep": "steam_suspend", "restart": "steam_restart_pc", "shutdown": "steam_shutdown_pc"}
_DOWNLOADS = re.compile(r"\b(down ?loads?|down ?loading|updates?|installs?)\b", re.I)

_lock = threading.RLock()
_started = False
_warning: dict | None = None   # {"id", "action", "act_at"}
_finished_since: float | None = None
_gone = 0                      # checks in a row in which the profile's game was not running


# ---- sleep timer

def parse(text: str, now: datetime | None = None) -> datetime | str | None:
    """A time, "downloads", or None. "at 11" is the next 11 o'clock, day or night."""
    if _DOWNLOADS.search(text or ""):
        return "downloads"
    now = now or datetime.now()
    said = (text or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?\s*(s|m|h)\w*|an? hour|half an hour", said, re.I):
        said = "in " + said  # "30 minutes"
    elif re.fullmatch(r"\d{1,2}(:\d{2})?\s*([ap]\.?m\.?)?", said, re.I):
        said = "at " + said
    due = when_.parse(said, now)
    clock = re.search(r"\bat\s+(\d{1,2})(?::\d{2})?\b(?!\s*[ap]\.?m)", said, re.I)
    if due and clock and 1 <= int(clock.group(1)) <= 12 and \
            not re.search(r"\b(morning|afternoon|evening|tonight|tomorrow|\w+day)\b", said, re.I):
        due = min((d for d in (due - timedelta(hours=12), due, due + timedelta(hours=12)) if d > now), default=due)
    return due


def said_when(request: str) -> str:
    """The part of a request that says when, "" for right now. A time the model leaves out must not mean "now"."""
    if re.search(r"\b(when|after|once|as soon as)\b", request, re.I) and _DOWNLOADS.search(request):
        return "downloads finished"
    found = parse(request)
    return request if isinstance(found, datetime) else ""


def question(action: str, when: str = "") -> str:
    what = ASK.get(action, "Do that")
    if not when:
        return f"{what} now?"
    due = parse(when)
    return f"{what} " + ("when the downloads are finished?" if due == "downloads" else
                         f"{when_.spoken(due)}?" if due else f"{when}?")


def pending() -> dict | None:
    return store.row("SELECT * FROM power_timers WHERE done IS NULL ORDER BY id DESC LIMIT 1")


def _unfinished() -> list[dict] | None:
    """Downloads not done yet; None when Steam's list can't be read."""
    from voicepilot import capabilities

    got = capabilities.call("steam_get_downloads")
    if not got.get("ok") or got.get("active") is None or not isinstance(got.get("items"), list):
        return None
    # Steam also lists updates nobody queued (queue_index -1): those would never finish
    return [i for i in got["items"] if not i.get("completed") and (i.get("active") or i.get("paused") or i.get("queue_index", -1) >= 0)]


def set_timer(action: str, when: str) -> dict:
    global _finished_since
    due = parse(when)
    if due is None:
        return {"ok": False, "error": f"I couldn't tell when {when!r} is"}
    if due == "downloads":
        left = _unfinished()
        if left is None:
            return {"ok": False, "error": "I can't read Steam's downloads right now"}
        if not left:
            return {"ok": False, "error": "nothing is downloading"}
    with _lock:
        cancel_timer()
        _finished_since = None
        store.execute("INSERT INTO power_timers (action, due, created) VALUES (?,?,?)", action,
                      None if due == "downloads" else due.timestamp(), store.now())
    return {"ok": True, "message": status()["message"] + " I'll warn you a minute before."}


def status() -> dict:
    row = pending()
    if not row:
        return {"ok": True, "timer": None, "message": "No sleep timer is set."}
    at = when_.spoken(datetime.fromtimestamp(row["due"])) if row["due"] else "when the downloads are finished"
    return {"ok": True, "timer": {"action": row["action"], "when": at}, "message": f"The PC will {DOING[row['action']]} {at}."}


def cancel_timer(why: str = "cancelled") -> bool:
    """Call off the timer, also in its last minute."""
    global _warning
    with _lock:
        had = pending() is not None
        store.execute("UPDATE power_timers SET done=?, note=? WHERE done IS NULL", store.now(), why)
        warned, _warning = _warning, None
    if warned:
        _card(None)
    return had


def warning() -> bool:
    return _warning is not None


def _card(text: str | None) -> None:
    try:
        from voicepilot import notes
        from voicepilot.hud import client

        if text is None:
            client.hide_note()
            notes._shown["id"] = None
        else:
            client.show_note("Sleep timer", text)
            notes._shown["id"] = 0
    except Exception:  # noqa: BLE001
        log.exception("sleep timer card failed")


def _tell(text: str) -> bool:
    """Card and voice. False when neither is on: then nobody would know."""
    from voicepilot.core import events
    from voicepilot.hud import client
    from voicepilot.voice import tts

    seen, heard = client._hud.enabled(), tts.enabled()
    if seen:
        _card(text)
    if heard:
        threading.Thread(target=tts.speak, args=(text,), daemon=True).start()
    try:
        events.emit("info", text)
    except Exception:  # noqa: BLE001
        pass
    return seen or heard


def _act(action: str) -> dict:
    from voicepilot import capabilities

    return capabilities.call(TOOL[action])


def _timer_tick(now: float) -> None:
    global _warning, _finished_since
    with _lock:
        row = pending()
        if row is None:
            return
        if _warning:
            if now - _warning["act_at"] > LATE_S:
                cancel_timer("missed")
            elif now >= _warning["act_at"]:
                # done before it acts: a restart must not find it again
                cancel_timer("ran")
                log.info("sleep timer: %s", row["action"])
                out = _act(row["action"])
                if not out.get("ok"):
                    _tell(f"The PC couldn't {DOING[row['action']]}: {out.get('reason') or out.get('error') or 'Steam refused'}.")
            return
        if row["due"]:
            if now > row["due"] + LATE_S:
                log.info("sleep timer missed, dropped")
                cancel_timer("missed")
                return
            if now < row["due"] - WARN_S:
                return
        else:
            booted = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
            if row["created"] < booted:
                cancel_timer("missed")
                return
            if _unfinished() != []:  # still loading, or not readable
                _finished_since = None
                return
            _finished_since = _finished_since or now
            if now - _finished_since < SETTLED_S:
                return
        text = f"The PC will {DOING[row['action']]} in one minute. Say stop or press the talk button to cancel."
        if not _tell(text):
            log.warning("sleep timer dropped: neither the card nor the voice is on")
            cancel_timer("no way to warn")
            return
        _warning = {"id": row["id"], "action": row["action"], "act_at": now + WARN_S}


# ---- settings per game

def profiles() -> list[dict]:
    return [{"game": r["game"], "appid": r["appid"], **store.loads(r["settings"], {})}
            for r in store.rows("SELECT * FROM game_profiles ORDER BY game")]


def set_profile(appid: str, game: str, settings: dict) -> dict:
    old = store.row("SELECT settings FROM game_profiles WHERE appid=?", appid)
    merged = {**(store.loads(old["settings"], {}) if old else {}), **settings}
    store.execute("INSERT OR REPLACE INTO game_profiles (appid, game, settings, updated) VALUES (?,?,?,?)", appid, game,
                  store.dumps(merged), store.now())
    return merged


def delete_profile(appid: str) -> bool:
    had = store.row("SELECT appid FROM game_profiles WHERE appid=?", appid) is not None
    store.execute("DELETE FROM game_profiles WHERE appid=?", appid)
    return had


def _now(key: str):
    """The current value of one setting, None when it can't be read."""
    from voicepilot import capabilities
    from voicepilot.agent import undo

    if key == "output":
        sink = undo._sink(capabilities.call("audio_get_devices"))
        return sink.get("description") or sink.get("name")
    value = undo._screen().get(key)
    return bool(value) if key == "hdr" and value is not None else value


def _set(key: str, value) -> bool:
    from voicepilot import capabilities

    if key == "output":
        out = capabilities.call("audio_switch_output", device=value)
    else:
        out = capabilities.CAPS["display_set"].run(hdr=bool(value)) if key == "hdr" else \
            capabilities.CAPS["display_tune"].run(setting=key, value=str(value))
    if not out.get("ok"):
        log.info("game profile: %s=%s not set: %s", key, value, out.get("reason") or out.get("error"))
    return bool(out.get("ok"))


def _apply(appid: str, settings: dict) -> None:
    old = {k: _now(k) for k in settings}
    old = {k: v for k, v in old.items() if v is not None}  # what can't be read can't be put back, so it is left alone
    store.execute("INSERT OR REPLACE INTO profile_active (id, appid, old, applied) VALUES (1,?,?,?)", appid,
                  store.dumps(old), store.dumps({k: settings[k] for k in old}))
    applied = {k: _now(k) for k in old if _set(k, settings[k])}
    store.execute("UPDATE profile_active SET applied=? WHERE id=1", store.dumps(applied))


def _restore(active: dict) -> None:
    old, applied = store.loads(active["old"], {}), store.loads(active["applied"], {})
    for key, value in applied.items():
        if key in old and old[key] != value and _now(key) == value:  # changed since: the user's choice stays
            _set(key, old[key])
    store.execute("DELETE FROM profile_active")


def _profile_tick() -> None:
    global _gone
    known = {p["appid"]: p for p in profiles()}
    active = store.row("SELECT * FROM profile_active WHERE id=1")
    if not known and not active:
        return
    from voicepilot.skills import games

    running = [str(g["appid"]) for g in games.running()]
    if active:
        _gone = 0 if active["appid"] in running else _gone + 1
        if _gone < 2:  # a launcher that hands over to the game looks closed for a moment
            return
        _gone = 0
        _restore(active)
    appid = next((a for a in running if a in known), None)
    if appid:
        _apply(appid, {k: v for k, v in known[appid].items() if k not in ("game", "appid")})


# ---- loop

def tick(now: float | None = None) -> None:
    _timer_tick(time.time() if now is None else now)


def _loop() -> None:
    beat = 0
    while True:
        for job, every in ((tick, 1 if _warning else 5), (_profile_tick, 5)):
            if beat % every == 0:
                try:
                    job()
                except Exception:  # noqa: BLE001 - the loop must keep running
                    log.exception("watchers: %s", job.__name__)
        beat += 1
        time.sleep(1)


def start() -> None:
    global _started
    with _lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, daemon=True, name="watchers").start()
