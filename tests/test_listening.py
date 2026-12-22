"""The recorder and the microphone choice, with made-up audio: no sound device and no speech model needed."""

import isolate  # noqa: F401 - keeps the user's files out of reach

import threading
import time
import unittest
from unittest import mock

from voicepilot.voice import audio, recovery, stt, wake
from voicepilot.voice.mic import CHUNK_BYTES, CHUNK_S, MicStream

LOUD, QUIET = b"\x01" * CHUNK_BYTES, b"\x00" * CHUNK_BYTES


class FakeVad:
    def prob(self, chunk):
        return 1.0 if chunk == LOUD else 0.0


class Listening(unittest.TestCase):
    def setUp(self):
        self.ended = []
        self.text = "open the library"
        self.asked = []
        for patch in (mock.patch.object(audio.mic, "hold"), mock.patch.object(audio.mic, "let_go"),
                      mock.patch.object(audio.mic, "recent", lambda s: b""),
                      mock.patch.object(audio.vad, "available", lambda: True),
                      mock.patch.object(audio.vad, "Stream", FakeVad),
                      mock.patch.object(stt, "hear", self._hear)):
            patch.start()
            self.addCleanup(patch.stop)
        self.capture = audio.Capture(lambda wav, reason: self.ended.append((bool(wav), reason)))

    def _hear(self, _path, *_a, **_k):
        self.asked.append(1)
        return self.text, {"avg_logprob": -0.2}

    def say(self, seconds, chunk=LOUD):
        for _ in range(round(seconds / CHUNK_S)):
            self.capture._feed(chunk)
            tail = self.capture._tail
            if tail is not None:
                tail.ready.wait(2)

    def test_the_wake_phrase_alone_does_not_end_the_recording(self):
        self.capture.start(waiting=True)
        self.say(0.6)
        self.say(4.0, QUIET)  # a slow wake check
        self.assertEqual(self.ended, [])
        self.assertTrue(self.capture.rearm(0.8))
        self.say(6.0, QUIET)  # thinking after the chime
        self.assertEqual(self.ended, [])
        self.say(1.0)
        self.say(1.5, QUIET)
        self.assertEqual(self.ended, [(True, "silence")])

    def test_real_mishearings_of_the_wake_word(self):
        from voicepilot.voice.wake import STRIP

        for heard in ("Hey Rody.", "Eirori.", "Eirodi.", "E Errori.", "E Rory.", "Heirory", "Yeah, hey Rory.", "Hey Rody, open Steam"):
            self.assertTrue(STRIP.match(heard), heard)
        for heard in ("Ferrari, Ferrari,", "Hey Adore.", "Why?", "Hey Robby", "Rodeo tonight", "Erode the wall", "Error is here",
                      "Every day", "Here already", "Hey buddy"):
            self.assertFalse(STRIP.match(heard), heard)

    def test_a_yes_ends_the_answer_at_once(self):
        from voicepilot.agent import entry

        for text, quiet in (("Yes.", 0.8), ("No.", 0.8), ("The second one.", None)):
            self.text, self.ended[:] = text, []
            self.capture.start(wait_s=12, nothing_s=12, enough=entry.settles)
            self.say(0.4)
            self.say(0.8, QUIET)
            self.assertEqual(self.ended, [(True, "silence")] if quiet else [], text)
            self.capture.abort()

    def test_a_short_command_does_not_wait_for_the_whole_window(self):
        self.text = "Louder."
        self.capture.start(wait_s=10, nothing_s=10)
        self.say(0.5)
        self.say(2.3, QUIET)
        self.assertEqual(self.ended, [(True, "silence")])

    def test_the_window_still_waits_for_the_first_word(self):
        self.capture.start(wait_s=10, nothing_s=10)
        self.say(9.0, QUIET)
        self.assertEqual(self.ended, [])

    def test_a_command_said_during_the_wake_check_is_kept(self):
        self.capture.start(waiting=True)
        self.say(0.6)
        since = self.capture.elapsed
        self.say(1.2)
        self.assertFalse(self.capture.rearm(since))
        self.say(1.5, QUIET)
        self.assertEqual(self.ended, [(True, "silence")])
        self.assertEqual(self.capture.heard.text, "open the library")

    def test_the_text_is_ready_when_the_pause_ends_the_command(self):
        self.capture.start()
        self.say(1.5)
        self.say(1.5, QUIET)
        self.assertEqual(self.ended, [(True, "silence")])
        self.assertTrue(self.capture.heard.ready.is_set())
        self.assertEqual(len(self.asked), 1)

    def test_text_from_an_earlier_pause_is_not_used(self):
        self.capture.start()
        self.say(1.5)
        self.say(0.8, QUIET)
        first = self.capture._tail
        self.say(1.0)
        self.say(1.5, QUIET)
        self.assertIsNot(self.capture.heard, first)
        self.assertEqual(len(self.asked), 2)

    def test_an_open_end_gets_more_time(self):
        self.text = "open the library and"
        self.capture.start()
        self.say(1.5)
        self.say(1.6, QUIET)
        self.assertEqual(self.ended, [])
        self.say(1.0, QUIET)
        self.assertEqual(self.ended, [(True, "silence")])

    def test_nothing_said_ends_after_the_full_time(self):
        self.capture.start()
        self.say(6.5, QUIET)
        self.assertEqual(self.ended, [])
        self.say(1.0, QUIET)
        self.assertEqual(self.ended, [(False, "nothing")])


class WakeText(unittest.TestCase):
    def test_only_the_wake_phrase(self):
        for text in ("Hey Rory.", "Rory", "Erori. Er", "Hey, Rory!"):
            self.assertTrue(wake.only_wake(text), text)
        for text in ("Hey Rory, open Steam.", "Rory volume up"):
            self.assertFalse(wake.only_wake(text), text)

    def test_second_opinion_only_when_unsure(self):
        ok = recovery.classify("open steam", False, {"avg_logprob": -0.2})
        self.assertFalse(recovery.unsure(ok, {"avg_logprob": -0.2}))
        self.assertTrue(recovery.unsure(ok, {"avg_logprob": -0.9}))
        self.assertFalse(recovery.unsure(recovery.classify("", False, {}), {}))


def source(name, plugged):
    return {"name": name, "plugged": plugged}


class Microphone(unittest.TestCase):
    def pick(self, sources, default="", wanted=""):
        mic = MicStream()
        with mock.patch.object(mic, "_sources", lambda: sources), mock.patch.object(mic, "_run", lambda *a, **k: default), \
                mock.patch("voicepilot.voice.mic.config.load", lambda: {"mic": wanted}):
            return mic.pick_source()

    def test_an_empty_socket_is_no_microphone(self):
        self.assertEqual(self.pick([source("usb.Line", False), source("usb.Mic", False)], "usb.Line"), "")

    def test_the_headset_wins_over_an_empty_default(self):
        self.assertEqual(self.pick([source("usb.Line", False), source("bluez_input.X", True)], "usb.Line"), "bluez_input.X")

    def test_default_then_bluetooth_then_usb(self):
        both = [source("pci.Mic", True), source("usb.Mic", True), source("bluez_input.X", True)]
        self.assertEqual(self.pick(both, "pci.Mic"), "pci.Mic")
        self.assertEqual(self.pick(both), "bluez_input.X")
        self.assertEqual(self.pick(both[:2]), "usb.Mic")

    def test_a_mic_chosen_by_hand_is_used(self):
        self.assertEqual(self.pick([source("usb.Line", False)], wanted="usb.Line"), "usb.Line")

    def test_missing_is_told_once_and_only_after_a_while(self):
        mic, told, seen = MicStream(), [], threading.Event()
        mic.on_missing = lambda gone: (told.append(gone), seen.set())
        with mock.patch("voicepilot.voice.mic._MISSING_S", 0.05):
            mic._note(False)
            self.assertFalse(mic.missing)
            time.sleep(0.06)
            mic._note(False)
            mic._note(False)
            self.assertTrue(seen.wait(1))
            seen.clear()
            mic._note(True)
            self.assertTrue(seen.wait(1))
        self.assertEqual(told, [True, False])


if __name__ == "__main__":
    unittest.main()
