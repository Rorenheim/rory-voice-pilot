"""Testing without the microphone.

  python -m voicepilot.cli route "open baldurs gate"    # which skill and fields, runs nothing
  python -m voicepilot.cli say "open baldurs gate"      # route and run, in this process
  python -m voicepilot.cli stt file.wav                 # speech to text only
  python -m voicepilot.cli api status                   # call the running service
  python -m voicepilot.cli requests [N]                 # last N requests from the request log
  python -m voicepilot.cli tools                        # list tools
  python -m voicepilot.cli tools game_guide Cuphead     # run one tool
  python -m voicepilot.cli doctor                       # what works on this PC and what doesn't
  python -m voicepilot.cli tools                        # every tool and its permission, as docs/tools.md
  python -m voicepilot.cli models                       # the model of each role; also:
  python -m voicepilot.cli models set ROLE NAME         # e.g. models set agent_model qwen3.5:9b
  python -m voicepilot.cli models recommend             # use the models recommended for this PC
  python -m voicepilot.cli cloud status                 # cloud agent: provider, key, sign-in
  python -m voicepilot.cli cloud use anthropic [MODEL]  # or openai, codex, local
  python -m voicepilot.cli cloud key anthropic          # save an API key (asked, not echoed); or openai
  python -m voicepilot.cli cloud set base_url https://...  # another server; also scope, send_screenshots,
                                                       # monthly_limit_usd, fallback_local
  python -m voicepilot.cli cloud login                  # sign in to Codex with a ChatGPT plan
  python -m voicepilot.cli cloud logout PROVIDER        # forget a key / sign Codex out
  python -m voicepilot.cli cloud test                   # one tool turn and one JSON call, with timings
"""

import json
import logging
import sys
import time
import urllib.request

from voicepilot.core import config


def _api(method: str, params: dict) -> dict:
    with open(config.STATE_FILE, "r", encoding="utf-8") as handle:
        state = json.load(handle)
    request = urllib.request.Request(
        f"http://127.0.0.1:{state['port']}/api/{method}",
        data=json.dumps(params).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-VP-Token": state["token"]},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read())


def _requests(count: int) -> int:
    from voicepilot.core import requests

    rows = requests.recent(count)["items"]
    if not rows:
        print("No requests logged yet.")
        return 1
    for n, item in enumerate(reversed(rows), 1):
        full = requests.get(item["id"]) or {}
        print(f"#{n} {item['time']} via {item['source']} ({item.get('total_s')} s)")
        if "stt_raw" in full:
            print(f"   whisper ({full.get('stt_model')}, {full.get('stt_s')} s): {full['stt_raw']!r}")
        print(f"   command: {item['text']!r}")
        intent = full.get("intent") or {}
        print(f"   route:   {item.get('route') or '?'} -> {item['skill']}  "
              + " ".join(f"{k}={v!r}" for k, v in intent.items() if v and k != "action"))
        for step in full.get("thread") or []:
            print(f"      {step['t']:6.2f}s {step['stage']:<12} {step.get('detail') or ''}")
        print(f"   result:  {'OK' if item['ok'] else 'FAILED'} - {item['result']}")
        if full.get("wav"):
            print(f"   audio:   {full['wav']}")
    return 0


def _cloud(args: list[str]) -> int:
    from voicepilot import cloud
    from voicepilot.cloud import codex, keys

    sub = args[0] if args else "status"
    if sub == "status":
        print(cloud.describe(cloud.status()))
    elif sub == "use" and len(args) >= 2:
        print(cloud.describe(cloud.use(args[1], args[2] if len(args) > 2 else None)))
        print("Restart Rory (or change it in the panel) for a running service to pick it up.")
    elif sub == "set" and len(args) == 3 and args[1] != "price":
        print(cloud.describe(cloud.configure(**{args[1]: args[2]})))
    elif sub == "set" and len(args) == 4 and args[1] == "price":
        print(cloud.describe(cloud.configure(price={"input": args[2], "output": args[3]})))
    elif sub == "key" and len(args) == 2:
        import getpass

        keys.set(args[1], getpass.getpass(f"{args[1]} API key (not shown): "))
        print(f"Saved. Key ends in {keys.mask(keys.get(args[1]))}.")
    elif sub == "login":
        found = codex.login()
        print(f"Open {found['url']} and enter the code {found['code'] or '(shown on that page)'}.")
        print("Waiting for you to finish (Ctrl+C to stop)...")
        proc = codex._login.get("proc")
        if proc is not None:
            proc.wait()
        print("Signed in." if codex.signed_in(refresh=True) else "Not signed in.")
    elif sub == "logout" and len(args) == 2:
        if args[1] == "codex":
            codex.logout()
        else:
            keys.clear(args[1])
            if keys.from_env(args[1]):
                print(f"Note: {keys.ENV[args[1]]} is still set in the environment.")
        print("Done.")
    elif sub == "test":
        if not cloud.active():
            print("No cloud provider is set and ready. See: cloud status")
            return 1
        print(cloud.describe(cloud.test()))
    else:
        print(__doc__)
        return 2
    return 0


ROLES = ("agent_model", "agent_model_desktop", "llm_model", "vision_model")


def _models(args: list[str]) -> int:
    from voicepilot.core import config, hardware, llm

    installed = llm.installed_models()
    changes = {}
    if args[:1] == ["set"] and len(args) == 3 and args[1] in ROLES:
        changes = {args[1]: "" if args[2] in ("none", "off") else args[2]}
    elif args == ["recommend"]:
        changes = hardware.recommended()
    elif args:
        print(f"models set ROLE NAME, with ROLE one of {', '.join(ROLES)}; or: models recommend")
        return 2
    missing = sorted({m for m in changes.values() if m and m not in installed})
    if missing:
        print("Nothing changed. Install first: " + "; ".join(f"ollama pull {m}" for m in missing))
        return 1
    if changes:
        config.update(changes)
        print("Saved. Restart a running Rory service to use them.")
    for role in ROLES:
        print(f"{role}: {config.load().get(role) or '(same as agent_model)'}")
    return 0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if argv[:1] in (["requests"], ["debug"]):
        return _requests(int(argv[1]) if len(argv) > 1 else 30)
    if argv[:1] == ["doctor"]:
        from voicepilot import doctor

        logging.disable(logging.WARNING)
        return doctor.main()
    if argv[:1] == ["tools"]:
        from voicepilot import tooldoc

        logging.disable(logging.WARNING)
        print(tooldoc.page(), end="")
        return 0
    if argv[:1] == ["models"]:
        return _models(argv[1:])
    if argv[:1] == ["cloud"]:
        return _cloud(argv[1:])
    if argv[:1] == ["tools"]:
        from voicepilot.tools import call_tool, list_tools

        if len(argv) == 1:
            for item in list_tools():
                print(f"{item['name']}: {item['help']}")
            return 0
        print(call_tool(argv[1], " ".join(argv[2:])))
        return 0
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, rest = argv[0], " ".join(argv[1:])
    if cmd == "route":
        from voicepilot.router import router
        from voicepilot.skills import games
        from voicepilot.skills.common import use_gpu

        started = time.monotonic()
        found = router.route(rest, ", ".join(g["name"] for g in games.running()), use_gpu())
        print(json.dumps({"route": found.kind, "skill": found.skill, "intent": found.intent,
                          "seconds": round(time.monotonic() - started, 3)}, indent=2))
    elif cmd == "say":
        from voicepilot.daemon import Pilot

        pilot = Pilot()
        task = pilot.say(rest)
        task.done.wait()
        ok, message = task.result
        print(("OK: " if ok else "FAILED: ") + message)
    elif cmd == "stt":
        from voicepilot.skills.common import use_gpu
        from voicepilot.voice import stt

        stt.warm()
        try:
            print(stt.transcribe(argv[1], use_gpu()))
        finally:
            stt.release()
    elif cmd == "api":
        params = json.loads(argv[2]) if len(argv) > 2 else {}
        print(json.dumps(_api(argv[1], params), indent=2))
    else:
        print(__doc__)
        return 2
    return 0


def run() -> int:
    """The `rory` command."""
    return main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(run())
