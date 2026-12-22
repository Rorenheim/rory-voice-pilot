"""Rory's spoken replies, without a model: text to sounds, choosing a voice, stopping, falling back."""

import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

import isolate  # noqa: F401 - never touches the real settings
from voicepilot.api import server
from voicepilot.voice import kokoro, tts


def _espeak(ipa):
    """espeak-ng that answers with these phonemes, one text part after another."""
    answers = iter(ipa)
    return (mock.patch.object(kokoro, "_espeak", lambda: (["espeak-ng"], {})),
            mock.patch.object(kokoro.subprocess, "run",
                              side_effect=lambda *a, **k: mock.Mock(returncode=0, stdout=next(answers).encode())))


class Phonemes(unittest.TestCase):
    def say(self, text, ipa, british=False):
        a, b = _espeak(ipa)
        with a, b:
            return kokoro.phonemes(text, british)

    def test_sounds_become_kokoros_letters(self):
        self.assertEqual(self.say("Hello there", ["həlˈo^ʊ ðˈɛ^ɹ"]), "həlˈO ðˈɛɹ")
        self.assertEqual(self.say("Hello", ["həlˈə^ʊ"], british=True), "həlˈQ")

    def test_punctuation_is_kept(self):
        self.assertEqual(self.say("Done. Next, go!", ["dˈʌn", "nˈɛkst", "ɡˈo^ʊ"]), "dˈʌn. nˈɛkst, ɡˈO!")

    def test_a_dot_inside_a_number_is_no_pause(self):
        self.assertEqual(self.say("Version 7.5", ["a b"]), "a b")


    def test_the_last_sound_is_not_lost(self):
        a, b = _espeak(["plˈe^ɪ"])
        with a, b as run:
            kokoro.phonemes("play")
        self.assertTrue(run.call_args.kwargs["input"].endswith(b"\n"))  # espeak-ng drops it otherwise


class Sentences(unittest.TestCase):
    def test_split(self):
        self.assertEqual(tts._sentences("One. Two? Three"), ["One.", "Two?", "Three"])

    def test_nothing_is_lost_in_a_long_one(self):
        for text in ("word " * 200, "x" * 700, "a, " * 300):
            text = text.strip()
            pieces = tts._sentences(text)
            self.assertEqual("".join(pieces).replace(" ", ""), text.replace(" ", ""))
            self.assertLessEqual(max(map(len, pieces)), 250)


class Choice(unittest.TestCase):
    def pick(self, wanted, installed, piper):
        with mock.patch.object(tts.config, "load", lambda: {"voice": wanted}), \
                mock.patch.object(kokoro, "voices", lambda: {v: kokoro.VOICES[v] for v in installed}), \
                mock.patch.object(tts, "_piper_ready", lambda: piper):
            return tts.current()

    def test_the_chosen_one_or_what_there_is(self):
        self.assertEqual(self.pick("bm_george", ["af_heart", "bm_george"], True), "bm_george")
        self.assertEqual(self.pick("piper", ["af_heart"], True), "piper")
        self.assertEqual(self.pick("bm_george", ["af_heart"], True), "af_heart")
        self.assertEqual(self.pick("af_heart", [], True), "piper")
        self.assertEqual(self.pick("af_heart", [], False), "")

    def test_only_an_installed_voice_can_be_set_or_tried(self):
        with mock.patch.object(tts, "voices", lambda: [{"id": "af_heart", "name": "Heart"}]), \
                mock.patch.object(server, "pilot", mock.Mock()), \
                mock.patch.object(server.config, "update", lambda changes: changes), \
                mock.patch.object(tts, "speak") as speak:
            for method in ("config_set", "voice_try"):
                with self.assertRaises(ValueError):
                    server._api(method, {"voice": "../../etc/passwd"})
            self.assertEqual(server._api("config_set", {"voice": "af_heart"}), {"voice": "af_heart"})
            server._api("voice_try", {"voice": "af_heart"})
            time.sleep(0.05)
            self.assertEqual(speak.call_args.kwargs["voice"], "af_heart")


class Speaking(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.played, self.play_s = [], 0.0
        self.on = True

        def play(cmd, **_):
            self.played.append(cmd[1])
            return self.real(["sleep", str(self.play_s)], **_)

        self.real = tts.subprocess.Popen
        for patch in (mock.patch.object(tts.config, "RUNTIME_DIR", self.dir.name),
                      mock.patch.object(tts, "enabled", lambda: self.on),
                      mock.patch.object(tts, "current", lambda: "af_heart"),
                      mock.patch.object(tts.subprocess, "Popen", play),
                      mock.patch.object(kokoro, "synth", self.synth)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.dir.cleanup)
        self.made = []

    def synth(self, text, voice):
        self.made.append((text, voice))
        return np.zeros(100, dtype=np.float32)

    def left_over(self):
        for _ in range(100):
            if not os.listdir(self.dir.name):
                return []
            time.sleep(0.02)
        return os.listdir(self.dir.name)

    def test_each_sentence_in_order_and_no_files_left(self):
        self.assertTrue(tts.speak("One. Two. Three."))
        self.assertEqual([t for t, _ in self.made], ["One.", "Two.", "Three."])
        self.assertEqual(len(self.played), 3)
        self.assertEqual(self.left_over(), [])

    def test_stop_ends_all_of_it(self):
        self.play_s = 5
        for end in ("stop", "cancel"):
            cancel, began = threading.Event(), time.monotonic()
            self.played.clear()
            threading.Timer(0.2, tts.stop if end == "stop" else cancel.set).start()
            self.assertFalse(tts.speak("One. Two. Three.", cancel=cancel))
            self.assertLess(time.monotonic() - began, 2)
            self.assertEqual(len(self.played), 1)
            self.assertEqual(self.left_over(), [])

    def test_off_means_silent_except_for_a_sample(self):
        self.on = False
        self.assertFalse(tts.speak("One."))
        self.assertTrue(tts.speak("One.", voice="bm_george"))
        self.assertEqual(self.made, [("One.", "bm_george")])

    def test_piper_steps_in(self):
        with mock.patch.object(kokoro, "synth", side_effect=OSError("broken")), \
                mock.patch.object(tts, "_piper") as piper:
            with mock.patch.object(tts, "_piper_ready", lambda: True), self.assertLogs("voicepilot"):
                self.assertTrue(tts.speak("One."))
            piper.assert_called_once()
            with mock.patch.object(tts, "_piper_ready", lambda: False), self.assertLogs("voicepilot"):
                self.assertFalse(tts.speak("One."))
        self.assertEqual(self.left_over(), [])


if __name__ == "__main__":
    unittest.main()
