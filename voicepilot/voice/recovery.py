"""Was a capture heard and understood well enough to act on?

classify() sorts every transcript before routing:
  silence    nothing usable was said (empty, or whisper says it was mostly no speech)
  wake_only  only the wake phrase, greetings or filler: the user is waiting to be heard
  unclear    whisper hallucinated or barely understood it (a phrase looping, very low confidence)
  ok         a command to act on
Nothing here knows any command: it judges the audio and the transcript's shape, never its meaning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from voicepilot.voice import wake

# Words that carry no request on their own.
_FILLER = {"um", "uh", "uhm", "hmm", "mm", "erm", "ah", "oh", "okay", "ok", "so", "yes", "yeah", "yep",
           "hey", "hi", "hello", "please", "well", "right", "alright", "thanks", "thank", "you", "bye",
           "rory", "rori", "and", "the", "a"}
# Whisper's well-known inventions on silence or noise (whole transcript only).
_HALLUCINATED = re.compile(r"^\W*(thank you( (so much|for watching))?|thanks for watching|you|bye|"
                           r"please subscribe|\[?(music|silence|blank_audio|noise)\]?)\W*$", re.I)

MIN_LOGPROB = -1.15     # mean token log-probability below this: whisper was guessing
NO_SPEECH = 0.6         # whisper's own no-speech probability above this: treat as silence

UNSURE_LOGPROB = -0.75  # below this the small model often got a word wrong: worth a second opinion

MESSAGES = {
    "silence": ("Sorry, I didn't catch that. Could you repeat?",
                "I still didn't hear anything. Could you say it again, a bit closer to the mic?"),
    "unclear": ("Sorry, could you say that again?",
                "I still didn't get that. Could you try saying it a bit differently?"),
    "answer": ("Sorry, was that a yes or a no?", "I still didn't get that. Yes or no?"),
    "wake_only": ("Yes?", "I'm listening. What should I do?"),
}
MAX_RETRIES = 2


@dataclass
class Verdict:
    kind: str
    text: str
    reason: str = ""


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def strip_all_wake(text: str) -> str:
    """Remove every leading wake phrase ("Hey Rory, hey Rory, open X" -> "open X")."""
    out = text or ""
    for _ in range(6):
        nxt = wake.strip_wake(out)
        if nxt == out:
            break
        out = nxt
    return out.strip(" ,.!?;:-")


MEANT = """A voice assistant controls a gaming PC on a TV. After each command its microphone stays open for a few seconds and also hears the
TV, videos, games and people talking to each other. Sort what was heard:
command = tells or asks the assistant something it can do or look up on the PC: apps, games, pages, clicks, typing, sound, picture, \
friends, time; also short corrections like "a bit more", "no, the other one", "back to fifty"
talk = anything else: film or game dialogue, a video's presenter, people talking to each other about their day, food, family or what they see"""
_CALLED = re.compile(r"^\W*(?:(?:hey|hi|ok|okay)\W+)?ror(?:y|i|ie)\b", re.I)


def meant_for_rory(raw: str, quality: dict | None = None) -> bool:
    """Whether words said right after a command, without the wake word, are the next command. When in doubt they are
    not: "Hey Rory" always works, a command nobody gave does harm. (Telling the model what was said before made it
    worse: then nothing sounded like a command to it.)"""
    from voicepilot.core import llm

    if _CALLED.match(raw or ""):
        return True
    verdict = classify(raw, False, quality or {})
    if verdict.kind != "ok":
        return False
    if is_stop(verdict.text):
        return True
    try:
        said = llm.json_call([{"role": "system", "content": MEANT}, {"role": "user", "content": f'Heard: "{verdict.text[:300]}"'}],
                             {"type": "object", "properties": {"kind": {"type": "string", "enum": ["command", "talk"]}},
                              "required": ["kind"], "additionalProperties": False}, num_predict=12, role="small")
    except Exception:  # noqa: BLE001 - without the model nothing is assumed
        return False
    return said.get("kind") == "command"


def looping(text: str) -> bool:
    """A phrase repeated back to back three or more times that fills most of the transcript."""
    words = _words(text)
    if len(words) < 6:
        return False
    for n in range(1, min(10, len(words) // 3) + 1):
        best = run = 1
        for i in range(n, len(words) - n + 1, n):
            if words[i:i + n] == words[i - n:i]:
                run += 1
                best = max(best, run)
            else:
                run = 1
        if best >= 3 and best * n >= 0.5 * len(words):
            return True
    return False


def fold_loops(text: str) -> str:
    """Collapse a phrase repeated back to back into one copy, and drop a cut-off copy at the end:
    "open X. open X. open X. open" -> "open X."  Works on any words; punctuation is kept."""
    tokens = re.findall(r"\S+", text or "")
    keys = [re.sub(r"[^a-z0-9']", "", t.lower()) for t in tokens]
    out_t: list[str] = []
    out_k: list[str] = []
    i = 0
    while i < len(tokens):
        folded = False
        for n in range(min(12, len(out_k)), 0, -1):  # longest unit first
            if keys[i:i + n] == out_k[-n:] and len(keys[i:i + n]) == n:
                i += n
                folded = True
                break
        if folded:
            continue
        out_t.append(tokens[i])
        out_k.append(keys[i])
        i += 1
    # a cut-off copy at the end ("... the browser. Clos"): the tail starts the phrase before it again
    for k in range(min(8, len(out_k) // 2), 0, -1):
        tail = out_k[-k:]
        for start in range(max(0, len(out_k) - k - 12), len(out_k) - 2 * k + 1):
            ahead = out_k[start:start + k]
            if ahead[:-1] == tail[:-1] and tail[-1] and ahead[-1].startswith(tail[-1]):
                out_t, out_k = out_t[:-k], out_k[:-k]
                break
        else:
            continue
        break
    return " ".join(out_t)


_ANSWER = re.compile(r"\b(yes|yeah|yep|ok|okay|right|alright|please)\b", re.I)


def classify(text: str, via_wake: bool, quality: dict | None = None, answering: bool = False) -> Verdict:
    """text = whisper's cleaned transcript (repeated sentences already folded by stt.dedupe);
    quality = stt.last_quality (whisper's confidence and its raw output)."""
    quality = quality or {}
    text = (text or "").strip()
    raw = str(quality.get("raw") or text).strip()
    if not text or _HALLUCINATED.match(text):
        return Verdict("silence", "", "empty" if not text else "whisper filler")
    if float(quality.get("no_speech_prob") or 0) > NO_SPEECH and len(_words(text)) <= 4:
        return Verdict("silence", "", "no speech")
    looped = looping(raw) or looping(text)
    if looped:
        text = fold_loops(raw if looping(raw) else text)
    body = strip_all_wake(text) if via_wake else wake.STRIP.sub("", text, count=1).strip()
    content = [w for w in _words(body) if w not in _FILLER]
    if not content and answering and _ANSWER.search(body):
        return Verdict("ok", body, "answer")  # "yes" and "okay" are only filler while nothing was asked
    if not content:
        return Verdict("wake_only" if via_wake or wake.STRIP.search(text) else "silence", "", "only wake words")
    logprob = quality.get("avg_logprob")
    if logprob is not None and float(logprob) < MIN_LOGPROB:
        return Verdict("unclear", body, f"low confidence {float(logprob):.2f}")
    if looped and len(content) <= 1:
        return Verdict("unclear", body, "repetition loop")  # one word looping is noise, not a request
    return Verdict("ok", body, "folded a repetition loop" if looped else "")


def unsure(verdict: Verdict, quality: dict | None) -> bool:
    """Worth asking the large model: something was said, but it was barely understood."""
    if verdict.kind == "unclear":
        return True
    logprob = (quality or {}).get("avg_logprob")
    return verdict.kind == "ok" and logprob is not None and float(logprob) < UNSURE_LOGPROB


def message(kind: str, attempt: int) -> str:
    options = MESSAGES.get(kind) or MESSAGES["unclear"]
    return options[min(attempt, len(options) - 1)]


_STOP_WORDS = {"stop", "enough", "cancel", "abort", "halt"}
_STOP_OK = _STOP_WORDS | {"it", "that", "that's", "thats", "is", "now", "please", "right", "ok", "okay", "hey",
                          "rory", "rori", "just", "all", "never", "mind", "nevermind", "forget", "wait", "no"}


def is_stop(text: str) -> bool:
    """The whole utterance only asks Rory to stop ("stop it", "enough, stop", "never mind").
    A safety guard: it cancels, and never becomes an action such as closing a game."""
    words = _words(text)
    if not words or len(words) > 8 or any(w not in _STOP_OK for w in words):
        return False
    joined = " ".join(words)
    return bool(_STOP_WORDS & set(words)) or "never mind" in joined or "nevermind" in joined
