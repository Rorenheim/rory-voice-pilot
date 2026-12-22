"""Build Rory's training set from the seeds: paraphrase, label with a teacher model in dry runs, keep passes.

    python3 -m voicepilot.train.build [--paraphrases 4] [--teacher MODEL] [--paraphraser MODEL] [-k NAME]

1. Each seed is reworded by a local model (default qwen3.8:27b); a rewording is kept only if it still
   contains the seed's names and values (`keep`). Rewordings are cached.
2. Every wording runs through the benchmark harness (real reads, recorded writes, fake PipeWire) on the
   teacher model with RORY_RECORD on. Only runs that pass the seed's checks become training rows: one row
   per model call (planner, executor turns, replans, goal checks), with the exact prompt Rory sent.
3. Personal data is removed: home path, user name, Steam friend names.
4. Seeds are split 80/20 by name (no wording of an eval seed is trained on). The benchmarks are never used.

Output in ~/.local/share/voice-pilot/train/: train.jsonl, eval.jsonl, stats.json. Rows are
{"messages": [...], "tools": [...] | null} in the OpenAI chat format that TRL/Unsloth apply chat templates to.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.request

DATA = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "voice-pilot", "train")
PARAPHRASE_PROMPT = """Rewrite this request to a voice assistant for a gaming PC in {n} different ways a person
might say it out loud: casual, short, polite, with filler words, as a question. Keep the meaning and keep these
exact words: {keep}. Do not add new requests. Return JSON {{"paraphrases": [...]}}.
Request: {request}"""


# ---- paraphrases
def _ollama(model: str, prompt: str, schema: dict) -> dict:
    from voicepilot.bench import make_room
    from voicepilot.core import config

    body = {"model": model, "stream": False, "think": False, "format": schema, "keep_alive": "2m",
            "options": {"temperature": 0.8, "num_predict": 600},
            "messages": [{"role": "user", "content": prompt}]}
    url = config.load()["ollama_url"].rstrip("/") + "/api/chat"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    make_room(model)
    with urllib.request.urlopen(req, timeout=300) as res:
        content = (json.load(res).get("message") or {}).get("content") or "{}"
    try:
        return json.loads(content)
    except ValueError:
        return {}


def _keeps(text: str, keep: list[str]) -> bool:
    low = text.lower()
    return all(k.lower() in low for k in keep)


def paraphrases(seed: dict, n: int, model: str, cache: dict) -> list[str]:
    key = f"{seed['name']}|{seed['request']}|{n}"
    if key not in cache:
        schema = {"type": "object", "properties": {"paraphrases": {"type": "array", "items": {"type": "string"}}},
                  "required": ["paraphrases"]}
        out = _ollama(model, PARAPHRASE_PROMPT.format(n=n, keep=seed["keep"] or "(none)", request=seed["request"]),
                      schema)
        cache[key] = [str(p).strip() for p in out.get("paraphrases") or [] if str(p).strip()]
    good = [p for p in cache[key] if _keeps(p, seed["keep"]) and len(p) < 220
            and p.strip().lower() != seed["request"].lower()]
    return list(dict.fromkeys(good))[:n]


# ---- redaction
def _redactor():
    home = os.path.expanduser("~")
    user = getpass.getuser()
    names: list[str] = []
    try:
        from voicepilot.agent import tools

        tools.load()
        t = tools.TOOLS.get("steam_list_friends")
        friends = (t.run() if t else {}) or {}
        for f in friends.get("friends") or friends.get("online") or []:
            name = f.get("name") if isinstance(f, dict) else str(f)
            if name and len(name) > 2:
                names.append(name)
    except Exception:  # noqa: BLE001 - redaction of friend names is best effort; paths and user always go
        pass
    pairs = [(home, "/home/user"), (user, "user")] + [(n, f"Friend{i + 1}") for i, n in enumerate(names)]

    def redact(text: str) -> str:
        for old, new in pairs:
            text = re.sub(re.escape(old), new, text, flags=re.I) if len(old) > 2 else text
        return text
    return redact


# ---- labelling
def _rows_from(record_file: str, redact) -> list[dict]:
    rows = []
    if not os.path.exists(record_file):
        return rows
    with open(record_file, encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            answer = rec["answer"]
            if answer.get("tool_calls"):
                reply = {"role": "assistant", "content": answer.get("content") or "",
                         "tool_calls": [{"type": "function", "function": {
                             "name": (c.get("function") or c).get("name"),
                             "arguments": (c.get("function") or c).get("arguments") or {}}}
                             for c in answer["tool_calls"]]}
            else:
                reply = {"role": "assistant", "content": answer.get("content") or ""}
            row = {"messages": rec["messages"] + [reply], "tools": rec.get("tools"),
                   "format": json.dumps(rec["format"]) if rec.get("format") else ""}
            rows.append(json.loads(redact(json.dumps(row, ensure_ascii=False))))
    return rows


def label(seed: dict, request: str, teacher: str | None) -> tuple[bool, list[dict], str]:
    from voicepilot.bench import audio, steam, using_model

    fd, record_file = tempfile.mkstemp(prefix="rory-record-", suffix=".jsonl")
    os.close(fd)
    os.environ["RORY_RECORD"] = record_file
    try:
        with using_model(teacher):
            sc = dict(seed, request=request)
            result = (audio if seed["harness"] == "audio" else steam).run_scenario(sc)
        return result["passed"], _rows_from(record_file, _REDACT), result.get("why") or ""
    finally:
        os.environ.pop("RORY_RECORD", None)
        os.unlink(record_file)


_REDACT = lambda text: text  # noqa: E731 - replaced in main()


def _split(name: str) -> str:
    return "eval" if int(hashlib.sha1(name.encode()).hexdigest(), 16) % 5 == 0 else "train"


def main(argv=None) -> int:
    global _REDACT
    from voicepilot.train import seeds as seed_list

    ap = argparse.ArgumentParser(description="Build Rory's training set")
    ap.add_argument("--paraphrases", type=int, default=4)
    ap.add_argument("--paraphraser", default="qwen3.8:27b")
    ap.add_argument("--teacher", default=None, help="agent model for labelling (default: the configured one)")
    ap.add_argument("-k", help="only seeds whose name contains this")
    args = ap.parse_args(argv)
    os.makedirs(DATA, exist_ok=True)
    cache_file = os.path.join(DATA, "paraphrases.json")
    cache = json.load(open(cache_file)) if os.path.exists(cache_file) else {}
    _REDACT = _redactor()
    wanted = [k for k in (args.k or "").split(",") if k]
    chosen = [s for s in seed_list.all_seeds() if not wanted or any(k in s["name"] for k in wanted)]
    out = {"train": [], "eval": []}
    stats = {"seeds": len(chosen), "wordings": 0, "passed": 0, "failed": [], "started": time.time()}
    for seed in chosen:
        wordings = [seed["request"]] + paraphrases(seed, args.paraphrases, args.paraphraser, cache)
        json.dump(cache, open(cache_file, "w"), indent=1)
        for request in wordings:
            stats["wordings"] += 1
            ok, rows, why = label(seed, request, args.teacher)
            print(f"{'KEEP' if ok else 'DROP'}  {seed['name']:<26} {len(rows):>2} rows  {request[:70]}"
                  + (f"  ({why[:60]})" if not ok else ""), flush=True)
            if ok:
                stats["passed"] += 1
                out[_split(seed["name"])].extend(rows)
            else:
                stats["failed"].append({"seed": seed["name"], "request": request, "why": why})
    for part, rows in out.items():
        with open(os.path.join(DATA, f"{part}.jsonl"), "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    stats.update(train_rows=len(out["train"]), eval_rows=len(out["eval"]), seconds=round(time.time() - stats["started"]))
    json.dump(stats, open(os.path.join(DATA, "stats.json"), "w"), indent=1)
    print(f"\n{stats['passed']}/{stats['wordings']} runs kept · {stats['train_rows']} train rows · "
          f"{stats['eval_rows']} eval rows · {DATA}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
