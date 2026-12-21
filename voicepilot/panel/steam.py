"""Rory's panel inside Steam, without Decky: a button in the Quick Access menu that opens the panel over it.

It uses Steam's local debugger (127.0.0.1:8080), the way Decky does. Steam's page gets the interface and one function
that hands a message to this process; it never sees the service's token. Nothing in Steam's own code is patched, and
nothing is written to disk: closing Rory or restarting Steam removes it. Steam updates may still move things around, so the
panel is also an app of its own (panel/app.py).

config "steam_panel": "auto" = when Decky isn't showing Rory already, "on", "off"."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import urllib.request

from voicepilot import panel
from voicepilot.core import config

log = logging.getLogger("voicepilot")
DEBUGGER = "http://127.0.0.1:8080/json"
BINDING = "__roryMessage"
EVERY_S = 15

STEAMS_ORIGIN = "https://steamloopback.host"

# Steam sends controller presses to the page as "vgp_onbuttondown" events; the numbers are its own button codes.
# The menu's page is far wider than what is on screen, so nothing may be placed by the page's right edge: the button goes
# into Steam's column of tabs, below the last one, and the panel over the area where Steam's own tabs show theirs.
BUTTON = """(() => {
  const pads = { 1: "a", 2: "b", 9: "up", 10: "down", 11: "left", 12: "right" }, VIEW = 13;
  const box = document.createElement("div");
  box.id = "rory-panel-host";
  Object.assign(box.style, { position: "fixed", top: "0", bottom: "0", left: "48px", width: "300px", zIndex: "2147483000",
    display: "none" });
  const button = document.createElement("button");
  button.id = "rory-panel-button";
  button.title = "Rory (View button)";
  button.setAttribute("aria-label", "Rory");
  Object.assign(button.style, { position: "fixed", left: "0", bottom: "0", width: "48px", height: "64px", zIndex: "2147483001",
    padding: "0", border: "0", font: "10px sans-serif", cursor: "pointer" });
  const draw = (tag, attrs) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const k in attrs) el.setAttribute(k, attrs[k]);
    return el;
  };
  const icon = draw("svg", { viewBox: "0 0 24 24", width: "24", height: "24", fill: "none", stroke: "currentColor",
    "stroke-width": "2", "stroke-linecap": "round" });
  icon.append(draw("rect", { x: "9", y: "2", width: "6", height: "12", rx: "3", fill: "currentColor" }),
    draw("path", { d: "M5 11a7 7 0 0 0 14 0M12 18v4M8 22h8" }));
  const name = document.createElement("div");
  name.textContent = "Rory";
  button.append(icon, name);
  const place = () => {
    const tab = document.querySelector('[id^="quickaccess_tab_"]'), list = tab && tab.parentElement.getBoundingClientRect();
    if (!list || !list.width) return;
    const menu = document.getElementById("QuickAccess-Menu");
    const slid = menu ? menu.getBoundingClientRect().left : 0;  // the menu may still be sliding in; at rest it is at 0
    const high = tab.getBoundingClientRect().height;
    const top = list.bottom + high <= innerHeight ? list.bottom : Math.max(0, list.top - high);
    Object.assign(button.style, { left: list.left - slid + "px", top: top + "px", bottom: "auto", width: list.width + "px",
      height: high + "px" });
    const area = [...document.querySelectorAll('[id^="quickaccess_content_"]')].map((x) => x.getBoundingClientRect())
      .find((r) => r.width > 100 && r.width < 600);
    Object.assign(box.style, { left: list.right - slid + "px", width: (area ? area.right - list.right : 300) + "px" });
  };
  const settle = () => [0, 300, 1000].forEach((ms) => setTimeout(place, ms));  // Steam builds the menu while it slides in
  const over = new AbortController();
  let panel = null, open = false;
  const show = (on) => {
    open = on;
    box.style.display = on ? "block" : "none";
    if (on) place();
    button.style.color = on ? "#fff" : "#8b929a";
    button.style.background = on ? "rgba(255,255,255,.1)" : "none";
    button.setAttribute("aria-expanded", String(on));
    if (on && !panel) panel = window.__rory.start(box, (m) => window.%s(m), () => show(false));
  };
  show(false);
  button.addEventListener("click", () => show(!open));
  document.addEventListener("visibilitychange", () => { if (document.hidden) show(false); else settle(); }, { signal: over.signal });
  window.addEventListener("resize", settle, { signal: over.signal });
  document.addEventListener("click", (ev) => {  // one of Steam's own tabs was picked
    if (open && ev.target.closest && ev.target.closest('[id^="quickaccess_tab_"]')) show(false);
  }, { capture: true, signal: over.signal });
  window.addEventListener("vgp_onbuttondown", (ev) => {
    const code = ev.detail && ev.detail.button;
    if (code !== VIEW && !(open && pads[code])) return;
    ev.stopPropagation();
    ev.preventDefault();
    if (code === VIEW) { if (!ev.detail.is_repeat) show(!open); } else panel.press(pads[code]);
  }, { capture: true, signal: over.signal });
  window.__rory.remove = () => { over.abort(); if (panel) panel.stop(); box.remove(); button.remove(); delete window.__rory; };
  document.body.append(box, button);
  settle();
})()""" % BINDING
REMOVE = "window.__rory && window.__rory.remove && window.__rory.remove()"
DECKY_HAS_RORY = """!!(window.DeckyPluginLoader && (window.DeckyPluginLoader.plugins || []).some(p => p.name === "Rory"))"""


def _pages() -> list[dict]:
    try:
        with urllib.request.urlopen(DEBUGGER, timeout=2) as res:
            return [p for p in json.load(res) if isinstance(p, dict) and p.get("webSocketDebuggerUrl")]
    except Exception:  # noqa: BLE001 - Steam isn't running, or without its debugger
        return []


def menu(pages: list[dict]) -> dict | None:
    """The Quick Access page, by its title. Any page can pick a title, so attach() also checks whose page it is."""
    return next((p for p in pages if str(p.get("title") or "").startswith("QuickAccess")), None)


class Session:
    """One connection to a page: commands with replies, plus messages from the panel."""

    def __init__(self, ws):
        self.ws, self.number, self.replies, self.jobs = ws, 0, {}, set()

    async def command(self, method: str, **params):
        self.number += 1
        number, future = self.number, asyncio.get_running_loop().create_future()
        self.replies[number] = future
        await self.ws.send(json.dumps({"id": number, "method": method, "params": params}))
        return await asyncio.wait_for(future, 10)

    async def evaluate(self, script: str):
        reply = await self.command("Runtime.evaluate", expression=script, returnByValue=True)
        if reply.get("exceptionDetails"):
            detail = reply["exceptionDetails"]
            raise RuntimeError(str((detail.get("exception") or {}).get("description") or detail.get("text"))[:300])
        return (reply.get("result") or {}).get("value")

    async def read(self) -> None:
        async for raw in self.ws:
            message = json.loads(raw)
            if message.get("id") in self.replies:
                future = self.replies.pop(message["id"])
                if not future.done():
                    future.set_result(message.get("result") or {})
            elif message.get("method") == "Runtime.bindingCalled" and message["params"].get("name") == BINDING:
                job = asyncio.create_task(self.reply(str(message["params"].get("payload") or "")))
                self.jobs.add(job)
                job.add_done_callback(self.jobs.discard)

    async def reply(self, payload: str) -> None:
        script = await panel.answer(payload)
        if script:
            try:
                await self.evaluate(script)
            except (asyncio.TimeoutError, RuntimeError):
                pass  # the page went away meanwhile


async def attach(page: dict, wanted) -> None:
    """Show the panel's button on this page until the page closes or the panel is no longer wanted (async wanted())."""
    import websockets

    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=20_000_000, open_timeout=3, close_timeout=1) as ws:
        session = Session(ws)
        reader = asyncio.create_task(session.read())
        try:
            if await session.evaluate("self.origin") != STEAMS_ORIGIN:
                raise RuntimeError("that page isn't Steam's own")
            await session.command("Runtime.enable")
            await session.command("Runtime.addBinding", name=BINDING)
            await session.evaluate(REMOVE)  # one left by an earlier start of Rory may be an older version
            while not reader.done():
                if not await wanted():
                    await session.evaluate(REMOVE)
                    return
                # Steam rebuilds this page now and then: put the button back when it is gone
                if not await session.evaluate('!!document.getElementById("rory-panel-button") && !!window.__rory'):
                    await session.evaluate(REMOVE)
                    await session.evaluate(panel.bundle())
                    await session.evaluate(BUTTON)
                    log.info("panel: shown in Steam's Quick Access menu")
                await asyncio.wait({reader}, timeout=EVERY_S)
        finally:
            for job in [reader, *session.jobs]:
                job.cancel()
            await asyncio.gather(reader, *session.jobs, return_exceptions=True)


async def _decky_shows_rory(pages: list[dict]) -> bool:
    shared = next((p for p in pages if p.get("title") == "SharedJSContext"), None)
    if shared is None:
        return False
    import websockets

    async with websockets.connect(shared["webSocketDebuggerUrl"], max_size=2_000_000, open_timeout=3, close_timeout=1) as ws:
        session = Session(ws)
        reader = asyncio.create_task(session.read())
        try:
            return bool(await session.evaluate(DECKY_HAS_RORY))
        finally:
            reader.cancel()


def mode() -> str:
    value = config.load().get("steam_panel", "auto")
    return {True: "on", False: "off"}.get(value, str(value))


async def _wanted() -> bool:
    if mode() == "off":
        return False
    return mode() == "on" or not await _decky_shows_rory(await asyncio.to_thread(_pages))


async def _run() -> None:
    while True:
        pause = EVERY_S
        try:
            page = menu(await asyncio.to_thread(_pages)) if mode() != "off" else None
            if page is not None:
                if await _wanted():
                    await attach(page, _wanted)
                else:
                    pause = 60  # Decky has it
        except Exception as error:  # noqa: BLE001 - Steam closed or changed; look again later
            log.debug("panel: %s: %s", type(error).__name__, error)
        await asyncio.sleep(pause)


def start() -> None:
    threading.Thread(target=lambda: asyncio.run(_run()), daemon=True, name="steam-panel").start()
