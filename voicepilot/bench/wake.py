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
    args = parser.parse_args()
    import vosk

    vosk.SetLogLevel(-1)
    model = vosk.Model(config.load()["vosk_model"])
    paths = sorted(glob.glob(os.path.join(DEBUG, "*.wav")))
    labels = _labels(paths)
    stats = {"pos": 0, "neg": 0, "s1_hit_pos": 0, "s1_hit_neg": 0, "caught": 0, "false": 0}
    after = int(0.6 * RATE) * 2
    window = int(wake.CONFIRM_S * RATE) * 2
    for path in paths:
        name = os.path.basename(path)
        heard = labels.get(name, "")
        positive = bool(wake.STRIP.match(heard) or wake.CONFIRM.match(heard) or LABEL_WAKE.match(heard))
        stats["pos" if positive else "neg"] += 1
        audio = _audio(path)
        hit = stage1(model, audio)
        accepted, check = False, ""
        if hit is not None:
            stats["s1_hit_pos" if positive else "s1_hit_neg"] += 1
            end = min(len(audio), hit + after)
            accepted, check = wake.confirm(audio[max(0, end - window):end])
        if positive and accepted:
            stats["caught"] += 1
        if not positive and accepted:
            stats["false"] += 1
        if args.v and positive != accepted:
            kind = "MISS " if positive else "FALSE"
            print(f"{kind} {name}  label={heard[:60]!r}  vosk={'hit' if hit is not None else '-'}  check={check[:50]!r}")
    pos, neg = stats["pos"] or 1, stats["neg"] or 1
    print(f"clips {stats['pos'] + stats['neg']}: {stats['pos']} with the wake phrase, {stats['neg']} without")
    print(f"stage 1 (Vosk): fires on {stats['s1_hit_pos']}/{stats['pos']} positives, "
          f"{stats['s1_hit_neg']}/{stats['neg']} negatives")
    print(f"both stages: caught {stats['caught']}/{stats['pos']} ({100 * stats['caught'] / pos:.0f}%), "
          f"false wakes {stats['false']}/{stats['neg']} ({100 * stats['false'] / neg:.1f}%)")


if __name__ == "__main__":
    main()
