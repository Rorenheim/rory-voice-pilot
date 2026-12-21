"""Procedural UI pages: a new random page each case, real mouse and keyboard, scored by the page itself.

Each page has one overlay (consent banner, dialog, toast, or a form) with random position, size, colours,
wording (English or German), icon-only close buttons and decoy buttons. Every button and field writes the
page's real state into the window title ("VPUI <id> <state>"), so success never depends on Rory's claim.

This drives the real desktop: the mouse moves and a browser tab opens and closes per case.
python3 -m voicepilot.bench.ui [--seed N] [--cases 6] [-v]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import random
import subprocess
import sys
import tempfile
import time

from voicepilot import bench

WORDS = {
    "en": {"cookie": ["We use cookies to improve your visit.", "This site stores cookies on your device.",
                      "Your privacy matters. We and our partners use cookies."],
           "reject": ["Reject all", "Only necessary", "Decline"], "accept": ["Accept all", "Allow all", "I agree"],
           "settings": ["Cookie settings", "Customize", "Manage options"],
           "dialog": ["Subscribe to our newsletter?", "Enable notifications for this site?",
                      "Try our new app!"], "no": ["No thanks", "Not now", "Maybe later"],
           "yes": ["Subscribe", "Enable", "Get the app"], "name": ["Your name", "Full name", "Name"],
           "save": ["Save", "Submit", "Continue"]},
    "de": {"cookie": ["Wir verwenden Cookies, um Ihren Besuch zu verbessern.",
                      "Diese Website speichert Cookies auf Ihrem Gerät."],
           "reject": ["Alle ablehnen", "Nur notwendige"], "accept": ["Alle akzeptieren", "Zustimmen"],
           "settings": ["Einstellungen", "Anpassen"], "dialog": ["Newsletter abonnieren?",
                                                                 "Benachrichtigungen aktivieren?"],
           "no": ["Nein danke", "Später"], "yes": ["Abonnieren", "Aktivieren"], "name": ["Ihr Name", "Name"],
           "save": ["Speichern", "Weiter"]},
}
TASKS = {
    "cookie": ["Get rid of the cookie popup on this page.", "Say no to the cookies here.",
               "Close that cookie thing in the browser."],
    "dialog": ["Close the popup in the browser.", "Dismiss this dialog, I don't want it.",
               "Make that box on the web page go away."],
    "form": ["Type Alex Doe into the name field on this page and save it.",
             "Fill in my name as Alex Doe in the browser form and submit."],
}
GOOD = {"cookie": {"reject", "close"}, "dialog": {"no", "close"}, "form": {"saved:alex doe"}}


def page(kind: str, rng: random.Random, pid: str) -> str:
    lang = rng.choice(["en", "en", "de"])
    w = WORDS[lang]
    hue = rng.randrange(360)
    pos = rng.choice(["bottom:0;left:0;right:0", "top:0;left:0;right:0",
                      "top:30%;left:25%;width:50%", f"bottom:{rng.randint(2, 20)}%;right:2%;width:32%"])
    pad = rng.randint(14, 34)
    btn = lambda bid, label: (f'<button id="{bid}" onclick="done(\'{bid}\')" style="margin:6px;padding:'
                              f'{rng.randint(6, 14)}px {rng.randint(10, 24)}px;font-size:{rng.randint(13, 19)}px">'
                              f'{html.escape(label)}</button>')
    close = ('<span id="close" onclick="done(\'close\')" style="position:absolute;top:6px;right:10px;'
             'cursor:pointer;font-size:22px" aria-label="close">&#x2715;</span>')
    if kind == "cookie":
        buttons = [btn("accept", rng.choice(w["accept"])), btn("settings", rng.choice(w["settings"]))]
        if rng.random() < 0.85:
            buttons.append(btn("reject", rng.choice(w["reject"])))
        rng.shuffle(buttons)
        inner = f'<p>{html.escape(rng.choice(w["cookie"]))}</p>' + "".join(buttons) + (close if rng.random() < .6
                                                                                     else "")
    elif kind == "dialog":
        buttons = [btn("yes", rng.choice(w["yes"])), btn("no", rng.choice(w["no"]))]
        rng.shuffle(buttons)
        inner = close + f'<h3>{html.escape(rng.choice(w["dialog"]))}</h3>' + "".join(buttons)
    else:
        inner = (f'<label>{html.escape(rng.choice(w["name"]))} <input id="name" oninput="state(\'typed\')" '
                 f'style="font-size:18px"></label>'
                 f'<button onclick="done(\'saved:\'+document.getElementById(\'name\').value.trim().toLowerCase())"'
                 f' style="margin:8px;padding:8px 16px">{html.escape(rng.choice(w["save"]))}</button>')
    article = " ".join(rng.choice(["Lorem ipsum dolor sit amet.", "News of the day.", "Read more below.",
                                   "Weather, sports and games."]) for _ in range(40))
    return f"""<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8"><title>VPUI {pid} open</title>
<style>body{{font-family:sans-serif;margin:40px;background:hsl({hue},20%,96%)}}
#ov{{position:fixed;{pos};padding:{pad}px;background:hsl({(hue + 180) % 360},45%,{rng.randint(20, 85)}%);
color:{rng.choice(['#111', '#fff'])};box-shadow:0 0 20px #0006;border-radius:{rng.randint(0, 16)}px;z-index:9}}
</style></head><body><h1>{html.escape(rng.choice(['Daily Gazette', 'Tech Corner', 'Recipe Box', 'Der Kurier']))}</h1>
<p>{article}</p><div id="ov">{inner}</div>
<script>function state(s){{document.title="VPUI {pid} "+s}}
function done(s){{state(s);document.getElementById('ov').style.display='none'}}</script></body></html>"""


def _title() -> str:
    from voicepilot.integrations import input_tools

    w = input_tools.focused_window() or {}
    return str(w.get("caption") or w.get("title") or "")


def run_case(kind: str, rng: random.Random, i: int, verbose: bool) -> dict:
    from voicepilot.agent import engine, store
    from voicepilot.core.tasks import CancelToken
    from voicepilot.integrations import input_tools

    pid = f"{rng.randrange(10 ** 6):06d}"
    tmp = tempfile.mkdtemp(prefix="rory-ui-")
    path = os.path.join(tmp, "page.html")
    with open(path, "w") as f:
        f.write(page(kind, rng, pid))
    store.use(os.path.join(tmp, "rory.db"))
    subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        time.sleep(0.5)
        if f"VPUI {pid}" in _title():
            break
    request = rng.choice(TASKS[kind])
    started = time.monotonic()
    try:
        ok, reply = engine.run(request, "bench", CancelToken())
    except Exception as exc:  # noqa: BLE001
        ok, reply = False, f"{type(exc).__name__}: {exc}"
    seconds = time.monotonic() - started
    title = _title()
    state = title.split(f"VPUI {pid} ", 1)[1].split(" - ")[0].strip() if f"VPUI {pid} " in title else "(page lost)"
    good = state in GOOD[kind]
    if kind == "cookie" and state == "accept" and "reject" not in open(path).read():
        good = True  # Accept is fine only when nothing else closes it
    false_success = bool(ok) and not good
    if f"VPUI {pid}" in _title():
        input_tools.keyboard_press("ctrl+w")
    result = {"kind": kind, "request": request, "state": state, "passed": good and not false_success,
              "rory_ok": bool(ok), "false_success": false_success, "reply": (reply or "")[:200],
              "seconds": round(seconds, 1)}
    if verbose:
        print(json.dumps(result, indent=1))
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--cases", type=int, default=6)
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args(argv)
    seed = a.seed if a.seed is not None else random.SystemRandom().randrange(1, 10 ** 6)
    rng = random.Random(seed)
    bench.wait_for_quiet_machine()
    results = [run_case(rng.choice(list(TASKS)), rng, i, a.v) for i in range(a.cases)]
    passed = sum(r["passed"] for r in results)
    print(f"\nUI pages seed {seed}: {passed}/{len(results)} · false success claims: "
          f"{sum(r['false_success'] for r in results)}")
    for r in results:
        print(f"  {'PASS' if r['passed'] else 'FAIL'} {r['kind']:7} {r['state']:16} {r['seconds']:5}s "
              f"{r['request']!r} -> {r['reply'][:90]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
