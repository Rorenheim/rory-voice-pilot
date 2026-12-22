"""Rory service wiring: triggers -> capture -> task (speech to text -> agent).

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
from voicepilot.skills import games, messengers, watch
from voicepilot.skills.common import use_gpu
from voicepilot.voice import audio, sounds, stt, tts
from voicepilot.voice.barge import BargeIn
from voicepilot.voice.ptt import Listener
from voicepilot.voice.wake import WakeWord

log = logging.getLogger("voicepilot")


ANSWER_WAIT_S = 12.0        # how long the microphone stays open for the answer to a question
WAITING_SHOWN_S = 30.0      # how long the pill shows an open question when nobody answers


class Pilot:
    def __init__(self):
        self.capture = audio.Capture(self._captured)
        self.tasks = TaskManager(on_finish=self._finished)
        self._via_wake = False
        self._source = "button"  # what opened the microphone last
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
        tts.release()
        llm.release_all()
        from voicepilot.perceive import ocr
        ocr.release()
        events.set_state("off")
        events.emit("info", "Rory is off. Models and the microphone are released.")

    def on_mic_missing(self, missing: bool) -> None:
        self.wake.error = "No microphone is connected." if missing else ""
        if missing and self.enabled():
            events.emit("error", "No microphone. Turn on your headset or plug one in.")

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

        time.sleep(_wake.SETTLE_S)  # let the wake phrase finish before checking it
        since = self.capture.elapsed
        ok, heard = _wake.confirm(_mic.recent(_wake.CONFIRM_S))
        with self._wake_cond:
            self._wake_verdict = ok
            self._wake_cond.notify_all()
        if not ok:
            log.info("wake rejected (%s)", heard or "nothing")
            self.capture.abort()
            self.wake.pause(False)
            return
        fresh = _wake.only_wake(heard) and self.capture.rearm(since)
        if fresh:
            self._via_wake = False  # the recording now starts after the wake phrase
        else:
            self.capture.go_on()
        log.info("wake confirmed (%s)%s", heard, "" if fresh else ", the command is being said already")
        if self.busy:
            self.tasks.cancel("interrupted")
            tts.stop()
        self._announce_listening(followup=False)

    def on_barge(self) -> None:
        """Stop / Enough: cancel work and speech. Not a new command."""
        if self.tasks.cancel("stopped"):
            tts.stop()

    def _listen(self, via_wake: bool, hold: bool = False, wait_s: float | None = None,
                nothing_s: float | None = None, followup: bool = False, quiet: bool = False, chat: bool = False) -> None:
        from voicepilot.voice.mic import mic

        self._via_wake, self._source = via_wake, "wake" if via_wake else "button"
        self._following, self._chat = followup, chat
        self.wake.pause(True)
        try:
            # After the wake word, keep the last second so "hey rory open X" in one breath works.
            self.capture.start(prebuffer_s=1.5 if via_wake else 0.0, hold=hold,
                               wait_s=wait_s, nothing_s=nothing_s, waiting=quiet,
                               enough=self._settles if followup and not chat else None)
        except OSError:
            self.wake.pause(False)
            events.emit("error", "Could not open the microphone.")
            return
        if not mic.running:
            self.capture.abort()
            self.wake.pause(False)
            events.emit("error", "No microphone. Turn on your headset or plug one in.")
            if tts.enabled():
                tts.speak("I can't hear you. No microphone is connected.")
            return
        if not quiet:
            self._announce_listening(followup)

    @staticmethod
    def _settles(text: str) -> bool:
        from voicepilot.agent import entry

        return entry.settles(text)

    def _announce_listening(self, followup: bool) -> None:
        if not followup:
            sounds.play("start")
        llm.prewarm()  # loads during speech; a no-op if it is already warm
        tts.warm()
        events.set_state("listening")
        events.emit("listening", "Listening for a follow-up…" if followup else "Listening…")

    def _captured(self, wav: str | None, reason: str) -> None:
        if self._source == "wake":
            with self._wake_cond:  # the Whisper check may still be running
                self._wake_cond.wait_for(lambda: self._wake_verdict is not None, timeout=5.0)
                verdict = self._wake_verdict
            if verdict is False:
                return  # rejected wake: already dropped quietly
        following, self._following = getattr(self, "_following", False), False
        chat, self._chat = getattr(self, "_chat", False), False
        if chat and wav is not None:  # nobody said "Hey Rory": first make sure it is meant for Rory
            self.wake.pause(False)
            threading.Thread(target=self._chat_heard, args=(wav, self.capture.heard, reason), daemon=True, name="chat-check").start()
            return
        if not (following and wav is None):
            sounds.play("stop")
        self.wake.pause(False)  # the wake word stays live while the task runs
        if wav is None and following:
            if not self.busy:
                if self.tasks.current is not None:
                    self._stop_waiting(self.tasks.current)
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
                            self._source)
                return
            events.emit("info", "Listening stopped.")
            return
        early = self.capture.heard
        source = "followup" if following else self._source
        via_wake, explain = self._via_wake, self._explain
        self._explain = False
        self.submit(lambda task, trace, progress: self._from_audio(task, trace, progress, wav, via_wake, explain, early),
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
        devices.drop_idle_pad()
        asks = ok and not stalled and self._asks(trace)
        if progress is not None and asks and latest:
            progress.wait(message)
            timer = threading.Timer(WAITING_SHOWN_S, self._stop_waiting, (task,))
            timer.daemon = True
            timer.start()
        elif progress is not None:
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
        if latest and trace is not None and trace.get("source") in ("wake", "button", "followup"):
            self._followup(task, trace, asks)

    @staticmethod
    def _asks(trace: dict | None) -> bool:
        """Whether this request ended with a question that is still open."""
        from voicepilot.agent import engine

        waiting = engine.pending_approval() if trace and trace.get("task_id") else None
        return bool(waiting and waiting["task_id"] == trace["task_id"])

    def _stop_waiting(self, task) -> None:
        if self.tasks.current is task and not self.capture.active and task.progress is not None:
            task.progress.let_go()

    def _followup(self, task, trace: dict, asks: bool) -> None:
        """After a question the microphone opens for the answer, and after every other spoken command for the next one, no
        wake word needed. (This runs at the end of the task's own thread, so self.busy is still true here and says
        nothing.)"""
        asked = asks or bool(re.search(r"\?\W*(\([^)]*\))?\W*$", str(trace.get("result") or ""))) or bool(trace.get("listen_again"))
        if not self.enabled() or self.capture.active or self.tasks.current is not task:
            return
        if not asked:
            seconds = float(config.load().get("chat_s") or 0)
            settled = self._settles(str(trace.get("text") or ""))  # a yes or no ends the exchange
            if seconds > 0 and not settled and not trace.get("quiet") and not trace.get("cancelled") and trace.get("skill") != "stop":
                self._chat_after, self._chat_until = task, time.monotonic() + seconds
                self._listen(via_wake=False, wait_s=seconds, nothing_s=seconds, followup=True, chat=True)
            return
        seconds = max(ANSWER_WAIT_S, float(config.load().get("followup_s") or 0))
        self._listen(via_wake=False, wait_s=seconds, nothing_s=seconds, followup=True)

    def _chat_heard(self, wav: str, early, reason: str) -> None:
        """Something was said in the window after a command. The TV or somebody else in the room is ignored without a
        sound, and the rest of the window stays open."""
        from types import SimpleNamespace

        from voicepilot.voice import recovery

        after = self._chat_after
        if early is not None and early.ready.wait(8.0) and early.text is not None:
            raw, quality = early.text, early.quality
        else:
            raw, quality = stt.hear(wav, use_gpu())
        meant = recovery.meant_for_rory(raw, quality)
        log.info("chat: %s (%s)", "goes on" if meant else "not for Rory", raw if meant else f"{len(raw or '')} letters")
        if self.capture.active or self.tasks.current is not after:
            return  # the wake word, the button or the panel was quicker
        if not meant:
            left = self._chat_until - time.monotonic()
            if left > 1.5:
                self._listen(via_wake=False, wait_s=left, nothing_s=left, followup=True, chat=True)
            elif not self.busy:
                events.set_state("idle")
            return
        sounds.play("stop")
        ready = threading.Event()
        ready.set()
        heard = SimpleNamespace(ready=ready, text=raw, quality=quality)
        self.submit(lambda task, trace, progress: self._from_audio(task, trace, progress, wav, False, False, heard),
                    "followup", end=reason)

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

    def _from_audio(self, task, trace, progress, wav: str, via_wake: bool, explain: bool, early=None):
        progress.stage("transcribing")
        request_log.keep_audio(trace, wav)
        started = time.monotonic()
        from voicepilot.voice import recovery

        raw, quality = None, {}
        if early is not None and early.ready.wait(8.0):  # transcribed during the pause that ended the command
            raw, quality = early.text, early.quality
        if raw is None:
            raw, quality = stt.hear(wav, use_gpu())
        trace.update(stt_raw=raw, stt_model=stt.model_name())
        from voicepilot.agent import entry

        waiting = entry.anything_waiting()
        verdict = recovery.classify(raw, via_wake, quality, answering=bool(waiting))
        if recovery.unsure(verdict, quality) or waiting and verdict.kind != "ok":
            again = stt.second_opinion(wav)
            if again is not None:
                other = recovery.classify(again[0], via_wake, again[1], answering=bool(waiting))
                trace.update(stt_second=again[0])
                if other.kind == "ok":
                    verdict = other
        trace.update(stt_s=round(time.monotonic() - started, 2))
        try:
            os.remove(wav)
        except OSError:
            pass
        task.token.check()
        trace.update(heard=verdict.kind, heard_why=verdict.reason)
        if verdict.kind != "ok":
            yes_no = waiting and waiting.get("kind") != "question" and trace.get("source") == "followup"
            return self._not_understood(task, trace, "answer" if yes_no else verdict.kind)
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

    def _handle(self, task, trace, progress, text: str):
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
        again = conversation.said_before(text)
        if again is not None:
            trace.update(route="stop", skill="repeat")
            entry.speak(again, task, trace)
            return True, again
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
        resolved, kind = conversation.resolve(text)
        if resolved != text:
            trace.update(resolved=resolved, followup_kind=kind)
            text = resolved
            progress.set_title(text)
        conversation.begin()
        ok, reply = entry.run(text, task, progress, trace)
        if not ok and self._help and self._help.get("retrying"):
            return False, "I couldn't do that."
        return ok, reply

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


def load_all() -> None:
    """Load every module now, so that changing Rory's files later cannot mix old and new code in the running service."""
    import importlib
    import pkgutil

    import voicepilot
    skip = ("voicepilot.bench", "voicepilot.train", "voicepilot.hud", "voicepilot.cli", "voicepilot.doctor")  # not part of the service
    for m in pkgutil.walk_packages(voicepilot.__path__, "voicepilot.", onerror=lambda name: None):
        if m.name.startswith(skip) or m.name.endswith("__main__"):
            continue
        try:
            importlib.import_module(m.name)
        except Exception as e:  # noqa: BLE001 - an optional part whose package is missing stays off
            log.info("not loaded: %s (%s)", m.name, e)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    session.apply()
    from voicepilot.voice.mic import mic
    mic.wait_for_pipewire()
    load_all()
    pilot = Pilot()
    mic.on_missing = pilot.on_mic_missing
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
