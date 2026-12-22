"""Screen-grounding test for the click fallback: can a vision model point at a named control?

    python3 -m voicepilot.bench.grounding capture          # needs Steam in Big Picture; switches its pages
    python3 -m voicepilot.bench.grounding run MODEL [...]  # scores each model on the captured set

capture: opens a few Big Picture pages, takes a screenshot of each, and asks Steam's own web UI (CEF
debugger) where its visible, labelled controls are, so the boxes are exact and nobody has to label by hand.
It returns Steam to the page it was on. run: shows each screenshot to the model with "find <label>",
expects a point in 0..1000 coordinates (the screen agent's convention), and counts hits inside the box.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

OUT = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                   "voice-pilot", "grounding")
PAGES = ["home", "library", "downloads", "settings", "media"]
PER_PAGE = 8
FIND = r"""(() => {
  const out = [], seen = new Set(), dpr = window.devicePixelRatio || 1;
  for (const el of document.querySelectorAll('[role=button],button,a,[tabindex],.Focusable')) {
    const r = el.getBoundingClientRect();
    if (r.width < 16 || r.height < 12 || r.width > innerWidth * 0.5 || r.height > innerHeight * 0.3) continue;
    if (r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue;
    const label = ((el.getAttribute('aria-label') || el.innerText || '').trim().split('\n')[0] || '').trim();
    if (!label || label.length > 40 || seen.has(label.toLowerCase())) continue;
    const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (!top || !(el === top || el.contains(top))) continue;
    seen.add(label.toLowerCase());
    out.push({label, icon: !(el.innerText || '').trim(), box: [r.left / innerWidth, r.top / innerHeight,
              r.right / innerWidth, r.bottom / innerHeight]});
  }
  return JSON.stringify({w: innerWidth * dpr, h: innerHeight * dpr, items: out});
})()"""


def _bp_socket() -> str:
    with urllib.request.urlopen("http://127.0.0.1:8080/json", timeout=3) as res:
        pages = json.load(res)
    page = next((p for p in pages if p.get("title") == "Steam Big Picture Mode"), None)
    if page is None:
        raise SystemExit("Steam is not in Big Picture mode")
    return page["webSocketDebuggerUrl"]


async def _eval(ws_url: str, expr: str):
    import websockets

    async with websockets.connect(ws_url, max_size=2 ** 24) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "returnByValue": True}}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") == 1:
                return ((msg.get("result") or {}).get("result") or {}).get("value")


def _screenshot(path: str) -> None:
    subprocess.run(["spectacle", "-b", "-n", "-f", "-o", path], check=True, timeout=20)
    for _ in range(40):
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return
        time.sleep(0.1)


def capture() -> int:
    from PIL import Image

    from voicepilot.agent import tools

    tools.load()
    current = tools.get("steam_get_current_page").run()
    os.makedirs(OUT, exist_ok=True)
    samples = []
    ws_url = _bp_socket()
    try:
        for page in PAGES:
            tools.get("steam_open_page").run(page=page)
            time.sleep(2.0)
            raw = os.path.join(OUT, f"{page}-full.png")
            _screenshot(raw)
            found = json.loads(asyncio.run(_eval(ws_url, FIND)) or "{}")
            image = Image.open(raw).convert("RGB")
            if abs(image.width / image.height - found.get("w", 1) / max(1, found.get("h", 1))) > 0.02:
                print(f"{page}: Big Picture is not fullscreen ({found.get('w')}x{found.get('h')}), skipped")
                continue
            image.thumbnail((1920, 1920))
            path = os.path.join(OUT, f"{page}.jpg")
            image.save(path, quality=88)
            os.unlink(raw)
            items = found.get("items") or []
            icons = [i for i in items if i["icon"]][:3]
            picked = icons + [i for i in items if i not in icons][:PER_PAGE - len(icons)]
            for item in picked:
                samples.append({"image": path, "page": page, "label": item["label"], "icon": item["icon"],
                                "box": [round(v * 1000) for v in item["box"]]})
            print(f"{page}: {len(picked)} targets")
    finally:
        route = (current or {}).get("route") or (current or {}).get("page") or "home"
        try:
            back = "home" if str(route).rstrip("/").endswith("library/home") or "library" not in str(route) \
                else "library"
            tools.get("steam_open_page").run(page=back)
        except Exception:  # noqa: BLE001
            pass
    json.dump(samples, open(os.path.join(OUT, "samples.json"), "w"), indent=1)
    print(f"{len(samples)} targets saved in {OUT}")
    return 0


def _ask(model: str, image_path: str, label: str) -> tuple[tuple[int, int] | None, float]:
    from voicepilot.bench import make_room
    from voicepilot.core import config

    prompt = (f'This is a screenshot. Find the control labelled "{label}". Answer with its center as JSON '
              '{"x": X, "y": Y} where X and Y go from 0 to 1000 across the image width and height.')
    body = {"model": model, "stream": False, "think": False, "keep_alive": "2m",
            "options": {"temperature": 0, "num_predict": 200},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(open(image_path, "rb").read()).decode()]}]}
    if "holo" not in model:  # Holo answers in its own format; parse whatever numbers it gives
        body["format"] = {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                          "required": ["x", "y"]}
    url = config.load()["ollama_url"].rstrip("/") + "/api/chat"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    make_room(model)
    started = time.monotonic()
    with urllib.request.urlopen(req, timeout=300) as res:
        content = (json.load(res).get("message") or {}).get("content") or ""
    seconds = time.monotonic() - started
    numbers = [int(float(n)) for n in re.findall(r"-?\d+(?:\.\d+)?", content)]
    numbers = [n for n in numbers if 0 <= n <= 1000]
    return ((numbers[0], numbers[1]) if len(numbers) >= 2 else None), seconds


def run(models: list[str]) -> int:
    samples = json.load(open(os.path.join(OUT, "samples.json")))
    for model in models:
        hits = icon_hits = icons = 0
        times = []
        for s in samples:
            point, seconds = _ask(model, s["image"], s["label"])
            times.append(seconds)
            x0, y0, x1, y1 = s["box"]
            hit = point is not None and x0 - 5 <= point[0] <= x1 + 5 and y0 - 5 <= point[1] <= y1 + 5
            hits += hit
            if s["icon"]:
                icons += 1
                icon_hits += hit
        times.sort()
        print(f"{model:28} {hits}/{len(samples)} hits ({100 * hits / max(1, len(samples)):.0f}%) · "
              f"icons {icon_hits}/{icons} · median {times[len(times) // 2]:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "capture":
        sys.exit(capture())
    if len(sys.argv) >= 3 and sys.argv[1] == "run":
        sys.exit(run(sys.argv[2:]))
    print(__doc__)
    sys.exit(2)
