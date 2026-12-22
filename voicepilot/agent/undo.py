"""Undo: before a change, note the value it is about to replace; "undo that" puts the last request's values back.

Only settings whose old value can really be read are covered: volume, mute, sound output, display and text. Every
other change is remembered without a way back, so "undo" says so instead of quietly undoing something older.
"""

from __future__ import annotations

import logging

from voicepilot.agent import store
from voicepilot.core import outcome

log = logging.getLogger("voicepilot")

FRESH_S = 2 * 3600  # "undo that" is about something recent
TEXT_TOOLS = {"type_text", "ui_type", "web_type"}
looking = False  # reading an old value right now: not a step anybody planned
_texts: dict[tuple, str] = {}  # undo id -> the text before; what people type is not written to disk


def _call(name: str, **args) -> dict:
    from voicepilot import capabilities

    return capabilities.call(name, **args)


def _sink(devices: dict) -> dict:
    return next((s for s in devices.get("sinks") or [] if s.get("default")), {})


def _stream(app: str) -> dict:
    return next(iter(_call("audio_get_app_streams", app=app).get("streams") or []), {})


def _volume(a: dict):
    now = _stream(a["app"]).get("volume") if a.get("app") else _sink(_call("audio_get_devices")).get("volume")
    return {"percent": now, **({"app": a["app"]} if a.get("app") else {})} if isinstance(now, int) and now >= 0 else None


def _mute(a: dict):
    now = _stream(a["app"]).get("muted") if a.get("app") else _sink(_call("audio_get_devices")).get("muted")
    return {"mute": now, **({"app": a["app"]} if a.get("app") else {})} if isinstance(now, bool) else None


def _output(a: dict):
    if a.get("app"):
        now = _stream(a["app"]).get("sink_description") or _stream(a["app"]).get("sink")
        return {"device": now, "app": a["app"]} if now else None
    now = _sink(_call("audio_get_devices"))
    return {"device": now.get("description") or now["name"]} if now else None


def _screen() -> dict:
    """The current values under the names display_set and display_tune use; only those that can be read."""
    from voicepilot import capabilities

    if capabilities._session() != "gamescope":
        got = _call("display_get")
        one = next(iter(got.get("outputs") or []), got)
        size = str(one.get("mode") or one.get("resolution") or "").split("@")[0]
        return {"resolution": size or None, "refresh": one.get("refresh"), "hdr": one.get("hdr"), "scale": one.get("scale")}
    got = _call("gamescope_get_display_state")
    limit = got.get("fps_limit")
    return {"refresh": got.get("refresh_hz"), "hdr": got.get("hdr_enabled"), "fps_limit": 0 if limit == "off" else limit,
            "vrr": got.get("vrr_enabled"), "tearing": got.get("tearing_allowed"), "scaling": got.get("scaling_filter"),
            "sharpness": got.get("fsr_sharpness")}


def _display_set(a: dict):
    now = _screen()
    back = {k: now.get(k) for k, v in a.items() if v not in (None, "")}
    if "resolution" in back and now.get("refresh"):
        back["refresh"] = now["refresh"]  # a new resolution picks its own refresh rate
    if "hdr" in back and back["hdr"] is not None:
        back["hdr"] = bool(back["hdr"])
    return back if back and None not in back.values() else None


def _display_tune(a: dict):
    if a.get("setting") == "overlay":
        now = _call("steam_get_performance_overlay").get("level")
    else:
        now = _screen().get(str(a.get("setting")))
    if now is None:
        return None
    if a.get("setting") in ("hdr", "vrr", "tearing"):
        now = "on" if now else "off"
    return {"setting": a["setting"], "value": str(now)}


_BACK = {"audio_volume": _volume, "audio_mute": _mute, "audio_output": _output, "display_set": _display_set,
         "display_tune": _display_tune}


def before(t, args: dict) -> dict | None:
    """The arguments that would put things back, read before the change. Never breaks the change itself."""
    look = _BACK.get(t.name)
    if look is None:
        return None
    global looking
    looking = True
    try:
        return look(args)
    except Exception:  # noqa: BLE001
        log.exception("undo: reading the old value for %s failed", t.name)
        return None
    finally:
        looking = False


def keep(task_id: int, t, args: dict, back: dict | None, result: dict) -> None:
    """After a change that worked."""
    if t.name == "undo" or (t.only_reads(args) and t.name not in TEXT_TOOLS) or result.get("repeat"):
        return
    text = None
    if t.name in TEXT_TOOLS:
        from voicepilot.integrations import text_focus

        text = text_focus.take_before()
    rid = store.execute("INSERT INTO undo_log (task_id, tool, args, back, t) VALUES (?,?,?,?,?)", task_id, t.name,
                        store.dumps({k: v for k, v in args.items() if k in ("app", "setting", "action")}),
                        store.dumps(back) if back else None, store.now())
    if text is not None:
        _texts.clear()  # one step back is enough, and nothing typed is kept for long
        _texts[(store.DB_PATH, rid)] = text


def last(now: float | None = None) -> list[dict]:
    """The changes of the most recent request that changed something, newest first."""
    rows = store.rows("SELECT * FROM undo_log WHERE undone IS NULL AND t > ? AND task_id = (SELECT task_id FROM undo_log "
                      "WHERE undone IS NULL ORDER BY id DESC LIMIT 1) ORDER BY id DESC", (now or store.now()) - FRESH_S)
    return [dict(r, args=store.loads(r["args"], {}), back=store.loads(r["back"])) for r in rows]


def undo() -> dict:
    from voicepilot import capabilities
    from voicepilot.agent import say

    rows = last()
    if not rows:
        return {"ok": False, "outcome": "declined", "reason": "there is nothing recent to undo"}
    done, cannot, failed = [], [], []
    for row in rows:
        label = row["tool"].replace("_", " ")
        if (store.DB_PATH, row["id"]) in _texts:
            old = _texts.pop((store.DB_PATH, row["id"]))
            result = capabilities.call("text_edit", text=old, mode="replace" if old.strip() else "clear")
            said = "The text is back as it was."
        elif row["back"]:
            result = capabilities.CAPS[row["tool"]].call(row["back"])
            said = say.done(row["tool"], row["back"], result)
        else:
            cannot.append(label)
            store.execute("UPDATE undo_log SET undone=? WHERE id=?", store.now(), row["id"])
            continue
        if result["ok"]:
            done.append(said)
            store.execute("UPDATE undo_log SET undone=? WHERE id=?", store.now(), row["id"])
        else:
            failed.append(f"{label} ({outcome.reason(result) or 'it did not change back'})")
    if not done:
        what = ", ".join(cannot + failed)
        return {"ok": False, "outcome": "failed" if failed else "declined", "reason": f"I can't undo that: {what}"}
    message = "Undone. " + " ".join(done)
    if cannot:
        message += f" I can't undo: {', '.join(cannot)}."
    if failed:
        message += f" This didn't work: {', '.join(failed)}."
    return {"ok": not failed, "message": message, "undone": len(done), "cannot": cannot,
            **({"reason": message} if failed else {})}
