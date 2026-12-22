"""Find the text field on whatever is in front, and put the user's words into it.

The model says what to type and, when the user named one, which field. Everything else is done here: collect the fields
from the first source that reports any, choose one by fixed rules, put the cursor in it, type, and read it back.

  PageFields     Steam's own pages, its store and its browser (DevTools port); Rory's own Chrome the same way
  TreeFields     every app that reports to the accessibility bus: KDE apps, Firefox, Chrome when it was started with
                 --force-renderer-accessibility (scripts/chrome_accessibility.sh)
  picture        everything else: the hint inside the box is read from the screen, or the vision model points at it

Nothing is typed as long as no field has the cursor, and never into a password field.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass

from voicepilot.agent.tools import tool
from voicepilot.core.tasks import Cancelled
from voicepilot.integrations import text_focus

log = logging.getLogger("voicepilot")

STEAM_PORT = 8080
WAIT_S = 6.0            # a page that is still loading gets this long to show a field
_SEARCH = re.compile(r"search|\bfind\b|look ?up|filter|such|buscar|recherch|cerca|zoeken|поиск", re.I)
_expect: dict = {}      # {"host", "until"}: a site was just opened, so the old page must not get the words


@dataclass
class Field:
    n: int
    name: str
    search: bool = False
    focused: bool = False
    password: bool = False
    terminal: bool = False
    page: bool = True       # part of the page, not of the browser around it (address bar)
    text: str | None = ""
    x: float = 0
    y: float = 0
    w: float = 0


def expect(url: str) -> None:
    """A site is being opened: the next typing belongs on it."""
    host = _host(url)
    _expect.clear()
    if host:
        _expect.update(host=host, until=time.monotonic() + 10)


def _host(url: str) -> str:
    m = re.match(r"^[a-z]+://(?:www\.)?([^/:?#]+)", str(url or ""), re.I)
    return ".".join(m.group(1).lower().split(".")[-2:]) if m else ""


# ---- web pages: Steam, or Rory's own browser ----------------------------------------------------------------------

_JS = r"""
(() => {
  const out = [], buttons = []; let n = 0;
  const plain = /^(button|submit|reset|checkbox|radio|file|image|range|color|hidden|date|time|month|week|datetime-local)$/;
  const words = e => [e.type === 'search' ? 'search' : '', e.getAttribute('role') || '', e.name || '', e.id || '', e.placeholder || '',
    e.getAttribute('aria-label') || '', e.title || ''].join(' ');
  const inSearch = e => !!(e.closest && e.closest('[role=search],form[action*=search i]'));
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 8 && r.height > 6 && s.visibility !== 'hidden' && s.display !== 'none' && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth; };
  const label = e => (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.placeholder || e.getAttribute('data-placeholder') ||
    e.title || e.name || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const active = root => { let a = root.activeElement; while (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement; return a; };
  const cur = active(document);
  const walk = root => {
    for (const e of root.querySelectorAll('input,textarea,[contenteditable=""],[contenteditable=true],[contenteditable=plaintext-only]')) {
      if (e.tagName === 'INPUT' && plain.test(e.type) || e.disabled || e.readOnly || !seen(e)) continue;
      const id = n++; e.setAttribute('data-rory-field', id);
      const r = e.getBoundingClientRect(), pw = e.type === 'password';
      out.push({n: id, name: label(e), search: /search|query|\bq\b/i.test(words(e)) || inSearch(e), focused: e === cur, password: pw,
        text: pw ? null : String(e.value !== undefined ? e.value : e.innerText || '').slice(0, 20000), x: r.left / innerWidth, y: r.top / innerHeight, w: r.width / innerWidth});
    }
    for (const e of root.querySelectorAll('button,[role=button],a[href]')) {
      const t = (e.getAttribute('aria-label') || e.title || e.innerText || '').trim();
      if (t.length < 40 && /^\W*(open )?search\b/i.test(t) && seen(e)) { e.setAttribute('data-rory-open', buttons.length); buttons.push(t); }
    }
    for (const e of root.querySelectorAll('*')) if (e.shadowRoot) walk(e.shadowRoot);
  };
  walk(document);
  return {url: location.href, visible: document.visibilityState === 'visible', front: document.hasFocus(), area: innerWidth * innerHeight, fields: out, buttons};
})()
"""
# The marked element, wherever it is (querySelector does not look into shadow roots).
_GET = ("const get = (root, s) => { let e = root.querySelector(s); if (e) return e; for (const h of root.querySelectorAll('*')) "
        "if (h.shadowRoot && (e = get(h.shadowRoot, s))) return e; return null; };")


class PageFields:
    """The visible pages behind a DevTools port. Text goes in the way typing does, without the keyboard."""

    checks = True

    def __init__(self, port: int):
        self.port, self.pages, self.at = port, [], {}

    def look(self) -> dict | None:
        from voicepilot.integrations.browser_cdp import Page

        self.close()
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=2) as r:
            targets = [t for t in json.loads(r.read()) if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
        found, fields, buttons = [], [], []
        for t in targets:
            if t.get("title") == "SharedJSContext" or str(t.get("title")).startswith("notificationtoasts"):
                continue
            try:
                page = Page(t["webSocketDebuggerUrl"])
                self.pages.append(page)
                seen = page.eval(_JS)
            except (OSError, RuntimeError, TimeoutError) as error:
                log.debug("fields: %s can't be read: %s", t.get("title"), error)
                continue
            if seen and seen["visible"] and seen["area"] > 10_000:
                found.append((page, seen))
        # the page with the cursor first, then a web page inside Steam, then Steam's frame around it
        found.sort(key=lambda p: (not p[1]["front"], not str(p[1]["url"]).startswith("http")))
        for page, seen in found:
            for f in seen["fields"]:
                self.at[len(fields)] = (page, f["n"])
                fields.append(Field(**{**f, "n": len(fields), "focused": f["focused"] and seen["front"],
                                       "page": not str(seen["url"]).startswith("about:")}))
            buttons += [(page, i) for i in range(len(seen["buttons"]))]
        self.buttons = buttons
        return {"fields": fields, "url": next((s["url"] for _p, s in found if str(s["url"]).startswith("http")), "")} if found else None

    def press_search(self) -> bool:
        if not self.buttons:
            return False
        page, i = self.buttons[0]
        return bool(page.eval(f"(() => {{ {_GET} const e = get(document, '[data-rory-open=\"{i}\"]'); if (!e) return false; e.click(); return true; }})()"))

    def focus(self, f: Field) -> bool:
        page, i = self.at[f.n]
        return bool(page.eval(f"(() => {{ {_GET} const e = get(document, '[data-rory-field=\"{i}\"]'); if (!e) return false; e.scrollIntoView({{block: 'nearest'}}); "
                              "e.focus(); return (e.getRootNode().activeElement || document.activeElement) === e && e.type !== 'password'; })()"))

    def read(self, f: Field) -> str | None:
        page, i = self.at[f.n]
        return page.eval(f"(() => {{ {_GET} const e = get(document, '[data-rory-field=\"{i}\"]'); return !e || e.type === 'password' ? null : "
                         "String(e.value !== undefined ? e.value : e.innerText || ''); })()")

    def edit(self, f: Field, mode: str, text: str, old: str | None) -> None:
        page, _i = self.at[f.n]
        if mode == "delete_word":
            text = (old or "").rstrip().rpartition(" ")[0]
        if mode != "type":
            page.eval("document.execCommand('selectAll')")
            if not text or mode == "clear":
                page.eval("document.execCommand('delete')")
                return
        elif old:  # add at the end, not where the cursor happens to be
            page.eval("(() => { let e = document.activeElement; while (e && e.shadowRoot) e = e.shadowRoot.activeElement; if (e && e.setSelectionRange && /^(text|search|url|tel|textarea)$/.test(e.type)) "
                      "e.setSelectionRange(e.value.length, e.value.length); })()")
        page.send("Input.insertText", {"text": text})

    def enter(self, f: Field) -> None:
        page, _i = self.at[f.n]
        for kind in ("keyDown", "keyUp"):
            page.send("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13,
                                                 "text": "\r" if kind == "keyDown" else ""})

    def close(self) -> None:
        for p in self.pages:
            p.close()
        self.pages, self.at, self.buttons = [], {}, []


# ---- the accessibility bus ----------------------------------------------------------------------------------------

# Runs in its own process for as long as one request needs it: the library may hang with a misbehaving app.
_HELPER = r'''
import json, re, sys
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A
A.init(); A.set_timeout(1500, 1500)
S, R, T, O = A.StateType, A.Role, A.CollectionMatchType, A.CollectionSortOrder
held, press = [], []
def has(o, s):
    try: return o.get_state_set().contains(s)
    except Exception: return False
def kids(o):
    for i in range(min(o.get_child_count(), 200)):
        try: c = o.get_child_at_index(i)
        except Exception: c = None
        if c is not None: yield c
def match(win, states, roles, most):
    rule = A.MatchRule.new(A.StateSet.new(states), T.ALL, {}, T.NONE, roles, T.ANY if roles else T.NONE, [], T.NONE, False)
    try: return list(win.get_collection_iface().get_matches(rule, O.CANONICAL, most, True) or [])
    except Exception: return None
def walk(win, want, most=4000):
    stack, out = [win], []
    while stack and most:
        o = stack.pop(); most -= 1
        try:
            if want(o): out.append(o)
            stack.extend(reversed(list(kids(o))))
        except Exception: pass
    return out
def text(o):
    try: return A.Text.get_text(o, 0, min(A.Text.get_character_count(o), 20001)).replace("\ufffc", "")
    except Exception: return None
def front():
    for app in kids(A.get_desktop(0)):
        for win in kids(app):
            if has(win, S.ACTIVE): return app, win
    return None, None
def look():
    held.clear(); press.clear()
    app, win = front()
    if win is None: return {"known": False}
    fields = match(win, [S.EDITABLE, S.SHOWING], [], 60)
    if fields is None: fields = walk(win, lambda o: has(o, S.EDITABLE) and has(o, S.SHOWING))
    docs = []
    for o in (match(win, [S.SHOWING], [R.PASSWORD_TEXT, R.TERMINAL, R.DOCUMENT_WEB], 15) or []):
        if o.get_role() == R.DOCUMENT_WEB: docs.append(o)
        elif o not in fields: fields.append(o)
    try: size = win.get_component_iface().get_extents(A.CoordType.WINDOW)
    except Exception: size = None
    out = {"known": True, "app": app.get_name() or "", "title": win.get_name() or "", "fields": [], "buttons": [], "url": ""}
    for d in docs:
        for key in ("DocURL", "URI"):
            try: out["url"] = out["url"] or d.get_document_attribute_value(key) or ""
            except Exception: pass
    for o in fields:
        role = o.get_role()
        try: at = dict(o.get_attributes() or {})
        except Exception: at = {}
        try: e = o.get_component_iface().get_extents(A.CoordType.WINDOW)
        except Exception: e = None
        name = " ".join((o.get_name() or at.get("placeholder") or at.get("placeholder-text") or o.get_description() or "").split())[:80]
        secret = role == R.PASSWORD_TEXT or at.get("text-input-type") == "password"
        held.append(o)
        out["fields"].append({"n": len(held) - 1, "name": name, "focused": has(o, S.FOCUSED), "password": secret, "terminal": role == R.TERMINAL,
            "search": bool(re.search(r"search|query|\bq\b", " ".join([name, at.get("html-input-name", ""), at.get("id", ""), at.get("xml-roles", ""), at.get("text-input-type", "")]), re.I)),
            "page": not docs or "tag" in at, "text": None if secret else text(o),
            "x": (e.x / size.width) if e and size and size.width else 0, "y": (e.y / size.height) if e and size and size.height else 0,
            "w": (e.width / size.width) if e and size and size.width else 0})
    if not any(f["page"] and not f["password"] for f in out["fields"]):
        for o in match(win, [S.SHOWING], [R.PUSH_BUTTON, R.TOGGLE_BUTTON, R.LINK], 400) or []:
            if re.match(r"\W*(open )?search\b", o.get_name() or "", re.I): press.append(o); out["buttons"].append(o.get_name()[:40])
    return out
for line in sys.stdin:
    try:
        do, arg = json.loads(line)
        if do == "look": r = look()
        elif do == "focus": held[arg].get_component_iface().grab_focus(); r = True
        elif do == "focused": r = has(held[arg], S.FOCUSED)
        elif do == "read": r = None if held[arg].get_role() == R.PASSWORD_TEXT else text(held[arg])
        elif do == "press": r = bool(press[arg].get_action_iface().do_action(0))
    except Exception as error: r = {"error": str(error)[:200]}
    print(json.dumps(r), flush=True)
'''


class TreeFields:
    """What the window in front tells a screen reader. Typed with the virtual keyboard, once the field has the cursor."""

    checks = True

    def __init__(self):
        from voicepilot.integrations import a11y

        if not a11y.alive():
            raise RuntimeError(a11y.GONE)
        self.proc = subprocess.Popen([sys.executable, "-I", "-c", _HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True)

    def _ask(self, do: str, arg=None, timeout: float = 5.0):
        import select

        self.proc.stdin.write(json.dumps([do, arg]) + "\n")
        self.proc.stdin.flush()
        if not select.select([self.proc.stdout], [], [], timeout)[0]:
            self.close()
            raise TimeoutError("the accessibility bus did not answer")
        out = json.loads(self.proc.stdout.readline() or '{"error": "the helper ended"}')
        if isinstance(out, dict) and "error" in out:
            raise RuntimeError(out["error"])
        return out

    def look(self) -> dict | None:
        seen = self._ask("look")
        if not seen.get("known"):
            return None
        self.buttons = seen["buttons"]
        return {"fields": [Field(**f) for f in seen["fields"]], "url": seen["url"], "app": seen["app"]}

    def press_search(self) -> bool:
        return bool(self.buttons) and bool(self._ask("press", 0))

    def focus(self, f: Field) -> bool:
        if not f.focused:
            self._ask("focus", f.n)
        for _ in range(10):
            if self._ask("focused", f.n):
                return True
            time.sleep(0.05)
        return False

    def read(self, f: Field) -> str | None:
        return self._ask("read", f.n)

    def edit(self, f: Field, mode: str, text: str, old: str | None) -> None:
        from voicepilot.integrations import input_tools as keys

        if mode in ("replace", "clear") and old:
            keys.keyboard_press("ctrl+a")
            keys.keyboard_press("backspace")
        elif mode == "delete_word" and old:
            keys.keyboard_press("ctrl+backspace")
        elif mode == "type" and old and not f.focused and not f.terminal:
            keys.keyboard_press("ctrl+end")
        if mode in ("type", "replace"):
            keys.keyboard_type(text)

    def enter(self, _f: Field) -> None:
        from voicepilot.integrations import input_tools as keys

        keys.keyboard_press("enter")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


# ---- choosing ------------------------------------------------------------------------------------------------------

def _tokens(text: str) -> set[str]:
    return set(re.findall(r"\w+", str(text or "").lower())) - {"field", "box", "bar", "input", "text", "the", "a", "in", "my", "on", "for"}


def choose(fields: list[Field], named: str = "", searching: bool = False) -> tuple[Field | None, str]:
    """(the field to use, a question). The question is only asked when two fit equally well."""
    named = " ".join(str(named or "").split())
    pool = [f for f in fields if not f.password]
    want = _tokens(named)
    secret = next((f for f in fields if f.password), None)
    if want & {"password", "passcode", "pin"} or not pool or secret and secret.page and not any(f.page for f in pool):
        return secret, ""  # refused later, with the reason; its words must not land in the address bar either
    if want & {"address", "url"}:
        bar = next((f for f in pool if not f.page), None)
        if bar:
            return bar, ""
    inside = [f for f in pool if f.page]
    pool = inside or pool  # the browser's address bar only counts when the page has nothing
    if want:
        fit = {f.n: len(want & _tokens(f.name)) / len(want) for f in pool}
        best = max(fit.values())
        hits = [f for f in pool if fit[f.n] == best]
        if best >= 0.5:
            if len(hits) > 1 and hits[0].name == hits[1].name:
                return next((f for f in hits if f.focused), hits[0]), ""
            return (hits[0], "") if len(hits) == 1 else (None, _which(hits))
        if _SEARCH.search(named):
            searching = True
        elif len(pool) > 1 and not any(f.focused for f in pool):
            return None, _which(pool)
    search = [f for f in pool if f.search]
    if searching and search:
        return next((f for f in search if f.focused), _widest(search)), ""
    active = next((f for f in pool if f.focused), None)
    if active or len(pool) == 1:
        return active or pool[0], ""
    if search:
        return _widest(search), ""
    top = sorted(pool, key=lambda f: -f.w)
    if top[0].w > 1.3 * top[1].w or not (top[0].name and top[1].name):
        return top[0], ""
    return None, _which(pool)


def _widest(fields: list[Field]) -> Field:
    return max(fields, key=lambda f: (round(f.w, 2), -f.y))


def _which(fields: list[Field]) -> str:
    names = list(dict.fromkeys(f.name for f in fields if f.name))[:3]
    return "Which field: " + (", ".join(names[:-1]) + " or " + names[-1] if len(names) > 1 else "say its name") + "?"


# ---- doing it ------------------------------------------------------------------------------------------------------

def _sources() -> list:
    """What can report the fields of the app in front, best first."""
    from voicepilot.control import session
    from voicepilot.integrations import browser_cdp, input_tools

    cls = str((input_tools.focused_window() or {}).get("cls") or "").lower()
    out = []
    if session.session() == "gamescope" or "steam" in cls and not cls.startswith("steam_app"):
        out.append(lambda: PageFields(STEAM_PORT))
    elif input_tools._BROWSERS.search(cls) and browser_cdp.running() and _own_browser():
        out.append(lambda: PageFields(browser_cdp.PORT))
    if session.session() != "gamescope":
        out.append(TreeFields)
    return out


def _own_browser() -> bool:
    from voicepilot.core import config

    return str(config.load().get("browser") or "regular") == "rory"


def _arrived(seen: dict) -> bool:
    """False while the site that was just opened is not there yet."""
    if not _expect:
        return True
    if time.monotonic() > _expect["until"] or _host(seen.get("url", "")) == _expect["host"]:
        _expect.clear()
        return True
    return False


def _find(source, named: str, searching: bool) -> tuple[Field | None, str, list]:
    """Look until a field is there: a page may still be loading, or its search may hide behind a button."""
    from voicepilot.core.tasks import current_token

    end, pressed, f = time.monotonic() + WAIT_S, False, None
    while True:
        seen = source.look()
        if seen is None:
            return None, "", []
        fields = seen["fields"]
        if _arrived(seen):
            f, question = choose(fields, named, searching)
            hidden = f is not None and not f.page and source.buttons
            if (f is not None or question) and not hidden:
                return f, question, fields
            if not pressed and source.press_search():
                pressed = True
            elif hidden and pressed or not seen.get("url") and not pressed:
                return f, question, fields  # no page that could still be loading
        if time.monotonic() > end:
            return f, "", fields  # the address bar, when the page shows no field at all
        current_token().sleep(0.3)


def _write_with(source, named: str, text: str, mode: str, submit: bool) -> dict | None:
    """None: this source knows of no field here, so the next one may look."""
    f, question, _fields = _find(source, named, submit)
    if question:
        return {"ok": False, "ask": question, "reason": f"two fields fit. Ask the user: {question}"}
    if f is None:
        return None
    if f.search and submit and mode == "type":
        mode = "replace"  # a new search takes the place of the last one
    no = text_focus.refuse({"known": True, "password": f.password, "terminal": f.terminal, "text_field": True, "text": f.text}
                           if f.text is not None or f.password or f.terminal else {"known": True, "text_field": True}, mode)
    if no:
        return no
    if not source.focus(f):
        return None
    old = f.text
    source.edit(f, mode, text, old)
    now = None
    for _ in range(12):
        now = source.read(f)
        if old is None or _good(mode, old, text, now, f.search):
            break
        time.sleep(0.08)
    else:
        return {"ok": False, "field": f.name, "reason": "the text in the field is not what it should be now", "typed_something": True}
    out = {"ok": True, "field": f.name, "mode": mode, "submitted": False, "verified": True if old is not None else None,
           **({"typed": text} if mode in ("type", "replace") else {})}
    if submit:
        source.enter(f)
        out["submitted"] = True
    elif old is not None:
        text_focus.remember(old)
    return out


def _good(mode: str, old: str, text: str, now: str | None, search: bool) -> bool:
    if mode == "replace" and search and now is not None:  # a search field may complete the words by itself
        return text_focus._squash(now).startswith(text_focus._squash(text))
    if mode == "type" and now is not None:
        return text_focus._squash(old + text) in text_focus._squash(now) or text_focus._good(mode, old, text, now)
    return text_focus._good(mode, old, text, now)


def _by_picture(named: str, text: str, mode: str, submit: bool) -> dict | None:
    """The hint in the box is on the screen, or the vision model finds the box. A click has to change something there."""
    from voicepilot.control.uinput import devices
    from voicepilot.integrations import input_tools, ui
    from voicepilot.perceive import ocr

    obs = ui._observe()
    hint = named or "search"
    spots = []
    words = [w for w in obs.words if len(w.text) < 45 and (_tokens(hint) & _tokens(w.text) or not named and _SEARCH.search(w.text))]
    for w in sorted(words, key=lambda w: (len(w.text.split()) > 6, w.cy))[:2]:
        spots.append((w.cx, w.cy))
    if not spots:
        spots = [(x, y) for x, y, _n in ui._grounded(obs, f"the text input field{f' called {named}' if named else ', a search box if there is one'}")]
    for x, y in spots:
        devices.click(x, y)
        time.sleep(0.35)
        after = ui._observe()
        if not after.differs(obs, (x, y)):
            continue
        field = text_focus.focused()
        no = text_focus.refuse(field, "type")
        if no and no.get("secret"):
            return no
        if no:
            obs = after
            continue
        if mode == "replace" or submit:  # it was the search field that was looked for, so its old words may go
            input_tools.keyboard_press("ctrl+a")
        input_tools.keyboard_type(text)
        time.sleep(0.4)
        seen = ocr.find(ui._observe().words, text[:30]) is not None
        if not seen:
            return {"ok": False, "reason": "I typed it, but I can't see it on the screen", "typed_something": True}
        if submit:
            input_tools.keyboard_press("enter")
        return {"ok": True, "field": named, "typed": text, "mode": mode, "submitted": bool(submit), "verified": True}
    return None


@tool("text_edit", "input", "Find the text field on the page or app in front and type into it, replace or clear its text, or "
      "delete the last word. field = its name, only if the user said it.",
      {"text": {"type": "string"}, "field": {"type": "string"}, "mode": {"type": "string", "enum": list(text_focus.MODES)},
       "submit": {"type": "boolean"}}, [], permission="reversible")
def write(text: str = "", field: str = "", mode: str = "type", submit: bool = False) -> dict:
    from voicepilot.skills import games

    mode, text = mode or "type", str(text or "")
    if mode not in text_focus.MODES:
        return {"ok": False, "error": f"mode must be one of {', '.join(text_focus.MODES)}"}
    if mode in ("type", "replace") and not text.strip():
        return {"ok": False, "error": "nothing to type"}
    text_focus.remember(None)
    if _game_in_front(games.running()):  # games report nothing: only plain typing where the cursor is
        return text_focus.text_edit(text, mode, submit)
    for make in _sources():
        source = None
        try:
            source = make()
            done = _write_with(source, field, text, mode, submit)
        except Cancelled:
            raise
        except (OSError, RuntimeError, ValueError, TimeoutError) as error:
            log.info("fields: %s could not be used: %s", type(source).__name__, error)
            done = None
        finally:
            if source is not None:
                source.close()
        if done is not None:
            return done
    if mode in ("type", "replace"):
        done = _by_picture(field, text, mode, submit)
        if done is not None:
            return done
    return {"ok": False, "reason": f"I can't find the field {field}" if field else "I can't find a text field here"}


def _game_in_front(running: list) -> bool:
    from voicepilot.agent import priority, state

    return bool(running) and priority.front(state.snapshot()) == "game"
