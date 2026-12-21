"""Held-out check: replay each eval row's exact prompt on a model and compare with the teacher's answer.

    python3 -m voicepilot.train.evaluate --model rory-agent [--limit 200]

For rows where the teacher called a tool: tool name match, and argument match (same keys, same values
after lower-casing). For JSON rows (plans, goal checks): the answer parses and has the same keys.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from voicepilot.train.build import DATA


def _norm(value):
    if isinstance(value, str):
        return value.strip().lower()
    if isinstance(value, dict):
        return {k: _norm(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_norm(v) for v in value]
    return value


def main(argv=None) -> int:
    from voicepilot.agent import model
    from voicepilot.bench import using_model

    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    path = os.path.join(DATA, "eval.jsonl")
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    if args.limit:
        rows = rows[:args.limit]
    tool_rows = name_ok = args_ok = json_rows = json_ok = 0
    with using_model(args.model):
        for row in rows:
            want = row["messages"][-1]
            prompt = row["messages"][:-1]
            schema = json.loads(row["format"]) if row.get("format") else None
            got = model.chat(prompt, tools=row.get("tools"), schema=schema)
            if want.get("tool_calls"):
                tool_rows += 1
                w = want["tool_calls"][0]["function"]
                g = got["tool_calls"][0] if got["tool_calls"] else {}
                if g.get("name") == w.get("name"):
                    name_ok += 1
                    if _norm(g.get("arguments") or {}) == _norm(w.get("arguments") or {}):
                        args_ok += 1
            else:
                json_rows += 1
                try:
                    expected = json.loads(want.get("content") or "")
                    answer = json.loads(got["content"] or "")
                    json_ok += int(isinstance(answer, dict) and set(answer) == set(expected))
                except ValueError:
                    pass
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "-"  # noqa: E731
    print(f"{args.model}: tool name {pct(name_ok, tool_rows)} · tool args {pct(args_ok, tool_rows)} "
          f"({tool_rows} tool rows) · JSON shape {pct(json_ok, json_rows)} ({json_rows} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
