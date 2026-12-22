"""Rory's own Chrome window, driven through the DevTools protocol (no OCR, no mouse).

Chrome 136+ refuses DevTools control of the everyday profile, so Rory uses its own profile in
~/.local/share/voice-pilot/browser (the user signs in to Google there once). Pages are read as a list of
visible interactive elements, across shadow DOM and every frame (cookie banners often sit in a cross-origin
iframe), and acted on by element: click, type, keys. Every action reports what changed.
"""

from __future__ import annotations

import itertools
import json
import re
import logging
import os
import shutil
import subprocess
import time
import urllib.request

log = logging.getLogger("voicepilot")
PORT = int(os.environ.get("VP_BROWSER_PORT", "9223"))
PROFILE = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
                       "voice-pilot", "browser")

COLLECT = r"""
(() => {
  const out = []; let n = 0;
  const seen = new Set();
  const want = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=checkbox],' +
               '[role=menuitem],[role=tab],[role=option],[role=switch],[onclick],[contenteditable=true],[tabindex]';
  const label = el => (el.getAttribute('aria-label') || el.innerText || (el.type === 'password' ? '' : el.value) || el.placeholder ||
                       el.title || el.getAttribute('alt') || el.name || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const visible = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05 &&
           r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; };
  const overlay = el => { for (let e = el, i = 0; e && i < 12; e = e.parentElement || (e.getRootNode && e.getRootNode().host), i++) {
      if (e.nodeType !== 1) continue;
      const p = getComputedStyle(e).position;
      if (p === 'fixed' || p === 'sticky' || e.tagName === 'DIALOG' || e.getAttribute('role') === 'dialog' ||
          e.getAttribute('aria-modal') === 'true') return true; } return false; };
  const walk = root => {
    for (const el of root.querySelectorAll(want)) {
      if (seen.has(el) || !visible(el)) continue; seen.add(el);
      const text = label(el); const tag = el.tagName.toLowerCase();
      if (!text && !['input','textarea','select'].includes(tag)) continue;
      const id = 'r' + (n++); el.setAttribute('data-rory', id);
      const r = el.getBoundingClientRect();
      out.push({id, tag, role: el.getAttribute('role') || '', type: el.type || '', text,
                x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2),
                fixed: overlay(el)});
    }
    for (const el of root.querySelectorAll('*')) if (el.shadowRoot) walk(el.shadowRoot);
  };
  walk(document);
  return {url: location.href, title: document.title, elements: out.slice(0, 120),
          text: (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 1500)};
})()
"""


# ---- connection

def _get(path: str, timeout: float = 2.0):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def running() -> bool:
    try:
        _get("/json/version", 1.0)
        return True
    except Exception:  # noqa: BLE001
        return False


def _chrome() -> str | None:
    for name in ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return path
    return None


def ensure(url: str = "about:blank") -> dict:
    if running():
        return {"ok": True}
    exe = _chrome()
    if not exe:
        return {"ok": False, "outcome": "unavailable", "reason": "Chrome or Chromium is not installed"}
    os.makedirs(PROFILE, exist_ok=True)
    subprocess.Popen([exe, f"--remote-debugging-port={PORT}", "--remote-allow-origins=http://127.0.0.1",
                      f"--user-data-dir={PROFILE}", "--no-first-run", "--no-default-browser-check", url],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(0.25)
        if running():
            return {"ok": True, "started": True}
    return {"ok": False, "reason": "Rory's browser did not start"}


class Page:
    """One tab over a websocket, with child frames attached (flattened sessions)."""

    def __init__(self, ws_url: str):
        from websockets.sync.client import connect

        self.ws = connect(ws_url, max_size=2 ** 24, open_timeout=5)
        self.ids = itertools.count(1)
        self.sessions: list[str] = []
        self.send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
        self.send("Page.enable")

    def send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 10):
        mid = next(self.ids)
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            data = json.loads(self.ws.recv(timeout=max(0.05, end - time.monotonic())))
            if data.get("method") == "Target.attachedToTarget":
                info = data["params"]
                if info.get("targetInfo", {}).get("type") == "iframe":
                    self.sessions.append(info["sessionId"])
                continue
            if data.get("method") == "Target.detachedFromTarget":
                sid = data["params"].get("sessionId")
                if sid in self.sessions:
                    self.sessions.remove(sid)
                continue
            if data.get("id") == mid:
                if "error" in data:
                    raise RuntimeError(data["error"].get("message", "CDP error"))
                return data.get("result", {})
        raise TimeoutError(method)

    def eval(self, expr: str, session: str | None = None):
        r = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True},
                      session=session)
        return (r.get("result") or {}).get("value")

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


def _tab(new: bool = False, url: str = "about:blank") -> Page:
    if new:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/json/new?{url}", method="PUT")
        with urllib.request.urlopen(req, timeout=5) as r:
            info = json.loads(r.read())
    else:
        pages = [t for t in _get("/json/list") if t.get("type") == "page"]
        if not pages:
            return _tab(True, url)
        info = pages[0]  # the most recently active tab is listed first
    return Page(info["webSocketDebuggerUrl"])


def _wait_loaded(page: Page, timeout: float = 12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if page.eval("document.readyState") == "complete":
                return
        except Exception:  # noqa: BLE001 - navigating: the context is being replaced
            pass
        time.sleep(0.2)


# ---- actions

def _collect(page: Page) -> dict:
    main = page.eval(COLLECT) or {"elements": []}
    for i, sid in enumerate(list(page.sessions)):
        try:
            page.send("Runtime.enable", session=sid, timeout=3)
            sub = page.eval(COLLECT.replace("'r' + (n++)", f"'f{i}_' + (n++)"), session=sid) or {}
        except Exception:  # noqa: BLE001 - a frame that went away
            continue
        for el in sub.get("elements", []):
            el["frame"] = i
            el["fixed"] = True  # an embedded frame over the page: usually a banner or dialog
        main["elements"] += sub.get("elements", [])
    return main


def _summary(view: dict, limit: int = 60) -> dict:
    els = view.get("elements", [])
    # Overlays first (banners, dialogs): they are what blocks the page.
    els = sorted(els, key=lambda e: not e.get("fixed"))[:limit]
    return {"ok": True, "url": view.get("url"), "title": view.get("title"),
            "elements": [name + (f" [{e['type'] or 'text'} field]" if e["tag"] == "input" else " [on top]" if e.get("fixed") else "")
                         for name, e in _named(els)],
            "text": view.get("text", "")[:800]}


def _named(els: list[dict]) -> list[tuple[str, dict]]:
    """Each element by its text; the same text again is "Buy (2)"."""
    seen: dict[str, int] = {}
    out = []
    for e in els:
        text = e["text"]
        seen[text] = seen.get(text, 0) + 1
        out.append((text if seen[text] == 1 else f"{text} ({seen[text]})", e))
    return out


def _find(view: dict, target: str) -> dict | None:
    target = re.sub(r"\s*\[[^\]]*(field|on top)\]\s*$", "", (target or "").strip())
    els = view.get("elements", [])
    named = dict(_named(els)).get(target) if re.search(r"\(\d+\)$", target) else None
    if named:
        return named
    if target.startswith("#"):
        return next((e for e in els if e["id"] == target[1:]), None)
    want = target.lower()
    exact = [e for e in els if e["text"].lower() == want]
    if exact:
        return sorted(exact, key=lambda e: not e.get("fixed"))[0]
    part = [e for e in els if want and want in e["text"].lower()]
    return sorted(part, key=lambda e: (not e.get("fixed"), len(e["text"])))[0] if part else None


def _session_for(page: Page, el: dict):
    return page.sessions[el["frame"]] if "frame" in el and el["frame"] < len(page.sessions) else None


def _fingerprint(view: dict) -> str:
    return json.dumps([view.get("url"), view.get("title"), [e["text"] for e in view.get("elements", [])][:80],
                       view.get("text", "")[:400]])


def open_url(url: str, new_tab: bool = False) -> dict:
    started = ensure(url)
    if not started.get("ok"):
        return started
    page = _tab(new_tab and not started.get("started"), url)
    try:
        if not started.get("started"):
            page.send("Page.navigate", {"url": url})
        _wait_loaded(page)
        time.sleep(0.6)  # banners and dialogs appear a moment after load
        return _summary(_collect(page))
    finally:
        page.close()


def look() -> dict:
    if not running():
        return {"ok": False, "reason": "Rory's browser is not open; use web_open first"}
    page = _tab()
    try:
        return _summary(_collect(page))
    finally:
        page.close()


def click(target: str) -> dict:
    if not running():
        return {"ok": False, "reason": "Rory's browser is not open; use web_open first"}
    page = _tab()
    try:
        view = _collect(page)
        el = _find(view, target)
        if el is None:
            return {"ok": False, "error": f"nothing called {target!r} on the page", **_summary(view, 30)}
        sid = _session_for(page, el)
        page.eval(f"(() => {{ const e = document.querySelector('[data-rory=\"{el['id']}\"]');"
                  f" if (!e) return false; e.scrollIntoView({{block:'center'}}); e.click(); return true; }})()",
                  session=sid)
        time.sleep(0.8)
        _wait_loaded(page, 6)
        after = _collect(page)
        gone = _find(after, "#" + el["id"]) is None and not any(
            e["text"] == el["text"] and e.get("fixed") == el.get("fixed") for e in after.get("elements", []))
        changed = _fingerprint(after) != _fingerprint(view)
        return {"ok": changed, "clicked": el["text"], "changed": changed, "target_gone": gone,
                **({} if changed else {"error": "the click changed nothing on the page"}),
                **_summary(after, 30)}
    finally:
        page.close()


_FIELD = ("(() => { const e = document.activeElement; if (!e) return null; const edit = e.isContentEditable || "
          "e.tagName === 'TEXTAREA' || (e.tagName === 'INPUT' && !/^(button|submit|checkbox|radio|file|image|range|color)$/.test(e.type)); "
          "const secret = e.type === 'password'; return {edit: !!edit, secret, "
          "text: edit && !secret ? String(e.value !== undefined ? e.value : e.innerText || '').slice(0, 20000) : ''}; })()")


def type_text(text: str, field: str = "", submit: bool = False, mode: str = "type") -> dict:
    if not running():
        return {"ok": False, "reason": "Rory's browser is not open; use web_open first"}
    page = _tab()
    try:
        view = _collect(page)
        sid = None
        if field:
            el = _find(view, field)
            if el is None:
                return {"ok": False, "error": f"no field called {field!r}", **_summary(view, 30)}
            sid = _session_for(page, el)
            page.eval(f"document.querySelector('[data-rory=\"{el['id']}\"]').focus()", session=sid)
        from voicepilot.integrations import text_focus

        now = page.eval(_FIELD, session=sid) or {}
        no = text_focus.refuse({"known": bool(now), "password": now.get("secret"), "text_field": now.get("edit"),
                                "text": now.get("text")}, mode)
        if no:
            return no
        old = str(now.get("text") or "")
        if mode != "type":
            text = old.rstrip().rpartition(" ")[0] if mode == "delete_word" else text if mode == "replace" else ""
            page.eval("document.execCommand('selectAll')", session=sid)
            if not text:
                page.eval("document.execCommand('delete')", session=sid)
        if text:
            page.send("Input.insertText", {"text": text}, session=sid)
        text_focus.remember(None if submit else old)
        if submit:
            for kind in ("keyDown", "keyUp"):
                page.send("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter",
                                                     "windowsVirtualKeyCode": 13, "text": "\r" if kind == "keyDown"
                                                     else ""}, session=sid)
            time.sleep(0.8)
            _wait_loaded(page, 6)
        value = str((page.eval(_FIELD, session=sid) or {}).get("text") or "")[:200]  # empty for a password field
        after = _collect(page)
        return {"ok": True, "typed": text, "field_now": value, "changed": _fingerprint(after) != _fingerprint(view),
                **({} if _fingerprint(after) != _fingerprint(view) else
                   {"verified": False, "reason": "the page did not change"}),
                **_summary(after, 30)}
    finally:
        page.close()


def read(limit: int = 4000) -> dict:
    if not running():
        return {"ok": False, "reason": "Rory's browser is not open; use web_open first"}
    page = _tab()
    try:
        text = page.eval(f"(document.body ? document.body.innerText : '').slice(0, {int(limit)})") or ""
        return {"ok": True, "url": page.eval("location.href"), "title": page.eval("document.title"), "text": text}
    finally:
        page.close()
