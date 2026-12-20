"""Voice Pilot service: push-to-talk -> speech to text -> intent -> action, plus a local JSON API."""

import json
import logging
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from voicepilot.router import actions
from voicepilot.voice import audio, sounds, stt, tts
from voicepilot.core import config, debug, events, llm
from voicepilot.skills import games, messengers, watch
from voicepilot.control import session
from voicepilot.voice.barge import BargeIn
from voicepilot.voice.ptt import Listener
from voicepilot.control.uinput import devices
from voicepilot.voice.wake import WakeWord, strip_wake

log = logging.getLogger("voicepilot")
_MAX_BODY = 64 * 1024


class Pilot:
    def __init__(self):
        self.capture = audio.Capture(self._captured)
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._via_wake = False
        self._explain = False
        self._idle_stop = threading.Event()
        self.listener = Listener(self.on_press, lambda: None)  # a press is the whole trigger
        self.wake = WakeWord(self.on_wake)
        self.barge = BargeIn(self.on_barge, model_provider=lambda: self.wake.model)
        threading.Thread(target=self._idle_unload, name="idle-unload", daemon=True).start()

    def enabled(self) -> bool:
        return bool(config.load().get("enabled", True))

    @property
    def busy(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def apply_config(self) -> None:
        cfg = config.load()
        if not cfg.get("enabled", True):
            self.shutdown_agent()
            return
        self.cancel.clear()
        devices.start()
        self.wake.set_enabled(bool(cfg["wake_word"]))
        events.set_state("idle")

    def shutdown_agent(self) -> None:
        """Stop listening and drop every model so Game Mode gets the RAM and VRAM back."""
        self.cancel.set()
        tts.stop()
        messengers.clear()
        if self.capture.active:
            self.capture.stop("stopped")
        self.barge.stop()
        self.wake.set_enabled(False)
        devices.close()
        llm.unload_all()
        events.set_state("off")
        events.emit("info", "Rory is off. Models and the microphone are released.")

    def _idle_unload(self) -> None:
        while not self._idle_stop.wait(20):
            if self.busy or self.capture.active:
                continue
            llm.unload_all()

    # ---- triggers --------------------------------------------------------
    def on_press(self) -> None:
        """One press: start listening. Again while listening: stop listening. While working: cancel."""
        with self._lock:
            if not self.enabled():
                events.emit("info", "Rory is off.")
                return
            if self.capture.active:
                self.capture.stop("stopped")
                return
            if self.busy:
                self.cancel.set()
                tts.stop()
                messengers.clear()
                events.emit("info", "Stopping…")
                return
            self._listen(via_wake=False)

    def on_wake(self) -> None:
        with self._lock:
            if not self.enabled() or self.capture.active or self.busy:
                return
            self._listen(via_wake=True)

    def on_barge(self) -> None:
        """Enough / Stop it: cancel work and speech. Do not treat it as a new command."""
        self.cancel.set()
        tts.stop()
        llm.unload_all()
        events.emit("info", "Stopped.")

    def _listen(self, via_wake: bool, hold: bool = False) -> None:
        self._via_wake = via_wake
        self.wake.pause(True)
        try:
            # After the wake word, keep the last second so "hey rory open X" in one breath works.
            self.capture.start(prebuffer_s=1.0 if via_wake else 0.0, hold=hold)
        except OSError:
            self.wake.pause(False)
            events.emit("error", "Could not open the microphone.")
            return
        sounds.play("start")
        events.set_state("listening")
        events.emit("listening", "Listening…")

    def _captured(self, wav: str | None, reason: str) -> None:
        sounds.play("stop")
        if wav is None:
            self._explain = False
            self.wake.pause(False)
            events.set_state("idle")
            events.emit("info", "Didn't hear anything." if reason == "nothing" else "Listening stopped.")
            return
        self._next_trace = debug.new_trace("wake" if self._via_wake else "button")
        self._next_trace["end"] = reason
        if not self._start(lambda: self._from_audio(wav)):
            self._explain = False
            self.wake.pause(False)
            events.set_state("idle")

    # ---- work ----------------------------------------------------------
    def _start(self, job) -> bool:
        if self.busy:
            return False
        self.cancel.clear()
        self.worker = threading.Thread(target=self._run, args=(job,), name="job", daemon=True)
        self.worker.start()
        return True

    def _run(self, job) -> None:
        events.set_state("working")
        self.trace = trace = getattr(self, "_next_trace", None) or debug.new_trace("api")
        self._next_trace = None
        self.barge.start()
        try:
            ok, message = job()
            if self.cancel.is_set():
                ok, message = False, "Stopped."
            trace.update(ok=ok, result=message)
            if not self.cancel.is_set():
                events.emit("done" if ok else "error", message)
            if ok and not self.cancel.is_set() and trace.get("speak") and message and tts.enabled():
                events.emit("working", "Speaking…")
                tts.speak(message, cancel=self.cancel)
        except Exception as exc:
            log.exception("job failed")
            trace.update(ok=False, result=f"Failed: {exc}")
            events.emit("error", f"Failed: {exc}")
        finally:
            self.barge.stop()
            llm.unload_all()
            try:
                debug.record(trace)
            except OSError:
                log.exception("debug log failed")
            events.set_state("idle")
            self.wake.pause(False)

    def _from_audio(self, wav: str) -> tuple[bool, str]:
        trace = self.trace
        events.emit("working", "Transcribing…")
        debug.keep_audio(trace, wav)
        started = time.monotonic()
        raw = stt.transcribe(wav, actions.use_gpu())
        trace.update(stt_raw=raw, stt_s=round(time.monotonic() - started, 2),
                     stt_model=os.path.basename(stt.model_path(config.load())))
        try:
            os.remove(wav)
        except OSError:
            pass
        text = strip_wake(raw) if self._via_wake else raw
        trace["text"] = text
        if not text:
            return False, "Heard nothing after the wake word." if self._via_wake else "Heard nothing."
        events.emit("heard", text)
        if self._explain:
            self._explain = False
            saved = watch.save_command(text)
            return True, f'Saved "{saved["command"]}". Next time I hear something similar I will follow how you did it.'
        return actions.handle(text, self.cancel, trace)

    def say(self, text: str) -> bool:
        """Run a typed command as if it had been spoken (for testing and the panel)."""
        if not self.enabled():
            raise ValueError("Rory is off.")
        def job():
            self.trace["text"] = text
            events.emit("heard", text)
            return actions.handle(text, self.cancel, self.trace)
        return self._start(job)


pilot: Pilot | None = None
_TOKEN = secrets.token_urlsafe(24)


def _api(method: str, params: dict) -> dict:
    assert pilot is not None
    if method == "status":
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
            "debug": cfg["debug"],
            "stt_quality": cfg["stt_quality"],
            "listening": pilot.capture.active,
            "explaining": bool(pilot._explain and pilot.capture.active),
            "running": games.running(),
            "gpu_now": actions.use_gpu(),
            "watch": watch.status(),
        }
    if method == "events":
        events.mark_reader()
        return {"events": events.since(int(params.get("since") or 0), float(params.get("timeout") or 20))}
    if method == "config_get":
        return config.load()
    if method == "config_set":
        allowed = {"inference", "vision_gpu_in_game", "mic", "llm_model", "vision_model",
                   "cpu_threads_in_game", "whisper_threads", "max_record_s", "vision_max_steps", "ptt",
                   "wake_word", "sound_cues", "voiceover", "end_silence_s", "debug", "whisper_model", "stt_quality",
                   "llm_fallback_model", "enabled"}
        changes = {k: v for k, v in (params or {}).items() if k in allowed}
        if "stt_quality" in changes and changes["stt_quality"] not in ("accurate", "fast"):
            raise ValueError("stt_quality must be accurate or fast")
        if "inference" in changes and changes["inference"] not in ("auto", "gpu", "cpu"):
            raise ValueError("inference must be auto, gpu or cpu")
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
    if method == "say":
        text = str(params.get("text") or "").strip()
        if not text:
            raise ValueError("text is empty")
        return {"started": pilot.say(text)}
    if method == "listen":  # same as one button press (panel button)
        if not pilot.enabled():
            raise ValueError("Rory is off.")
        pilot.on_press()
        return {"listening": pilot.capture.active}
    if method == "cancel":
        pilot.cancel.set()
        tts.stop()
        messengers.clear()
        return {"cancelled": pilot.busy}
    if method == "watch_start":
        if not pilot.enabled():
            raise ValueError("Rory is off.")
        if watch.status()["state"] == "recording":
            raise ValueError("Already recording.")
        return watch.start()
    if method == "watch_end":
        return watch.stop()
    if method == "watch_explain":
        text = str(params.get("text") or "").strip()
        if text:
            if not watch.pending():
                raise ValueError("Record a demonstration first with Start command and End command.")
            return watch.save_command(text)
        with pilot._lock:
            if pilot._explain and pilot.capture.active:
                pilot.capture.stop("stopped")
                return {"listening": False, "stopped": True}
            if not watch.pending():
                raise ValueError("Record a demonstration first with Start command and End command.")
            if pilot.capture.active or pilot.busy:
                raise ValueError("Rory is busy.")
            pilot._explain = True
            pilot._listen(via_wake=False, hold=True)
        return {"listening": True}
    if method == "watch_status":
        return watch.status()
    if method == "watch_clear":
        return watch.clear()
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


def main() -> None:
    global pilot
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    session.apply()
    from voicepilot.voice.mic import mic
    mic.wait_for_pipewire()
    pilot = Pilot()
    pilot.listener.start()
    if config.load().get("enabled", True):
        devices.start()
    pilot.apply_config()
    server = ThreadingHTTPServer((config.HOST, config.PORT), _Handler)
    server.daemon_threads = True
    _write_state()
    ptt = config.load()["ptt"]
    log.info("voice pilot ready on %s:%s; push-to-talk %s", config.HOST, config.PORT,
             ptt["codes"] or "not set (learn it in the Decky panel)")
    try:
        server.serve_forever()
    finally:
        try:
            os.remove(config.STATE_FILE)
        except OSError:
            pass


if __name__ == "__main__":
    main()
