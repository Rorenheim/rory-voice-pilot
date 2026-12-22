"""Local JSON API on 127.0.0.1 with a per-start token (written to the runtime state file)."""

import json
import logging
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from voicepilot.hud import client as hud_client
from voicepilot.core import health, llm, config, events
from voicepilot.core import requests as request_log
from voicepilot.skills import games, messengers, watch
from voicepilot.skills.common import use_gpu
from voicepilot.voice import tts

log = logging.getLogger("voicepilot")
_MAX_BODY = 64 * 1024
_TOKEN = secrets.token_urlsafe(24)
_CONFIG_KEYS = {
    "inference", "vision_gpu_in_game", "mic", "llm_model", "vision_model", "agent_model", "cpu_threads_in_game",
    "whisper_threads", "max_record_s", "vision_max_steps", "ptt", "wake_word", "sound_cues", "voiceover", "voice",
    "end_silence_s", "start_silence_s", "debug", "whisper_model", "stt_quality", "enabled", "llm_keep_alive", "hud",
    "hud_scale", "agent_model_desktop", "bigger_model", "steam_panel", "thread_idle_s", "chat_s",
}
_VOICE_SAMPLE = "Hi, I'm Rory. I turned on HDR and set the volume to 30 percent. What would you like to play?"
pilot = None


def _status() -> dict:
    cfg = config.load()
    return {
        **events.status(),
        "busy": pilot.busy,
        "ptt": cfg["ptt"],
        "inference": cfg["inference"],
        "vision_gpu_in_game": cfg["vision_gpu_in_game"],
        "enabled": bool(cfg.get("enabled", True)),
        "wake_word": pilot.wake.enabled,
        "wake_error": pilot.wake.error,
        "sound_cues": cfg["sound_cues"],
        "voiceover": cfg["voiceover"],
        "voice": tts.current(),
        "voices": tts.voices(),
        "debug": cfg["debug"],
        "stt_quality": cfg["stt_quality"],
        "hud_scale": float(cfg.get("hud_scale") or 1.0),
        "thread_idle_s": int(cfg.get("thread_idle_s") or 90),
        "chat_s": int(cfg.get("chat_s") or 0),
        "listening": pilot.capture.active,
        "explaining": bool(pilot._explain and pilot.capture.active),
        "running": games.running(),
        "gpu_now": use_gpu(),
        "watch": watch.status(),
        "hud": bool(cfg.get("hud", True)),
        "hud_visible": hud_client.visible(),
        "llm_keep_alive": cfg.get("llm_keep_alive", "3m"),
        "steam_panel": cfg["steam_panel"],
        "llm_model": cfg["llm_model"],
        "services_down": health.report(),
        "agent_model": cfg["agent_model"],
        "agent_model_desktop": cfg["agent_model_desktop"],
        "bigger_model": bool(cfg.get("bigger_model")),
    }


def _steps(command: dict) -> list[str]:
    from voicepilot.skills import macros

    try:
        return macros.describe(command.get("macro") or {})
    except Exception:  # noqa: BLE001 - an old or damaged recording still shows up, without its steps
        return []


def _learned() -> list[dict]:
    return [{"id": c.get("id"), "command": c.get("command", ""), "time": c.get("time"),
             "screens": len(c.get("screens") or []), "steps": _steps(c)} for c in watch.load_commands()]


def _learned_delete(command_id: str) -> dict:
    commands = watch.load_commands()
    kept = [c for c in commands if str(c.get("id")) != command_id]
    if len(kept) == len(commands):
        raise ValueError("No learned command with that id.")
    watch._save_commands(kept)
    return {"learned": _learned()}


def _watch_explain(params: dict) -> dict:
    text = str(params.get("text") or "").strip()
    if text:
        if not watch.pending():
            raise ValueError("Record a demonstration first with Start command and End command.")
        return watch.save_command(text)
    if pilot._explain and pilot.capture.active:
        pilot.capture.stop("stopped")
        return {"listening": False, "stopped": True}
    if not watch.pending():
        raise ValueError("Record a demonstration first with Start command and End command.")
    if pilot.capture.active:
        raise ValueError("Rory is listening already.")
    pilot._explain = True
    pilot._listen(via_wake=False, hold=True)
    return {"listening": True}


def _cloud_api(method: str, params: dict) -> dict:
    from voicepilot import cloud
    from voicepilot.cloud import codex, keys

    try:
        if method == "cloud_status":
            return cloud.status()
        if method == "cloud_set":
            if params.get("key"):
                keys.set(str(params.get("key_for") or params.get("provider") or ""), str(params["key"]))
            options = {k: params[k] for k in cloud.OPTIONS if k in params}
            if options:
                cloud.configure(**options)
            if "provider" in params:
                model = params.get("model")
                effort = params.get("effort")
                return cloud.use(str(params.get("provider") or ""), None if model is None else str(model),
                                 None if effort is None else str(effort))
            return cloud.status()
        if method == "cloud_login":
            return codex.login()
        if method == "cloud_logout":
            name = str(params.get("provider") or "")
            if name == "codex":
                codex.logout()
            elif name in keys.ENV:
                keys.clear(name)
            else:
                raise ValueError("provider must be anthropic, openai, compatible or codex")
            return cloud.status()
    except cloud.CloudError as error:
        raise ValueError(str(error)) from error
    raise KeyError(method)


def _api(method: str, params: dict) -> dict:
    if method == "status":
        return _status()
    if method == "events":
        events.mark_reader()
        return {"events": events.since(int(params.get("since") or 0), float(params.get("timeout") or 20))}
    if method == "requests":
        return request_log.recent(int(params.get("limit") or 50), int(params.get("offset") or 0))
    if method == "request":
        found = request_log.get(str(params.get("id") or ""))
        if found is None:
            raise ValueError("No request with that id.")
        return found
    if method == "tasks":
        from voicepilot.agent import engine

        return {"tasks": engine.recent(int(params.get("limit") or 30)), "waiting": engine.pending_approval()}
    if method == "task":
        from voicepilot.agent import engine

        found = engine.get(int(params.get("id") or 0))
        if found is None:
            raise ValueError("No task with that id.")
        return found
    if method == "initialize":
        from voicepilot.discovery import scan

        return scan.initialize()
    if method == "discovery":
        from voicepilot.discovery import scan

        return scan.status()
    if method == "memory":
        from voicepilot import memory

        return memory.listing()
    if method in ("setup_questions", "setup_answer", "knows"):
        from voicepilot.discovery import onboarding

        if method == "setup_questions":
            return {"questions": onboarding.questions(), "answers": onboarding.answers()}
        if method == "setup_answer":
            onboarding.save(str(params.get("key") or ""), str(params.get("value") or ""))
            return {"answers": onboarding.answers()}
        return onboarding.knows()
    if method == "gaps":
        from voicepilot.agent import unknown

        return {"gaps": unknown.gaps(int(params.get("limit") or 50))}
    if method in ("saved", "saved_delete"):  # what runs later or by name: sleep timer, settings per game, scenes
        from voicepilot.agent import scenes
        from voicepilot.core import watchers

        if method == "saved_delete":
            kind, name = str(params.get("kind") or ""), str(params.get("name") or "")
            done = {"timer": lambda: watchers.cancel_timer(), "profile": lambda: watchers.delete_profile(name),
                    "scene": lambda: scenes.delete(name)["ok"]}.get(kind, lambda: False)()
            return {"deleted": bool(done)}
        timer = watchers.status()
        return {"timer": timer["message"] if timer["timer"] else "",
                "profiles": [{"appid": p["appid"], "game": p["game"], "text": ", ".join(
                    f"{ {'fps_limit': 'FPS limit', 'hdr': 'HDR', 'output': 'sound'}[k]} {'on' if v is True else 'off' if v is False else v}"
                    for k, v in p.items() if k not in ("appid", "game"))} for p in watchers.profiles()],
                "scenes": [{"name": s["name"], "text": ", ".join(scenes.describe(*x) for x in s["steps"])} for s in scenes.every()]}
    if method in ("reminders", "reminder_cancel"):
        from datetime import datetime

        from voicepilot import reminders
        from voicepilot.core import when

        if method == "reminder_cancel":
            return {"cancelled": [r["text"] for r in reminders.cancel(str(params.get("words") or ""))]}
        return {"reminders": [{"id": r["id"], "text": r["text"],
                               "when": when.spoken(datetime.fromtimestamp(r["due"]))} for r in reminders.upcoming()]}
    if method == "help":
        from voicepilot.agent import help as assistant_help

        return assistant_help.summary(str(params.get("topic") or ""))
    if method in ("notes", "note_save", "note_delete", "note_show", "note_hide"):
        from voicepilot import notes

        note_id = int(params.get("id") or 0)
        if method == "notes":
            return {"notes": notes.all_notes(str(params.get("query") or "")), "shown": notes.shown()}
        if method == "note_save":
            if note_id:
                saved = notes.update(note_id, params.get("title"), params.get("body"), params.get("scope"))
                if saved is None:
                    raise ValueError("no such note")
                return saved
            return notes.create(str(params.get("title") or ""), str(params.get("body") or ""),
                                str(params.get("scope") or "global"))
        if method == "note_delete":
            return {"deleted": notes.delete(note_id)}
        if method == "note_show":
            if notes.show(note_id) is None:
                raise ValueError("no such note")
            return {"shown": note_id}
        return {"hidden": notes.hide()}
    if method == "memory_change":
        from voicepilot import memory

        kind, row_id = str(params.get("kind") or ""), int(params.get("id") or 0)
        if kind not in ("preference", "procedure", "episode"):
            raise ValueError("kind must be preference, procedure or episode")
        action = params.get("action")
        if action == "delete":
            memory.delete(kind, row_id)
        elif action == "enable":
            memory.set_enabled(kind, row_id, bool(params.get("enabled")))
        elif action == "edit":
            memory.edit(kind, row_id, dict(params.get("changes") or {}))
        else:
            raise ValueError("action must be delete, enable or edit")
        return {"changed": row_id}
    if method == "approve":
        from voicepilot.agent import entry

        task_id, yes = int(params.get("id") or 0), bool(params.get("yes"))
        task = pilot.submit(lambda task, trace, progress: entry.resume(task_id, yes, "", task, progress, trace),
                            "panel", title="yes" if yes else "no")
        return {"task": task.id if task else None}
    if method == "learned":
        return {"learned": _learned()}
    if method == "learned_delete":
        return _learned_delete(str(params.get("id") or ""))
    if method == "learned_run":
        found = next((c for c in watch.load_commands() if str(c.get("id")) == str(params.get("id"))), None)
        if found is None:
            raise ValueError("No learned command with that id.")
        task = pilot.say(found["command"])
        return {"task": task.id if task else None}
    if method == "config_get":
        return config.load()
    if method == "config_set":
        changes = {k: v for k, v in (params or {}).items() if k in _CONFIG_KEYS}
        if "stt_quality" in changes and changes["stt_quality"] not in ("accurate", "fast"):
            raise ValueError("stt_quality must be accurate or fast")
        if "voice" in changes and changes["voice"] not in [v["id"] for v in tts.voices()]:
            raise ValueError("that voice is not installed")
        if "inference" in changes and changes["inference"] not in ("auto", "gpu", "cpu"):
            raise ValueError("inference must be auto, gpu or cpu")
        if "steam_panel" in changes and changes["steam_panel"] not in ("auto", "on", "off"):
            raise ValueError("steam_panel must be auto, on or off")
        result = config.update(changes)
        pilot.apply_config()
        return result
    if method == "learn_ptt":
        result = pilot.listener.learn(float(params.get("timeout") or 10))
        if result is None:
            return {"learned": None}
        config.update({"ptt": {"device": result["device"], "codes": result["codes"]}})
        events.emit("info", f"Push-to-talk set to {' + '.join(result['names'])} on {result['device']}.")
        return {"learned": result}
    if method == "models":
        cfg = config.load()
        return {"installed": llm.installed_models(), "llm_model": cfg["llm_model"], "agent_model": cfg["agent_model"]}
    if method.startswith("cloud_"):
        return _cloud_api(method, params)
    if method == "say":
        text = str(params.get("text") or "").strip()
        if not text:
            raise ValueError("text is empty")
        task = pilot.say(text)
        return {"started": True, "task": task.id}
    if method == "listen":  # same as one button press (panel button)
        if not pilot.enabled():
            raise ValueError("Rory is off.")
        pilot.on_press()
        return {"listening": pilot.capture.active}
    if method == "cancel":
        cancelled = pilot.tasks.cancel("stopped")
        tts.stop()
        messengers.clear()
        return {"cancelled": cancelled}
    if method == "watch_start":
        if not pilot.enabled():
            raise ValueError("Rory is off.")
        if watch.status()["state"] == "recording":
            raise ValueError("Already recording.")
        return watch.start()
    if method == "watch_end":
        return watch.stop()
    if method == "watch_explain":
        return _watch_explain(params)
    if method == "watch_status":
        return watch.status()
    if method == "watch_clear":
        return watch.clear()
    if method == "voice_try":
        voice = str(params.get("voice") or tts.current())
        if voice not in [v["id"] for v in tts.voices()]:
            raise ValueError("that voice is not installed")
        tts.stop()
        threading.Thread(target=tts.speak, args=(_VOICE_SAMPLE,), kwargs={"voice": voice}, daemon=True).start()
        return {"voice": voice}
    if method == "devices":
        return {"devices": pilot.listener.device_names()}
    if method == "games":
        return {"installed": games.installed(), "running": games.running()}
    raise KeyError(method)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        log.debug(fmt, *args)

    def do_POST(self) -> None:
        if not self.path.startswith("/api/"):
            return self._send(404, {"ok": False, "error": "Not found."})
        if not secrets.compare_digest(self.headers.get("X-VP-Token", ""), _TOKEN):
            return self._send(403, {"ok": False, "error": "Bad token."})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > _MAX_BODY:
                return self._send(413, {"ok": False, "error": "Too large."})
            params = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(params, dict):
                params = {}
        except (ValueError, json.JSONDecodeError):
            return self._send(400, {"ok": False, "error": "Bad JSON."})
        method = self.path[len("/api/"):].split("?", 1)[0]
        try:
            self._send(200, {"ok": True, "error": None, "data": _api(method, params)})
        except KeyError:
            self._send(404, {"ok": False, "error": "Unknown request."})
        except ValueError as exc:
            self._send(400, {"ok": False, "error": str(exc)})
        except Exception:
            log.exception("api %s failed", method)
            self._send(500, {"ok": False, "error": "That request failed. Rory is still running."})

    def _send(self, code: int, body: dict) -> None:
        payload = json.dumps(body).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the panel gave up on a long-poll (e.g. Decky reloaded); nothing to do


def _write_state() -> None:
    tmp = config.STATE_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump({"port": config.PORT, "token": _TOKEN, "pid": os.getpid()}, handle)
    os.replace(tmp, config.STATE_FILE)


def remove_state() -> None:
    try:
        os.remove(config.STATE_FILE)
    except OSError:
        pass


def serve(the_pilot) -> ThreadingHTTPServer:
    global pilot
    pilot = the_pilot
    server = ThreadingHTTPServer((config.HOST, config.PORT), _Handler)
    server.daemon_threads = True
    _write_state()
    return server
