"""Words the blind part of the OPEN set, so that nobody who tunes Rory has written or read it.

python3 -m voicepilot.bench.open_blind [--writer qwen3.8:27b] [--judge qwen3.5:9b]

One local model writes each request from what is meant, in the voice of a random kind of speaker; another one reads the
request without knowing the wish and says what it means; a third question decides whether that fits. Up to four tries.
The result goes to the user's data folder, not into the repository, and only counts are printed.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re

from voicepilot.bench import sim_open, using_model
from voicepilot.bench.sim_pcs import PCS

VOICES = ["half asleep on the couch, mumbling, with filler words", "in the middle of a game, short and hectic", "a parent who doesn't know technical words",
          "a teenager using slang", "someone polite who takes too long to get to the point", "a person who starts a sentence, stops and starts again",
          "somebody annoyed", "a non-native speaker with simple words", "a chatty person who mentions why they want it", "very few words, almost a command"]
HOW = {"clear": "It must be clear what is wanted. Keep every name and number.", "context": "Speak as if the listener sees the same screen: use words like it, this, that, here.",
       "vague": "Don't name the solution or any setting. Complain, hint or describe how it feels.",
       "unclear": "Leave out exactly what the wish says is not said. Don't add a detail that would settle it.",
       "app": "The app is open in front of the speaker. Use your own words, not the app's. Keep names and numbers.", "no": "Say it as an ordinary request or remark."}
WRITE = """You write what people say out loud to the voice assistant of their gaming PC, exactly as a speech recognizer would write it down.
English, one utterance, at most 25 words, mostly lower case. No quotes, no explanations, no name for the assistant."""


def ask(model: str, system: str, user: str, schema: dict, temperature: float) -> dict:
    import urllib.request

    body = {"model": model, "stream": False, "think": False, "format": schema, "options": {"temperature": temperature, "num_predict": 300, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "keep_alive": "3m"}
    request = urllib.request.Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=240) as response:
        try:
            return json.loads(json.load(response)["message"]["content"])
        except ValueError:
            return {}


def unload(model: str) -> None:
    """Both models at once fill a 24 GB card and take the desktop down with them: one leaves before the other comes."""
    import time
    import urllib.request

    def call(path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body else None
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:11434/api/{path}", data, {"Content-Type": "application/json"}), timeout=60) as r:
            return json.load(r)

    call("generate", {"model": model, "keep_alive": 0})
    for _ in range(60):
        if model not in [m.get("name") for m in call("ps").get("models") or []]:
            return
        time.sleep(0.5)
    raise SystemExit(f"{model} doesn't leave the GPU: stopped before loading a second model")


def situation(slot: dict) -> str:
    card, pc = slot["card"], PCS[slot["pc"]]
    state = card["world"](sim_open.sim_pcs.roles(slot["pc"], slot["n"]))
    seen = [f"a {'desktop PC' if pc['session'] == 'desktop' else 'TV with Steam'}"]
    if state.get("running"):
        seen.append(f"the game {state['running']} is running")
    if state.get("thread"):
        said, _tool, _args, reply = state["thread"][-1]
        seen.append(f'just before, the user said "{said}" and the assistant answered "{reply}"')
    if card["app"]:
        seen.append("some app fills the screen")
    return "; ".join(seen)


def ok_words(text: str, slot: dict) -> bool:
    text = text.strip()
    if not 2 <= len(text) <= 170 or re.search(r"[{}\[\]<>]|assistant|rory", text, re.I):
        return False
    must = [w for w in re.findall(r"\d+", slot["means"])] if slot["card"]["kind"] in ("clear", "app") else []
    digits = {"20": "twenty", "30": "thirty", "35": "thirty", "40": "forty", "60": "sixty", "45": "forty"}
    return all(n in text or digits.get(n, "\0") in text.lower() for n in must)


def main() -> int:
    ap = argparse.ArgumentParser(prog="voicepilot.bench.open_blind")
    ap.add_argument("--writer", default="qwen3.8:27b")
    ap.add_argument("--judge", default="qwen3.5:9b")
    ap.add_argument("--batch", type=int, default=50)
    a = ap.parse_args()
    path, words, tries = sim_open.BLIND_FILE, {}, {}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            words = json.load(f)
    slots, dice = [s for s in sim_open.blind_slots() if s["slot"] not in words], random.Random(20261222)
    line = {"type": "object", "properties": {"said": {"type": "string"}}, "required": ["said"]}
    fit = {"type": "object", "properties": {"fits": {"type": "boolean"}}, "required": ["fits"]}
    with using_model(None) as pace:
        while slots:
            batch, drafts = slots[:a.batch], {}
            for s in batch:  # the writer's turn for the whole batch, then the judge's: the models swap rarely
                pace.wait() if hasattr(pace, "wait") else None
                out = ask(a.writer, WRITE, f"Speaker: {dice.choice(VOICES)}.\nSituation: {situation(s)}.\nThe wish: {s['means']}.\n{HOW[s['card']['kind']]}", line, 0.9)
                drafts[s["slot"]] = str(out.get("said") or "").strip().strip('"')
            unload(a.writer)
            for s in batch:
                text = drafts[s["slot"]]
                tries[s["slot"]] = tries.get(s["slot"], 0) + 1
                good = ok_words(text, s) and ask(a.judge, "You check test data for a voice assistant. Answer with JSON.", f"Situation: {situation(s)}.\nSomeone says: \"{text}\"\n"
                                                 f"Could a sensible listener take this to mean: {s['means']}? Hints and complaints count. It must not ask for something else.", fit, 0).get("fits")
                if good:
                    words[s["slot"]] = text
                elif tries[s["slot"]] >= 4:
                    print(f"\n{s['slot']}: no wording found, using the wish itself")
                    words[s["slot"]] = s["means"]
            unload(a.judge)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(words, f, indent=1)
            slots = [s for s in slots if s["slot"] not in words]
            print(f"{len(words)}/200 worded", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
