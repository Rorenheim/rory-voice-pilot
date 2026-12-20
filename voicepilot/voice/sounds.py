"""Short chimes: rising when listening starts, falling when it stops, low buzz on error."""

import array
import math
import os
import subprocess
import wave

from voicepilot.core import config

_RATE = 48000
_TONES = {
    "start": [(660, 0.07), (990, 0.09)],
    "stop": [(990, 0.07), (660, 0.09)],
    "error": [(220, 0.18)],
}


def _path(name: str) -> str:
    return os.path.join(config.RUNTIME_DIR, f"voice-pilot-{name}.wav")


def _write(name: str) -> None:
    samples = array.array("h")
    for freq, seconds in _TONES[name]:
        count = int(_RATE * seconds)
        for i in range(count):
            fade = min(1.0, i / 300, (count - i) / 300)  # no clicks at the edges
            samples.append(int(9000 * fade * math.sin(2 * math.pi * freq * i / _RATE)))
    with wave.open(_path(name), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(_RATE)
        out.writeframes(samples.tobytes())


def play(name: str) -> None:
    if not config.load()["sound_cues"]:
        return
    path = _path(name)
    try:
        if not os.path.exists(path):
            _write(name)
        subprocess.Popen(["pw-play", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
