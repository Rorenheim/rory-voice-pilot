"""Rory service wiring: triggers -> capture -> task (speech to text -> router -> skill).

One task at a time, and a new command replaces the running one:
  - button press or "Hey Rory" while a task runs: cancel it and listen for the new command
  - "Stop" / "Enough" while a task runs: cancel it, start nothing
  - text from the panel or the API: cancel the running task and run the text
"""

import logging
import os
import threading
import time

from voicepilot import api
from voicepilot.control import session
from voicepilot.control.uinput import devices
from voicepilot.core import config, events, llm
from voicepilot.core import requests as request_log
from voicepilot.core.progress import Progress, bind
from voicepilot.core.tasks import TaskManager
from voicepilot.router import registry, repair, router
from voicepilot.router.registry import Context
from voicepilot.skills import games, messengers, watch
from voicepilot.skills.common import use_gpu
from voicepilot.voice import audio, sounds, stt, tts
from voicepilot.voice.barge import BargeIn
from voicepilot.voice.ptt import Listener
from voicepilot.voice.wake import WakeWord, strip_wake

log = logging.getLogger("voicepilot")


class Pilot:
    def __init__(self):
        self.capture = audio.Capture(self._captured)
        self.tasks = TaskManager(on_finish=self._finished)
        self._via_wake = False
        self._explain = False
        self.listener = Listener(self.on_press, lambda: None)  # a press is the whole trigger
        self.wake = WakeWord(self.on_wake)
        self._wake_cond = threading.Condition()
        self._wake_verdict = None
        self.barge = BargeIn(self.on_barge, model_provider=lambda: self.wake.model)

    # ---- state -----------------------------------------------------------
    def enabled(self) -> bool:
        return bool(config.load().get("enabled", True))

    @property
    def busy(self) -> bool:
        return self.tasks.busy

    def apply_config(self) -> None:
        cfg = config.load()
        if not cfg.get("enabled", True):
            self.shutdown_agent()
            return
        devices.start()
        stt.warm()
        self.wake.set_enabled(bool(cfg["wake_word"]))
        if not self.busy and not self.capture.active:
            events.set_state("idle")

    def shutdown_agent(self) -> None:
        """Stop listening and drop every model so Game Mode gets the RAM and VRAM back."""
        self.tasks.cancel("stopped")
        tts.stop()
        messengers.clear()
        if self.capture.active:
            self.capture.abort()
        self.barge.stop()
        self.wake.set_enabled(False)
        devices.close()
        stt.release()
        llm.release_all()
        from voicepilot.perceive import ocr
        ocr.release()
        events.set_state("off")
        events.emit("info", "Rory is off. Models and the microphone are released.")

    # ---- triggers --------------------------------------------------------
    def on_press(self) -> None:
        """Press: listen. Again while listening: stop listening. While working: cancel and listen."""
        if not self.enabled():
            events.emit("info", "Rory is off.")
            return
        if self.capture.active:
            self.capture.stop("stopped")
            return
        from voicepilot import notes

        if not self.busy and notes.shown() is not None:
            notes.hide()  # the first press only takes the note card off the screen
            return
        if self.busy:
            self.tasks.cancel("interrupted")
            tts.stop()
        self._listen(via_wake=False)

    def on_wake(self) -> None:
        """Vosk heard the wake phrase. Record silently at once (so "hey rory, open X" in one
        breath works) and only chime, show the pill or interrupt once Whisper confirms it."""
        if not self.enabled() or self.capture.active:
            return
        self._wake_verdict = None
        self._listen(via_wake=True, quiet=True)
        if self.capture.active:
            threading.Thread(target=self._confirm_wake, daemon=True, name="wake-check").start()

    def _confirm_wake(self) -> None:
        from voicepilot.voice import wake as _wake
        from voicepilot.voice.mic import mic as _mic

        time.sleep(0.6)  # let the wake phrase finish before checking it
        ok, heard = _wake.confirm(_mic.recent(_wake.CONFIRM_S))
        with self._wake_cond:
            self._wake_verdict = ok
            self._wake_cond.notify_all()
        if not ok:
            log.info("wake rejected (%s)", heard or "nothing")
            self.capture.abort()
            self.wake.pause(False)
            return
        log.info("wake confirmed (%s)", heard)
        if self.busy:
            self.tasks.cancel("interrupted")
            tts.stop()
        self._announce_listening(followup=False)

    def on_barge(self) -> None:
        """Stop / Enough: cancel work and speech. Not a new command."""
        if self.tasks.cancel("stopped"):
            tts.stop()

    def _listen(self, via_wake: bool, hold: bool = False, quiet: bool = False) -> None:
        self._via_wake = via_wake
        self.wake.pause(True)
        try:
            # After the wake word, keep the last second so "hey rory open X" in one breath works.
            self.capture.start(prebuffer_s=1.5 if via_wake else 0.0, hold=hold)
        except OSError:
            self.wake.pause(False)
            events.emit("error", "Could not open the microphone.")
            return
        if not quiet:
            self._announce_listening(followup=False)

    def _announce_listening(self, followup: bool) -> None:
        sounds.play("start")
        llm.prewarm(use_gpu())  # loads during speech; a no-op if it is already warm
        events.set_state("listening")
        events.emit("listening", "Listening…")

    def _captured(self, wav: str | None, reason: str) -> None:
        if self._via_wake:
            with self._wake_cond:  # the Whisper check may still be running
                self._wake_cond.wait_for(lambda: self._wake_verdict is not None, timeout=5.0)
                verdict = self._wake_verdict
            if verdict is False:
                return  # rejected wake: already dropped quietly
        sounds.play("stop")
        self.wake.pause(False)  # the wake word stays live while the task runs
        if wav is None:
            self._explain = False
            if not self.busy:
                events.set_state("idle")
            events.emit("info", "Didn't hear anything." if reason == "nothing" else "Listening stopped.")
            return
        source = "wake" if self._via_wake else "button"
        via_wake, explain = self._via_wake, self._explain
        self._explain = False
        self.submit(lambda task, trace, progress: self._from_audio(task, trace, progress, wav, via_wake, explain),
                    source, end=reason)

    # ---- tasks -----------------------------------------------------------
    def submit(self, body, source: str, title: str = "", **trace_extra):
        """Run body(task, trace, progress) as the one current task (replacing any running one)."""
        def run(task):
            trace = request_log.new_trace(source)
            trace.update(trace_extra)
            progress = Progress(task.id, source, title)
            task.trace, task.progress = trace, progress
            bind(progress)
            task.token.on_cancel(tts.stop)
            events.set_state("working")
            self.barge.start()
            return body(task, trace, progress)

        return self.tasks.submit(run, title=title, source=source)

    def _finished(self, task, ok: bool, message: str, error) -> None:
        progress = getattr(task, "progress", None)
        trace = getattr(task, "trace", None)
        latest = self.tasks.current is task
        if latest:
            self.barge.stop()
        if progress is not None:
            progress.finish(ok, message)
        bind(None)
        if trace is not None:
            trace.pop("_macro", None)
            trace.update(ok=ok, result=message, thread=progress.history if progress else [])
            if task.token.is_set():
                trace["cancelled"] = task.token.reason
            try:
                request_log.record(trace)
            except OSError:
                log.exception("request log failed")
        if latest and not self.capture.active:
            events.set_state("idle")

    def _from_audio(self, task, trace, progress, wav: str, via_wake: bool, explain: bool):
        progress.stage("transcribing")
        request_log.keep_audio(trace, wav)
        started = time.monotonic()
        raw = stt.transcribe(wav, use_gpu())
        trace.update(stt_raw=raw, stt_s=round(time.monotonic() - started, 2), stt_model=stt.model_name())
        try:
            os.remove(wav)
        except OSError:
            pass
        task.token.check()
        text = strip_wake(raw) if via_wake else raw
        if not text:
            return False, "Heard nothing after the wake word." if via_wake else "Heard nothing."
        if explain:
            trace["text"] = text
            saved = watch.save_command(text)
            return True, f'Saved "{saved["command"]}". Next time I hear something similar I will follow how you did it.'
        return self._handle(task, trace, progress, text)

    def _handle(self, task, trace, progress, text: str, repaired: bool = False):
        trace["text"] = text
        progress.set_title(text)
        progress.stage("thinking")
        from voicepilot.agent import entry

        if not repaired and entry.use_engine(text):
            return entry.run(text, task, progress, trace)
        gpu = use_gpu()
        running = ", ".join(g["name"] for g in games.running())
        started = time.monotonic()
        found = router.route(text, running, gpu)
        trace.update(route=found.kind, intent=found.intent, skill=found.skill,
                     route_s=round(time.monotonic() - started, 2), gpu=gpu)
        log.info("route: %s -> %s %s", found.kind, found.skill, found.intent)
        if found.kind == "blocked":
            return False, found.message
        skill = registry.get(found.skill)
        if skill is None:
            return False, f"No skill named {found.skill}."
        task.token.check()
        if found.macro is not None:
            trace["_macro"] = found.macro
            trace["macro"] = found.macro.get("command")
        ctx = Context(text, found.intent, task.token, progress, trace)
        progress.stage(skill.stage)
        ok, message = skill.run(ctx)
        task.token.check()
        if not ok and not repaired and repair.DEAD_END.search(message or ""):
            fixed = repair.fix(text, gpu)
            if fixed:
                trace["repaired"] = {"from": text, "to": fixed, "first_result": message}
                progress.set_title(fixed)
                return self._handle(task, trace, progress, fixed, repaired=True)
        if not ok and found.kind in ("llm", "rule") and found.skill in _EXPLORABLE:
            # The ready-made path didn't work: work it out on the screen instead of stopping.
            from voicepilot.router import planner

            trace["fallback"] = {"skill": found.skill, "result": message}
            trace["skill"] = "explore"
            progress.stage("acting", "Working it out on screen")
            ok, message = planner.explore(text, text, [])
            task.token.check()
        if ok and message and (skill.speak or trace.get("speak")) and tts.enabled():
            progress.stage("speaking", message)
            tts.speak(message, cancel=task.token)
        return ok, message

    def say(self, text: str):
        """Run typed text as a command (panel text box, CLI, tests)."""
        if not self.enabled():
            raise ValueError("Rory is off.")
        return self.submit(lambda task, trace, progress: self._handle(task, trace, progress, text), "text", title=text)


# Skills whose failure can still be worked out by clicking through the UI.
_EXPLORABLE = {"open_app", "screen_task", "change_setting", "change_controls", "steam_ui", "open_steam",
               "steam_settings", "steam_setting", "steam_page", "window", "send_message", "discord_join",
               "open_website", "open_game_page", "steam_input"}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    session.apply()
    from voicepilot.voice.mic import mic
    mic.wait_for_pipewire()
    pilot = Pilot()
    pilot.listener.start()
    if config.load().get("enabled", True):
        devices.start()
    pilot.apply_config()
    from voicepilot.agent import entry

    entry.warm_in_background(pilot)
    server = api.serve(pilot)
    ptt = config.load()["ptt"]
    log.info("rory ready on %s:%s; push-to-talk %s", config.HOST, config.PORT,
             ptt["codes"] or "not set (learn it in the Decky panel)")
    try:
        server.serve_forever()
    finally:
        stt.release()
        api.remove_state()


if __name__ == "__main__":
    main()
