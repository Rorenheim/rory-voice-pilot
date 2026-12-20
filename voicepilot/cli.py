"""Testing without the microphone.

  python -m voicepilot.cli intent "open baldurs gate"   # parse only, does nothing
  python -m voicepilot.cli say "open baldurs gate"      # parse and run, in this process
  python -m voicepilot.cli stt file.wav                 # speech to text only
  python -m voicepilot.cli api status                   # call the running service
  python -m voicepilot.cli debug [N]                    # last N requests from debug mode
"""

import json
import logging
import sys
import threading
import urllib.request

from voicepilot.router import actions
from voicepilot.core import config, llm
from voicepilot.skills import games
from voicepilot.voice import stt, tts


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


def _debug(count: int) -> int:
    from voicepilot.core import debug
    try:
        with open(debug.LOG, "r", encoding="utf-8") as handle:
            lines = handle.readlines()[-count:]
    except OSError:
        print("No debug log yet. Turn on Debug mode in the panel.")
        return 1
    for n, line in enumerate(lines, 1):
        e = json.loads(line)
        intent = e.get("intent") or {}
        print(f"#{n} {e['time']} via {e.get('source')} ({e.get('total_s')} s)")
        if "stt_raw" in e:
            print(f"   whisper ({e.get('stt_model')}, {e.get('stt_s')} s): {e['stt_raw']!r}")
        print(f"   command: {e.get('text', '')!r}")
        if intent:
            print(
                f"   intent:  {intent.get('action')}  game={intent.get('game')!r} "
                f"text={intent.get('text')!r} goal={intent.get('goal')!r} "
                f"app={intent.get('app')!r} target={intent.get('target')!r} contact={intent.get('contact')!r}"
                f"{' speak' if e.get('speak') else ''}"
            )
        print(f"   result:  {'OK' if e.get('ok') else 'FAILED'} - {e.get('result')}")
        if e.get("wav"):
            print(f"   audio:   {e['wav']}")
    return 0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if argv[:1] == ["debug"]:
        return _debug(int(argv[1]) if len(argv) > 1 else 30)
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, rest = argv[0], " ".join(argv[1:])
    if cmd == "intent":
        running = ", ".join(g["name"] for g in games.running())
        print(json.dumps(llm.intent(rest, running, actions.use_gpu()), indent=2))
    elif cmd == "say":
        trace: dict = {}
        ok, message = actions.handle(rest, threading.Event(), trace)
        print(("OK: " if ok else "FAILED: ") + message)
        if ok and trace.get("speak") and tts.enabled():
            tts.speak(message)
    elif cmd == "stt":
        print(stt.transcribe(argv[1], actions.use_gpu()))
    elif cmd == "api":
        params = json.loads(argv[2]) if len(argv) > 2 else {}
        print(json.dumps(_api(argv[1], params), indent=2))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
