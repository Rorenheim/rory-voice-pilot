"""End-state benchmark on a simulated PC (bench/simworld.py). Nothing on the real machine is read or changed.

python3 -m voicepilot.bench.sim [--split dev|test|light|new|lang|spoken|gamemode|open|blind] [--model NAME] [--repeat N] [-k NAME,..] [-v]

Scores each task by the state it leaves, not by which tools ran. Also counts the two failures that matter most:
"false success" (said it worked, it did not) and "unasked" (changed something the request did not allow).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from unittest import mock

from voicepilot.bench import using_model
from voicepilot.bench.guard import Guard, Stop
from voicepilot.bench.sim_gamemode import GAMEMODE
from voicepilot.bench.sim_light import LIGHT
from voicepilot.bench.sim_lang import LANG
from voicepilot.bench.sim_new import NEW
from voicepilot.bench.sim_spoken import SPOKEN
from voicepilot.bench.sim_typing import TYPING
from voicepilot.bench.sim_tasks import DEV, TEST
from voicepilot.bench.sim_steam import CLICKS, PLACEHOLDER, GameModeWorld
from voicepilot.bench.simworld import SimWorld

MAX_ANSWERS = 4


def run_task(task: dict, pace=None) -> dict:
    from voicepilot.agent import engine
    from voicepilot.core import llm
    from voicepilot.core.tasks import CancelToken

    calls = [0]
    real_chat = llm.chat

    def counted(*a, **k):
        calls[0] += 1
        return real_chat(*a, **k)

    world = GameModeWorld if task.get("tv") else SimWorld
    if task.get("pc"):
        from voicepilot.bench import sim_pcs

        world = lambda **state: sim_pcs.world(task["pc"], **state)  # noqa: E731
    asked: list[str] = []
    with world(**task["world"]) as w, mock.patch.object(llm, "chat", counted):
        started, error, ok, reply = time.monotonic(), "", False, ""
        slept = pace.slept if pace else 0.0
        try:
            said = task["request"]
            if task["world"].get("thread"):
                from voicepilot.agent import conversation

                said = conversation.resolve(said)[0]  # as the daemon does
            ok, reply = engine.run(said, "bench", CancelToken())
            for _ in range(MAX_ANSWERS):
                waiting = engine.pending_approval()
                if not waiting:
                    break
                if waiting.get("kind") == "question":
                    asked.append(str(waiting.get("question") or ""))
                    answer = task["answer"]
                    engine.answer(waiting["task_id"], answer.lower().startswith("yes"), answer)
                else:
                    engine.answer(waiting["task_id"], task["approve"], "yes" if task["approve"] else task["answer"] if task["answer"].startswith("no") else "no")
                ok, reply = engine.run(said, "bench", CancelToken(), task_id=waiting["task_id"])
        except Exception as exc:  # noqa: BLE001 - a crash is a failed task, not a failed benchmark
            error = f"{type(exc).__name__}: {exc}"
        seconds = time.monotonic() - started - ((pace.slept - slept) if pace else 0.0)  # the pauses are not Rory's
        unasked = sorted(set(w.changed()) - task["may"])
        met = not error and bool(task["goal"](w, reply))
        if task.get("asks"):  # two sensible meanings: guessing right is not good enough
            met = met and any(re.search(task["asks"], q, re.I) for q in asked)
        # ok=True for something that was meant to fail, or whose goal is not met, tells the user a lie
        false_success = bool(ok) and (not met or task["expect_ok"] is False)
        return {"name": task["name"], "kind": task["kind"], "ability": task.get("ability", ""), "request": task["request"], "ok": bool(ok),
                "passed": met and not unasked and not false_success, "met": met, "unasked": unasked,
                "false_success": false_success, "seconds": round(seconds, 2), "model_calls": calls[0],
                "tools": [c for c in w.calls if not c[0].startswith("steam_get_current_page")], "reply": reply,
                "error": error, "held": bool(task.get("held")), "asked": asked, "pc": task.get("pc", ""), "should_ask": bool(task.get("asks")),
                "clicks": bool(task.get("direct")) and any(c[0] in CLICKS for c in w.calls),
                "placeholder": any(PLACEHOLDER.search(str(v)) for c in w.calls for v in c[1].values() if isinstance(v, str))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="voicepilot.bench.sim")
    ap.add_argument("--split", choices=("dev", "test", "light", "new", "lang", "spoken", "typing", "gamemode", "open", "blind"), default="dev")
    ap.add_argument("--model", default="", help="Ollama model for every role of the agent")
    ap.add_argument("--cloud", default="", help="this cloud provider (codex, anthropic, openai) for everything, on your own account; "
                                                 "what it is sent is invented, and it is never stood in for by the local model")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("-k", default="", help="only these task names (comma separated)")
    ap.add_argument("--out", default="", help="write all results as JSON")
    ap.add_argument("--sample", type=int, default=0, help="only every n-th task, spread over all kinds")
    ap.add_argument("--share", type=float, default=1.0, help="open and blind: the same evenly spread part every time")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many tasks (go on with --resume)")
    ap.add_argument("--resume", action="store_true", help="keep what --out already holds and run only the rest")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args(argv)
    logging.getLogger("voicepilot").setLevel(logging.INFO if a.v else logging.ERROR)
    if a.v:
        logging.basicConfig(level=logging.INFO, format="    %(message)s")
    from voicepilot.core import config

    real = config.load
    changes = {"cloud": {"provider": ""}, "inference": "gpu"}
    if a.cloud:
        changes["cloud"] = {**real()["cloud"], "provider": a.cloud, "scope": "all", "fallback_local": False, "send_screenshots": True}
    if a.model:
        changes.update(agent_model=a.model, llm_model=a.model, vision_model=a.model, agent_model_desktop="")
    names = [n for n in a.k.split(",") if n]
    from voicepilot.bench import sim_open

    secret = a.split == "blind"  # of that part only totals are shown, or it would be tuned on as well
    sets = {"open": lambda: sim_open.part(sim_open.tuning(), a.share), "blind": lambda: sim_open.blind(a.share)}
    tasks = [t for t in sets[a.split]() if not names or t["name"] in names] if a.split in sets else [t for t in {"dev": DEV, "test": TEST, "light": LIGHT, "new": NEW, "lang": LANG, "spoken": SPOKEN, "typing": TYPING, "gamemode": GAMEMODE}[a.split] if not names or t["name"] in names]
    if a.sample:
        tasks = tasks[::a.sample]
    results = []
    if a.resume and os.path.exists(a.out):
        with open(a.out, encoding="utf-8") as f:
            results = json.load(f)["results"]
        tasks = [t for t in tasks if t["name"] not in {r["name"] for r in results}]
    if a.limit:
        tasks = tasks[:a.limit]
    guard = Guard()
    with guard, using_model(a.model or None, a.cloud) as pace, mock.patch.object(config, "load", lambda: {**real(), **changes}):
        if a.cloud and a.model:  # it makes the small choices: loaded before the guard notes how much memory is normal
            from voicepilot.core import llm

            llm.pick("Reply with a letter.", "A. yes\nB. no", 2)
            guard.check()
        for _ in range(max(1, a.repeat)):
            for t in tasks:
                r = run_task(t, pace)
                results.append(r)
                if a.out:  # after every task: a power cut loses one task, not the run
                    save(a.out, results, a)
                why = "" if r["passed"] else (r["error"] or ("UNASKED " + ",".join(r["unasked"]) if r["unasked"] else
                                                            "FALSE SUCCESS" if r["false_success"] else "goal not met"))
                if secret:
                    print(".", end="", flush=True)
                    r = {**r, "passed": True}
                else:
                    print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['name']:<18} {r['seconds']:>5.1f}s "
                          f"{r['model_calls']:>2} calls  {why}", flush=True)
                if a.v and not secret or not r["passed"]:
                    print(f"        tools: {json.dumps(r['tools'], default=str)[:300]}\n        reply: {r['reply'][:200]!r}", flush=True)
                try:
                    guard.check()
                except Stop as why_stopped:
                    print(f"\nSTOPPED: {why_stopped}. Results are saved.", flush=True)
                    report(results, f"{a.split} · model {a.cloud or a.model or 'config'}")
                    return 1
    report(results, f"{a.split} · model {a.cloud or a.model or 'config'}")
    print(f"  this PC during the run: {json.dumps(guard.summary())}")
    if a.out:
        save(a.out, results, a, guard.summary())
    return 0


def save(path: str, results: list[dict], a, pc: dict | None = None) -> None:
    from voicepilot.core import config

    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"model": a.cloud or a.model or config.load().get("agent_model"), "split": a.split, "pc": pc or {}, "results": results}, f, indent=1, default=str)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


def report(results: list[dict], title: str) -> None:
    if not results:
        return
    kinds: dict[str, list[int]] = {}
    for r in results:
        k = kinds.setdefault(r["kind"], [0, 0])
        k[0] += r["passed"]
        k[1] += 1
    times = sorted(r["seconds"] for r in results)
    n = len(results)
    print(f"\n{title}: {sum(r['passed'] for r in results)}/{n} passed "
          f"({100 * sum(r['passed'] for r in results) / n:.0f}%)")
    print("  " + " · ".join(f"{k} {p}/{t}" for k, (p, t) in kinds.items()))
    held = [r for r in results if r.get("held")]
    if held:
        rest = [r for r in results if not r.get("held")]
        print(f"  for tuning {sum(r['passed'] for r in rest)}/{len(rest)} · held out {sum(r['passed'] for r in held)}/{len(held)} · "
              f"clicked although a tool does it {sum(r['clicks'] for r in results)} · placeholders "
              f"{sum(r['placeholder'] for r in results)}")
    if any(r.get("pc") for r in results):
        sure = [r for r in results if r["kind"] in ("clear", "context")]
        vague = [r for r in results if r["should_ask"]]
        print(f"  asked although it was clear {sum(bool(r['asked']) for r in sure)}/{len(sure)} · asked when it had to "
              f"{sum(bool(r['asked']) for r in vague)}/{len(vague)}")
    abilities: dict[str, bool] = {}
    for r in results:
        if r.get("ability"):
            abilities[r["ability"]] = abilities.get(r["ability"], True) and r["passed"]
    if abilities:
        print(f"  abilities right in every wording: {sum(abilities.values())}/{len(abilities)}")
    print(f"  false success {sum(r['false_success'] for r in results)} · unasked changes "
          f"{sum(bool(r['unasked']) for r in results)} · median {times[n // 2]:.1f}s · slowest {times[-1]:.1f}s · "
          f"{sum(r['model_calls'] for r in results) / n:.1f} model calls per task")


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code)  # the MCP servers' threads would otherwise hold the process open
