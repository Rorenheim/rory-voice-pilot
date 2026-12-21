"""Rory service wiring: triggers -> capture -> task (speech to text -> router -> skill).

One task at a time, and a new command replaces the running one:
  - button press or "Hey Rory" while a task runs: cancel it and listen for the new command
  - "Stop" / "Enough" while a task runs: cancel it, start nothing
  - text from the panel or the API: cancel the running task and run the text
"""

import logging
import os
import re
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
        self._help: dict | None = None
        self._help_listen = False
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
        from voicepilot.core import watchers

        if watchers.warning():
            watchers.cancel_timer()
            events.emit("info", "Sleep timer cancelled.")
            return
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

    def _listen(self, via_wake: bool, hold: bool = False, wait_s: float | None = None,
                nothing_s: float | None = None, followup: bool = False, quiet: bool = False) -> None:
        self._via_wake = via_wake
        self._following = followup
        self.wake.pause(True)
        try:
            # After the wake word, keep the last second so "hey rory open X" in one breath works.
            self.capture.start(prebuffer_s=1.5 if via_wake else 0.0, hold=hold,
                               wait_s=wait_s, nothing_s=nothing_s)
        except OSError:
            self.wake.pause(False)
            events.emit("error", "Could not open the microphone.")
            return
        if not quiet:
            self._announce_listening(followup)

    def _announce_listening(self, followup: bool) -> None:
        if not followup:
            sounds.play("start")
        llm.prewarm(use_gpu())  # loads during speech; a no-op if it is already warm
        events.set_state("listening")
        events.emit("listening", "Listening for a follow-up…" if followup else "Listening…")

    def _captured(self, wav: str | None, reason: str) -> None:
        if self._via_wake:
            with self._wake_cond:  # the Whisper check may still be running
                self._wake_cond.wait_for(lambda: self._wake_verdict is not None, timeout=5.0)
                verdict = self._wake_verdict
            if verdict is False:
                return  # rejected wake: already dropped quietly
        following, self._following = getattr(self, "_following", False), False
        if not (following and wav is None):
            sounds.play("stop")
        self.wake.pause(False)  # the wake word stays live while the task runs
        if wav is None and following:
            if not self.busy:
                events.set_state("idle")  # no follow-up: close quietly
            return
        if wav is None:
            self._explain = False
            if self._help_listen:
                self._help_listen = False
                self._help = None
                events.emit("info", "I couldn't do that.")
                if tts.enabled():
                    tts.speak("I couldn't do that.")
            if not self.busy:
                events.set_state("idle")
            if reason == "nothing" and not self.busy:
                self.submit(lambda task, trace, progress: self._not_understood(task, trace, "silence"),
                            "wake" if self._via_wake else "button")
                return
            events.emit("info", "Listening stopped.")
            return
        source = "followup" if following else ("wake" if self._via_wake else "button")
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
            self._watch_stall(task)
            return body(task, trace, progress)

        return self.tasks.submit(run, title=title, source=source)

    def _warm_pad(self, task) -> None:
        if getattr(task, "held_pad", False):
            return
        devices.hold_pad()
        task.held_pad = True

    def _cool_pad(self, task) -> None:
        if getattr(task, "held_pad", False):
            devices.release_pad()
            task.held_pad = False
        devices.drop_idle_pad()

    def _watch_stall(self, task) -> None:
        stall_s = float(config.load().get("stall_s") or 150)

        def watch():
            if task.done.wait(stall_s):
                return
            if self.tasks.current is task and task.alive:
                log.info("task %s stalled after %.0f s", task.id, stall_s)
                task.token.set("stalled")

        threading.Thread(target=watch, daemon=True, name=f"stall-{task.id}").start()

    def _finished(self, task, ok: bool, message: str, error) -> None:
        progress = getattr(task, "progress", None)
        trace = getattr(task, "trace", None)
        latest = self.tasks.current is task
        stalled = task.token.reason == "stalled"
        retrying = bool(self._help and self._help.get("retrying"))
        if stalled:
            ok = False
            message = "I'm stuck on that."
        elif retrying and not ok and latest:
            message = "I couldn't do that."
            self._help = None
        elif ok:
            self._help = None
        if latest:
            self.barge.stop()
        self._cool_pad(task)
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
            try:
                from voicepilot.agent import conversation

                conversation.record(trace)
            except Exception:  # noqa: BLE001 - the thread is a hint
                log.exception("conversation record failed")
        if latest and stalled:
            self._ask_for_help(trace, retrying)
            return
        if latest and retrying and not ok and tts.enabled():
            tts.speak("I couldn't do that.")
        if latest and not self.capture.active:
            events.set_state("idle")
        if latest and trace is not None and (trace.get("spoke") or trace.get("listen_again")):
            self._followup(trace)

    def _followup(self, trace: dict) -> None:
        """After Rory answers or asks out loud, listen a few seconds for a reply without the wake word."""
        seconds = float(config.load().get("followup_s") or 0)
        if seconds <= 0 or not self.enabled() or self.capture.active or self.busy:
            return
        asked = str(trace.get("result") or "").rstrip().endswith("?") or bool(trace.get("listen_again"))
        if games.running() and not asked:
            return  # in a match only a question keeps the mic open
        self._listen(via_wake=False, wait_s=seconds, nothing_s=seconds, followup=True)

    def _ask_for_help(self, trace: dict | None, retrying: bool) -> None:
        if retrying:
            self._help = None
            events.emit("info", "I couldn't do that.")
            if tts.enabled():
                tts.speak("I couldn't do that.")
            events.set_state("idle")
            return
        original = str((trace or {}).get("text") or "")
        self._help = {"original": original, "retrying": False}
        prompt = "I'm stuck on that. Can you rephrase it, or do something to help me?"
        events.emit("info", prompt)
        if tts.enabled():
            tts.speak(prompt)
        if not self.enabled() or self.capture.active:
            return
        self._help_listen = True
        self._listen(via_wake=False, wait_s=8.0, nothing_s=12.0)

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
        from voicepilot.voice import recovery

        verdict = recovery.classify(raw, via_wake, stt.last_quality)
        trace.update(heard=verdict.kind, heard_why=verdict.reason)
        if verdict.kind != "ok":
            return self._not_understood(task, trace, verdict.kind)
        self._retries = 0
        text = verdict.text
        from voicepilot.agent import conversation

        if conversation.not_english(text):
            trace["text"] = text
            return False, "I only understand English for now."
        if explain:
            trace["text"] = text
            saved = watch.save_command(text)
            return True, f'Saved "{saved["command"]}". Next time I hear something similar I will follow how you did it.'
        self._help_listen = False
        return self._handle(task, trace, progress, text)

    def _not_understood(self, task, trace, kind: str):
        """Recognition failed: ask again and keep the mic open (up to recovery.MAX_RETRIES times)."""
        from voicepilot.agent import entry
        from voicepilot.voice import recovery

        attempt = getattr(self, "_retries", 0)
        if trace.get("source") == "followup" and kind == "silence":
            self._retries = 0
            trace["quiet"] = True
            return False, "Didn't hear anything."  # a retry that stayed silent closes quietly
        if attempt >= recovery.MAX_RETRIES:
            self._retries = 0
            reply = "Sorry, I couldn't make that out. Say Hey Rory when you want to try again."
        else:
            self._retries = attempt + 1
            reply = recovery.message(kind, attempt)
            trace["listen_again"] = True
        trace["source"] = trace.get("source") if trace.get("source") in ("wake", "button", "followup") else "button"
        entry.speak(reply, task, trace)
        return False, reply

    def _handle(self, task, trace, progress, text: str, repaired: bool = False):
        text = self._help_text(text)
        if text is None:
            self._help = None
            return True, "Okay, I stopped."
        trace["text"] = text
        progress.set_title(text)
        progress.stage("thinking")
        from voicepilot.agent import conversation, entry

        if conversation.wants_reset(text):
            conversation.reset()
            return True, "Okay, starting fresh."
        from voicepilot.voice import recovery

        from voicepilot.core import watchers

        if watchers.warning() and (recovery.is_stop(text) or entry.answer_for(text) is False):
            watchers.cancel_timer()
            trace.update(route="stop", skill="stop")
            return True, "Okay, the PC stays on."
        if recovery.is_stop(text):
            trace.update(route="stop", skill="stop")  # the running task was already replaced (cancelled)
            from voicepilot.agent import engine

            waiting = engine.pending_approval()
            if waiting:
                engine.drop_waiting(waiting["task_id"])
            return True, "Okay, stopped."
        kind = "new"
        if not repaired:
            resolved, kind = conversation.resolve(text)
            if resolved != text:
                trace.update(resolved=resolved, followup_kind=kind)
                text = resolved
                progress.set_title(text)
        conversation.begin()

        # Follow-ups and corrections go to the engine: it sees the conversation; the old router does not.
        if not repaired and (kind != "new" or entry.use_engine(text)):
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
        if found.macro is not None or found.skill in _WARM_PAD:
            self._warm_pad(task)
        task.token.check()
        if found.macro is not None:
            trace["_macro"] = found.macro
            trace["macro"] = found.macro.get("command")
        ctx = Context(text, found.intent, task.token, progress, trace)
        progress.stage(skill.stage)
        from voicepilot.skills import action_cache

        cached = action_cache.lookup(text) if found.skill in action_cache._CACHEABLE else None
        if cached and not action_cache.matches_route(cached, found.skill, found.intent):
            cached = None
        if cached:
            trace["cache"] = {"skill": cached.get("skill"), "hit": True}
            progress.stage("acting", "Repeating the last action")
            ok, message = action_cache.replay(cached)
            if not ok:
                cached = None
        if not cached:
            ok, message = skill.run(ctx)
        task.token.check()
        if not ok and not repaired and repair.DEAD_END.search(message or ""):
            fixed = repair.fix(text, gpu)
            if fixed:
                trace["repaired"] = {"from": text, "to": fixed, "first_result": message}
                progress.set_title(fixed)
                return self._handle(task, trace, progress, fixed, repaired=True)
        if not ok and found.kind in ("llm", "rule") and found.skill in _EXPLORABLE:
            from voicepilot.router import planner

            from voicepilot.skills import steamdom

            steamish = planner._known_steam(found.skill, text)
            if steamish and steamdom.available():
                trace["fallback"] = {"skill": found.skill, "result": message, "retry": "steam"}
                progress.stage("acting", "Retrying in Steam")
                ok, message = planner._steam_retry_run(text)
                task.token.check()
            elif not steamish:
                # The ready-made path didn't work: work it out on the screen instead of stopping.
                trace["fallback"] = {"skill": found.skill, "result": message}
                trace["skill"] = "explore"
                progress.stage("acting", "Working it out on screen")
                self._warm_pad(task)
                ok, message = planner.explore(text, text, [])
                task.token.check()
        if self._help and self._help.get("retrying") and not ok:
            return False, "I couldn't do that."
        if ok:
            from voicepilot.skills import action_cache, agent, steam_settings

            resolved = steam_settings.match_request(text) if found.skill == "steam_setting" else None
            steps = list((agent.LAST_RUN or {}).get("steps") or []) if found.skill in ("screen_task", "change_setting") else []
            action_cache.store(text, found.skill, found.intent, message, resolved=resolved, steps=steps)
        try:
            llm.unload(llm.vision_model())
        except Exception:  # noqa: BLE001
            pass
        if ok and message and (skill.speak or trace.get("speak")) and tts.enabled():
            progress.stage("speaking", message)
            tts.speak(message, cancel=task.token)
        return ok, message

    def say(self, text: str):
        """Run typed text as a command (panel text box, CLI, tests)."""
        if not self.enabled():
            raise ValueError("Rory is off.")
        if self.capture.active and self._help_listen:
            self.capture.abort()
            self._help_listen = False
        return self.submit(lambda task, trace, progress: self._handle(task, trace, progress, text), "text", title=text)

    def _help_text(self, text: str) -> str | None:
        help_state = self._help
        if not help_state:
            return text
        said = (text or "").strip()
        if re.fullmatch(r"(stop|cancel|never ?mind|forget it|no|enough)", said, re.I):
            return None
        help_state["retrying"] = True
        original = help_state.get("original") or ""
        if original and not re.search(
                r"\b(open|close|change|set|go|play|launch|start|turn|select|pick|make)\b", said, re.I):
            return f"{original}. {said}"
        return said


# Skills whose failure can still be worked out by clicking through the UI.
_EXPLORABLE = {"open_app", "screen_task", "change_setting", "change_controls", "steam_ui", "open_steam",
               "steam_settings", "steam_setting", "steam_page", "steam_search", "window", "send_message",
               "discord_join", "open_website", "open_game_page", "steam_input", "gamescope"}

# Multi-step or pad threads: connect the virtual controller once and keep it until the task ends.
_WARM_PAD = {"plan", "screen_task", "change_setting", "change_controls", "gamepad", "steam_ui",
             "gamescope"}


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
    from voicepilot.panel import steam as steam_panel

    steam_panel.start()
    server = api.serve(pilot)
    ptt = config.load()["ptt"]
    log.info("rory ready on %s:%s; push-to-talk %s", config.HOST, config.PORT,
             ptt["codes"] or "not set (learn it in the panel)")
    try:
        server.serve_forever()
    finally:
        stt.release()
        api.remove_state()


if __name__ == "__main__":
    main()
