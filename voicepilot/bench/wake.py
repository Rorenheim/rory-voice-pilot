"""Wake word benchmark: replay saved debug clips through both wake stages.

Each clip is labelled by Whisper on the whole clip: a positive starts with the wake phrase,
everything else is ordinary speech that must not wake Rory.

    python3 -m voicepilot.bench.wake [-v]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import wave

from voicepilot.core import config
from voicepilot.voice import stt, wake
from voicepilot.voice.mic import CHUNK_BYTES, RATE

DEBUG = os.path.join(config.HOME, ".local", "share", "voice-pilot", "debug")
LABELS = os.path.join(DEBUG, "wake_labels.json")  # cache: Whisper on the full clip is slow
# Whisper's other spellings of "Hey Rory" in the first words of a full clip: "This, Heroary.",
# "E Rory.", "Hey Roly", "Errory," (labels only; the live check is wake.CONFIRM).
LABEL_WAKE = re.compile(r"^\W*(?:\w+[\s,.]+)?(?:h?e?r+o?a?r+(?:y|i)|e\s+rory|(?:hey|hi)\s+ro[lr]y)\b", re.I)


def _audio(path: str) -> bytes:
    with wave.open(path, "rb") as handle:
        return handle.readframes(handle.getnframes())


def _labels(paths: list[str]) -> dict[str, str]:
    try:
        cached = json.load(open(LABELS))
    except (OSError, ValueError):
        cached = {}
    for path in paths:
        name = os.path.basename(path)
        if name not in cached:
            cached[name] = stt.transcribe(path)
    with open(LABELS, "w") as out:
        json.dump(cached, out, indent=0)
    return cached


def stage1(model, audio: bytes) -> int | None:
    """Byte offset where Vosk fires, or None."""
    import vosk

    rec = vosk.KaldiRecognizer(model, RATE, json.dumps(wake.WAKE_PHRASES + ["[unk]"]))
    for start in range(0, len(audio), CHUNK_BYTES):
        chunk = audio[start:start + CHUNK_BYTES]
        final = rec.AcceptWaveform(chunk)
        text = json.loads(rec.Result() if final else rec.PartialResult()).get("text" if final else "partial", "")
        if wake.heard_wake(text):
            return start + len(chunk)
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", action="store_true", help="print every mistake")
    parser.add_argument("--after", default=str(wake.SETTLE_S),
                        help="seconds between Vosk's hit and Whisper's look; several, separated by commas, share stage 1")
    args = parser.parse_args()
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model(config.load()["vosk_model"])
    paths = sorted(glob.glob(os.path.join(DEBUG, "*.wav")))
    labels = _labels(paths)
    clips = []
    for path in paths:
        heard = labels.get(os.path.basename(path), "")
        positive = bool(wake.STRIP.match(heard) or wake.CONFIRM.match(heard) or LABEL_WAKE.match(heard))
        audio = _audio(path)
        clips.append((os.path.basename(path), heard, positive, audio, stage1(model, audio)))
    pos = [c for c in clips if c[2]]
    neg = [c for c in clips if not c[2]]
    print(f"clips {len(clips)}: {len(pos)} with the wake phrase, {len(neg)} without")
    print(f"stage 1 (Vosk): fires on {sum(c[4] is not None for c in pos)}/{len(pos)} positives, "
          f"{sum(c[4] is not None for c in neg)}/{len(neg)} negatives")
    window = int(wake.CONFIRM_S * RATE) * 2
    for seconds in (float(v) for v in args.after.split(",")):
        caught = false = 0
        for name, heard, positive, audio, hit in clips:
            accepted, check = False, ""
            if hit is not None:
                end = min(len(audio), hit + int(seconds * RATE) * 2)
                accepted, check = wake.confirm(audio[max(0, end - window):end])
            caught += positive and accepted
            false += not positive and accepted
            if args.v and positive != accepted:
                print(f"{'MISS ' if positive else 'FALSE'} {name}  label={heard[:60]!r}  "
                      f"vosk={'hit' if hit is not None else '-'}  check={check[:50]!r}")
        print(f"both stages, {seconds:.2f} s later: caught {caught}/{len(pos)} ({100 * caught / max(1, len(pos)):.0f}%), "
              f"false wakes {false}/{len(neg)} ({100 * false / max(1, len(neg)):.1f}%)", flush=True)


if __name__ == "__main__":
    main()
