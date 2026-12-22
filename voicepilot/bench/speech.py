"""Speech benchmark: audio goes in at real speed, through the real wake word, recorder and transcription.

Nothing is carried out and nothing is shown, played or logged: the command's text is where it ends.
Sentences come from the installed Piper voice, with noise and pauses; --recorded adds the clips saved by
debug mode on this PC (they stay on it).

    python3 -m voicepilot.bench.speech [-v] [-k name] [--limit N] [--recorded N]

Reported: was the wake word heard, wake word to chime, end of speech to text, words lost.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import random
import re
import statistics
import subprocess
import tempfile
import threading
import time
import wave
from unittest import mock

import numpy as np

from voicepilot.core import config
from voicepilot.voice.mic import CHUNK_BYTES, CHUNK_S, RATE

CACHE = os.path.join(tempfile.gettempdir(), f"rory-speech-{os.getuid()}")

# name, pause after the wake phrase, what is said (a number = a pause in the middle), background
CASES = [
    ("one_breath", 0.05, ["open the Steam library"], ""),
    ("short_gap", 0.3, ["open my display settings"], ""),
    ("half_second", 0.6, ["go to settings and open the audio tab"], ""),
    ("one_second", 1.0, ["show me my downloads"], ""),
    ("waits_for_chime", 1.6, ["close Cuphead, go to settings, and open my display settings"], ""),
    ("slow_starter", 3.0, ["what is my refresh rate"], ""),
    ("very_slow_starter", 5.0, ["open the store"], ""),
    ("very_short", 1.5, ["volume up"], ""),
    ("one_word", 1.5, ["pause"], ""),
    ("filler_pause", 1.2, ["uhm so can you", 0.9, "open the friends list"], ""),
    ("pause_after_and", 1.2, ["open the library and", 1.5, "start Cuphead"], ""),
    ("thinking_break", 0.4, ["turn on", 0.8, "night mode"], ""),
    ("long_request", 1.4, ["open Steam settings, then go to the customization tab, and after that change my startup movie to "
                           "something different please"], ""),
    ("correction", 1.0, ["set the volume to thirty", 0.7, "no wait, forty percent"], ""),
    ("fan_noise", 1.2, ["limit the frame rate to sixty"], "fan"),
    ("fan_one_breath", 0.05, ["take a screenshot"], "fan"),
    ("game_sound", 1.2, ["turn the brightness down a little"], "game"),
    ("game_short", 1.5, ["mute the sound"], "game"),
    ("nothing_said", 0.0, [], ""),
    ("no_wake_word", None, ["I told Laurie we should open the window before dinner"], ""),
    ("no_wake_word_2", None, ["sorry, the story was really boring, close the door please"], "game"),
]


def _speech(text: str) -> np.ndarray:
    """The sentence in Piper's voice at 16 kHz, without the silence around it."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, hashlib.sha1(text.encode()).hexdigest()[:16] + ".wav")
    if not os.path.exists(path):
        from voicepilot.voice import tts

        lib = os.path.join(tts._PIPER_DIR, "piper")
        env = {**os.environ, "LD_LIBRARY_PATH": lib}
        cmd = [tts._BIN, "--model", tts._VOICE, "--output_file", path, "--quiet"]
        if os.path.isdir(tts._ESPEAK):
            cmd += ["--espeak_data", tts._ESPEAK]
        subprocess.run(cmd, input=text.encode(), check=True, capture_output=True, env=env, timeout=60)
    with wave.open(path, "rb") as handle:
        rate = handle.getframerate()
        data = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16).astype(np.float32)
    n = int(len(data) * RATE / rate)
    data = np.interp(np.linspace(0, len(data) - 1, n), np.arange(len(data)), data)
    loud = np.flatnonzero(np.abs(data) > 250)
    return data[loud[0]:loud[-1] + 1] * 0.5 if len(loud) else data


def _quiet(seconds: float) -> np.ndarray:
    return np.zeros(int(max(0.0, seconds) * RATE), dtype=np.float32)


def _background(kind: str, n: int) -> np.ndarray:
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 1, n).astype(np.float32)
    if kind == "fan":  # low-passed noise
        smooth = np.convolve(noise, np.ones(24) / 24, mode="same")
        return smooth / smooth.std() * 220
    if kind == "game":  # tones, thumps and hiss
        t = np.arange(n) / RATE
        tune = sum(np.sin(2 * np.pi * f * t) * (np.sin(2 * np.pi * r * t) > 0) for f, r in ((220, 1.1), (330, 0.7), (495, 1.9)))
        thump = np.sin(2 * np.pi * 60 * t) * np.exp(-((t * 1.7) % 1) * 9)
        return (tune * 130 + thump * 500 + noise * 60).astype(np.float32)
    return noise * 8


def build(gap, parts: list, background: str) -> tuple[bytes, float, float]:
    """(audio, second at which the wake phrase ends, second at which the speech ends)"""
    pieces = [_quiet(1.0)]
    wake_end = 0.0
    if gap is not None:
        pieces.append(_speech("Hey Rory."))
        wake_end = sum(map(len, pieces)) / RATE
        pieces.append(_quiet(gap))
    for part in parts:
        pieces.append(_quiet(part) if isinstance(part, (int, float)) else _speech(part))
    end = sum(map(len, pieces)) / RATE
    data = np.concatenate(pieces + [_quiet(1.0)])
    data = np.clip(data + _background(background, len(data)), -32000, 32000).astype(np.int16)
    return data.tobytes(), wake_end, end


class Rig:
    """The real Pilot with a fake microphone; what it would do ends in self.texts."""

    def __init__(self):
        self.t0 = 0.0
        self.chime = self.text_at = None
        self.text = None
        self.nothing = threading.Event()
        self.done = threading.Event()

    def __enter__(self):
        from voicepilot import daemon
        from voicepilot.core import requests as request_log
        from voicepilot.voice.mic import mic

        real = config.load
        self.quiet_dir = tempfile.mkdtemp(prefix="rory-speech-run-")

        def load():
            return {**real(), "hud": False, "voiceover": False, "sound_cues": False, "enabled": True, "debug": False}

        self.patches = [
            mock.patch.object(config, "load", load),
            mock.patch.object(config, "RUNTIME_DIR", self.quiet_dir),
            mock.patch.object(daemon.events, "emit", lambda *a, **k: None),
            mock.patch.object(daemon.events, "set_state", lambda *a, **k: None),
            mock.patch.object(daemon.sounds, "play", self._sound),
            mock.patch.object(daemon.llm, "prewarm", lambda *a, **k: None),
            mock.patch.object(daemon, "Progress", lambda *a, **k: mock.MagicMock(history=[])),
            mock.patch.object(daemon.tts, "enabled", lambda: False),
            mock.patch.object(request_log, "record", lambda *a, **k: None),
            mock.patch.object(request_log, "keep_audio", lambda *a, **k: None),
            mock.patch("voicepilot.agent.conversation.record", lambda *a, **k: None),
            mock.patch.object(daemon.Pilot, "_handle", self._handle),
            mock.patch.object(daemon.Pilot, "_not_understood", self._not_understood),
            mock.patch.object(daemon.Pilot, "_followup", lambda *a, **k: None),
            mock.patch.object(daemon.BargeIn, "start", lambda *a: None),
            mock.patch.object(daemon.BargeIn, "stop", lambda *a: None),
        ]
        for patch in self.patches:
            patch.start()
        self.mic = mic
        mic._start = lambda: setattr(mic, "_proc", True)
        mic._stop = lambda: setattr(mic, "_proc", None)
        mic._ensure_watch = lambda: None
        self.pilot = daemon.Pilot()
        self.pilot.wake.set_enabled(True)
        daemon.stt._server.ensure()
        return self

    def __exit__(self, *_exc):
        from voicepilot.voice import stt

        self.pilot.wake.set_enabled(False)
        stt.release()
        for patch in self.patches:
            patch.stop()

    def _now(self) -> float:
        return time.monotonic() - self.t0

    def _sound(self, name):
        if name == "start" and self.chime is None:
            self.chime = self._now()

    def _handle(self, _task, _trace, _progress, text):
        self.text, self.text_at = text, self._now()
        self.done.set()
        return True, "ok"

    def _not_understood(self, _task, _trace, kind):
        self.text, self.text_at = f"<{kind}>", self._now()
        self.done.set()
        return False, kind

    def play(self, audio: bytes, wait: float, press: bool = False) -> None:
        self.chime = self.text = self.text_at = None
        self.done.clear()
        self.mic.ring.clear()
        self.pilot.wake.pause(False)
        self.pilot.wake._last = 0.0
        if press:
            self.pilot._listen(via_wake=False)
        self.t0 = time.monotonic()
        hush = (np.random.default_rng(3).normal(0, 8, CHUNK_BYTES // 2)).astype(np.int16).tobytes()
        i = 0
        total = len(audio) // CHUNK_BYTES
        while True:
            if i >= total and (self.done.is_set() or i * CHUNK_S > total * CHUNK_S + wait):
                break
            chunk = audio[i * CHUNK_BYTES:(i + 1) * CHUNK_BYTES] if i < total else hush
            self.mic.ring.append(chunk)
            for listener in list(self.mic._listeners.values()):
                listener(chunk)
            i += 1
            time.sleep(max(0.0, self.t0 + i * CHUNK_S - time.monotonic()))
        if self.pilot.capture.active:
            self.pilot.capture.abort()
        time.sleep(0.2)


_NUMBERS = {"thirty": "30", "forty": "40", "sixty": "60", "percent": ""}


def words(text: str) -> list[str]:
    out = [_NUMBERS.get(w, w) for w in re.findall(r"[a-z0-9']+", (text or "").lower())]
    return [w for w in out if w and w not in {"uhm", "um", "uh", "so"}]


def kept(said: str, heard: str) -> float:
    want, got = words(said), words(heard)
    return sum(w in got for w in want) / len(want) if want else 1.0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", action="store_true")
    parser.add_argument("-k", default="", help="only cases with this in their name (comma separated)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--recorded", type=int, default=0, help="also N saved recordings, as if the button was pressed")
    args = parser.parse_args()
    cases = [c for c in CASES if not args.k or any(k in c[0] for k in args.k.split(","))]
    cases = cases[:args.limit] if args.limit else cases
    end_s = float(config.load()["end_silence_s"])
    chimes, waits, good = [], [], 0
    results = []
    with Rig() as rig:
        for name, gap, parts, background in cases:
            audio, wake_end, end = build(gap, parts, background)
            rig.play(audio, 11.0 if gap is not None else 2.0)
            said = " ".join(p for p in parts if isinstance(p, str))
            if gap is None:
                ok, why = rig.chime is None and rig.text is None, f"woke up: {rig.text!r}"
            elif not parts:
                ok, why = rig.chime is not None and rig.text in ("<silence>", "<wake_only>"), f"{rig.text!r}"
            else:
                share = kept(said, rig.text or "")
                ok, why = rig.chime is not None and share >= 0.85, f"heard {rig.text!r} ({share:.0%} of the words)"
                if rig.text_at:
                    waits.append(rig.text_at - end - end_s)
            if gap is not None and rig.chime is not None:
                chimes.append(rig.chime - wake_end)
            elif gap is not None:
                why = "wake word not heard; " + why
            good += ok
            results.append(ok)
            if args.v or not ok:
                times = " ".join(f"{k} {v:.2f}s" for k, v in (("chime", rig.chime and rig.chime - wake_end),
                                                               ("text", rig.text_at and rig.text_at - end)) if v is not None)
                print(f"{'ok  ' if ok else 'FAIL'} {name:18} {times:28} {why}", flush=True)
        if args.recorded:
            debug = os.path.join(config.HOME, ".local", "share", "voice-pilot", "debug")
            labels = json.load(open(os.path.join(debug, "wake_labels.json")))
            paths = [p for p in sorted(glob.glob(os.path.join(debug, "*.wav")))
                     if len(words(labels.get(os.path.basename(p), ""))) >= 4]
            random.Random(5).shuffle(paths)
            whole = 0
            for path in paths[:args.recorded]:
                with wave.open(path, "rb") as handle:
                    rig.play(handle.readframes(handle.getnframes()), 9.0, press=True)
                share = kept(labels[os.path.basename(path)], rig.text or "")
                whole += share >= 0.8
                if args.v or share < 0.8:
                    print(f"{'ok  ' if share >= 0.8 else 'LOST'} {os.path.basename(path)} {share:.0%}: "
                          f"{labels[os.path.basename(path)][:80]!r} -> {(rig.text or '')[:80]!r}", flush=True)
            print(f"recordings kept whole: {whole}/{min(args.recorded, len(paths))}")
    print(f"{good}/{len(results)} passed")
    if chimes:
        print(f"wake word to chime: median {statistics.median(chimes):.2f} s, longest {max(chimes):.2f} s")
    if waits:
        print(f"end of speech to text, beyond the {end_s:.1f} s pause: median {statistics.median(waits):.2f} s, longest {max(waits):.2f} s")
    return 0 if good == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
