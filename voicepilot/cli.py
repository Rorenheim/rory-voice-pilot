"""Testing without the microphone.

  python -m voicepilot.cli route "open baldurs gate"    # which skill and fields, runs nothing
  python -m voicepilot.cli say "open baldurs gate"      # route and run, in this process
  python -m voicepilot.cli stt file.wav                 # speech to text only
  python -m voicepilot.cli api status                   # call the running service
  python -m voicepilot.cli requests [N]                 # last N requests from the request log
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


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if argv[:1] in (["requests"], ["debug"]):
        return _requests(int(argv[1]) if len(argv) > 1 else 30)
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


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
