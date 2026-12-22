"""Steam's own interface as data: read every control on the visible page, act on it exactly.

Big Picture (and Game Mode, which is the same UI) is a web page reachable over Steam's debug
port. Its class names are scrambled, but controls carry ARIA roles: checkbox (toggles), radio
(choices such as startup movies), combobox (dropdowns, current value as text), slider, button,
tab, plus heading rows for sections. snapshot() lists them with labels and state, numbered;
act() clicks / toggles / picks a dropdown option / sets a slider by that number. No
screenshots, no OCR, no guessing at coordinates.

crawl_settings() walks every settings tab once and stores the catalog (tab -> sections and
controls) in ~/.local/share/voice-pilot/steam_settings.json, so the planner knows that
"boot screen" lives in Customization -> Startup Movie without opening anything.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time

from voicepilot.core import config
from voicepilot.skills import steamui

log = logging.getLogger("voicepilot")

MAIN_TITLES = ("Steam Big Picture Mode", "Steam")
CATALOG = os.path.join(config.HOME, ".local", "share", "voice-pilot", "steam_settings.json")

# Pages reachable from Big Picture's main menu (Power is deliberately left out).
PAGES = {
    "home": "/library/home", "library": "/library", "store": "/steamweb", "friends": "/friends",
    "chat": "/friends", "media": "/media", "screenshots": "/media", "recordings": "/media",
    "downloads": "/downloads", "settings": "/settings",
}

_SNAPSHOT_JS = r"""
(() => {
  const vis = (e) => !!(e && e.offsetParent !== null && e.getClientRects().length);
  const firstLine = (t) => (t || '').split('\n').map(s => s.trim()).filter(Boolean)[0] || '';
  const lines = (t) => (t || '').split('\n').map(s => s.trim()).filter(Boolean);
  // Markers from an earlier snapshot must never be acted on: clear them all first.
  document.querySelectorAll('[data-rory]').forEach(e => e.removeAttribute('data-rory'));
  const options = [...document.querySelectorAll('[role=option]')].filter(vis);
  if (options.length) {
    options.forEach((e, i) => e.setAttribute('data-rory', 'o' + i));
    return { mode: 'menu', items: options.map((e, i) => ({ id: 'o' + i, role: 'option',
      label: firstLine(e.innerText), on: e.getAttribute('aria-selected') === 'true' })) };
  }
  const bodies = [...document.querySelectorAll('.DialogBody')].filter(vis);
  const visDlg = bodies.find(b => b.closest('.ModalOverlayContent')) || bodies[0];
  const dlgText = visDlg ? (visDlg.innerText || '') : '';
  const powerDlg = /suspend system|turn off system|restart system|exit steam/i.test(dlgText);
  const dialogRoot = visDlg && (visDlg.parentElement || visDlg);
  const root = (visDlg && !powerDlg) ? dialogRoot : (document.querySelector('[role=main]') || document.body);
  const sel = '[role=checkbox],[role=radio],[role=switch],[role=combobox],[role=slider],[role=button],' +
              '[role=tab],[role=link],[role=menuitem],button,input,[role=heading],.DialogButton';
  const all = [...root.querySelectorAll(sel)].filter(vis);
  for (const e of document.querySelectorAll('input[type=search], input[placeholder], textarea')) {
    if (vis(e) && !all.includes(e)) all.push(e);
  }
  const tabs = [...document.querySelectorAll('.PageListColumn [role=tab]')].filter(vis);
  const out = [];
  let section = '';
  let n = 0;
  for (const e of all) {
    const role = e.getAttribute('role') || (e.tagName === 'INPUT' ? 'input' : 'button');
    if (role === 'heading') { section = firstLine(e.innerText); continue; }
    if (all.some(o => o !== e && e.contains(o) && o.getAttribute('role') !== 'heading')) continue;
    let label = e.getAttribute('aria-label') || firstLine(e.innerText);
    let value = '';
    let desc = '';
    if (e.tagName === 'INPUT' || e.tagName === 'TEXTAREA') {
      label = label || e.getAttribute('placeholder') || e.getAttribute('type') || 'Search';
      value = e.value || '';
    }
    if (role === 'combobox') { value = label; label = ''; }
    if (!label || role === 'combobox' || role === 'checkbox' || role === 'switch' || role === 'slider' || role === 'radio') {
      let p = e.parentElement;
      for (let i = 0; i < 6 && p && p !== root; i++, p = p.parentElement) {
        const ls = lines(p.innerText).filter(s => s !== value);
        if (ls.length) { label = label || ls[0]; desc = ls.slice(1, 2).join(' '); break; }
      }
    }
    if (!label && !value) continue;
    if (/^\d{1,2}:\d{2}\s*(AM|PM)?$/i.test(label)) continue;
    const id = 'c' + (n++);
    e.setAttribute('data-rory', id);
    const item = { id, role, label: label.slice(0, 60), section: section.slice(0, 40) };
    if (role === 'button') {  // the row a "Manage" or "Edit" button belongs to
      let p = e.parentElement;
      for (let i = 0; i < 5 && p && p !== root; i++, p = p.parentElement) {
        const ls = lines(p.innerText).filter(s => s !== label);
        if (ls.length) { if (ls.length < 5) item.row = ls[0].slice(0, 50); break; }
      }
    }
    if (value) item.value = value.slice(0, 40);
    if (desc && desc.length < 90) item.desc = desc;
    const checked = e.getAttribute('aria-checked');
    if (checked !== null) item.on = checked === 'true';
    if (role === 'slider') {
      item.value = e.getAttribute('aria-valuenow') || '';
      item.min = e.getAttribute('aria-valuemin'); item.max = e.getAttribute('aria-valuemax');
    }
    out.push(item);
  }
  return { mode: 'page', items: out.slice(0, 140),
           tabs: tabs.map(t => ({ label: firstLine(t.innerText), on: t.getAttribute('aria-selected') === 'true' })) };
})()
"""

_ACT_JS = r"""
((id, action, value) => {
  const hits = [...document.querySelectorAll('[data-rory="' + id + '"]')]
    .filter(x => x.offsetParent !== null && x.getClientRects().length);
  if (hits.length !== 1) return hits.length ? 'ambiguous' : 'missing';
  const e = hits[0];
  e.scrollIntoView({ block: 'center' });
  if (action === 'type') {
    e.focus();
    const proto = e.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value');
    if (setter && setter.set) setter.set.call(e, value);
    else e.value = value;
    e.dispatchEvent(new Event('input', { bubbles: true }));
    e.dispatchEvent(new Event('change', { bubbles: true }));
    return 'ok';
  }
  if (action === 'slider') {
    const r = e.getBoundingClientRect();
    const min = parseFloat(e.getAttribute('aria-valuemin') || '0'), max = parseFloat(e.getAttribute('aria-valuemax') || '100');
    const f = Math.max(0, Math.min(1, (parseFloat(value) - min) / ((max - min) || 1)));
    const x = r.left + 2 + f * (r.width - 4), y = r.top + r.height / 2;
    for (const type of ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'])
      e.dispatchEvent(new (type.startsWith('pointer') ? PointerEvent : MouseEvent)(type, { bubbles: true, clientX: x, clientY: y, button: 0 }));
    return 'ok ' + (e.getAttribute('aria-valuenow') || '');
  }
  // Big Picture panels react to their React handlers (what the controller's A button calls);
  // a DOM click() is ignored by many of them.
  const key = Object.keys(e).find(k => k.startsWith('__reactProps'));
  const props = key ? e[key] : null;
  const evt = { type: 'click', currentTarget: e, target: e, detail: {}, button: 0,
                preventDefault() {}, stopPropagation() {}, nativeEvent: {} };
  if (props && typeof props.onActivate === 'function') { props.onActivate(evt); return 'ok'; }
  if (props && typeof props.onClick === 'function') { props.onClick(evt); return 'ok'; }
  e.click();
  return 'ok';
})
"""


def _main_page() -> dict | None:
    pages = steamui._pages()
    for title in MAIN_TITLES:
        page = next((p for p in pages if p.get("title") == title), None)
        if page:
            return page
    return None


def _run(expression: str, timeout: float = 4.0):
    page = _main_page()
    if page is None:
        raise RuntimeError("Steam's interface is not reachable (is Steam running in Big Picture or Game Mode?)")
    return asyncio.run(steamui._eval(page["webSocketDebuggerUrl"], expression, timeout=timeout))


def available() -> bool:
    return _main_page() is not None


def snapshot() -> dict:
    data = _run(_SNAPSHOT_JS) or {}
    data["route"] = steamui.current_route() or ""
    return data


def listing(snap: dict) -> str:
    """Compact numbered text for a language model."""
    out = []
    if snap.get("mode") == "menu":
        out.append("A dropdown list is open. Options:")
    elif snap.get("route"):
        out.append(f"Steam page: {snap['route']}")
    if snap.get("tabs"):
        out.append("Tabs: " + ", ".join(f"[{t['label']}]" if t.get("on") else t["label"] for t in snap["tabs"]))
    section = None
    for item in snap.get("items") or []:
        if item.get("section") and item["section"] != section:
            section = item["section"]
            out.append(f"— {section}")
        state = ""
        if "on" in item:
            state = " (ON)" if item["on"] else " (off)"
        if item.get("value") and item["role"] in ("combobox", "slider", "input"):
            state += f" = {item['value']}" + (f" [{item.get('min')}..{item.get('max')}]" if item["role"] == "slider" else "")
        desc = f" — {item['desc']}" if item.get("desc") else ""
        out.append(f"{item['id']}: {item['role']} \"{item['label']}\"{state}{desc}")
    return "\n".join(out)


def act(item_id: str, action: str = "click", value: str = "") -> str:
    return str(_run(f"({_ACT_JS})({json.dumps(item_id)}, {json.dumps(action)}, {json.dumps(str(value))})"))


def choose(label: str) -> bool:
    """Pick an option in an open dropdown by its text."""
    snap = snapshot()
    if snap.get("mode") != "menu":
        return False
    want = label.strip().lower()
    for item in snap["items"]:
        if item["label"].strip().lower() == want:
            return act(item["id"]).startswith("ok")
    for item in snap["items"]:
        if want in item["label"].lower():
            return act(item["id"]).startswith("ok")
    return False


def back() -> bool:
    script = """(() => { try { SteamUIStore.WindowStore.GamepadUIMainWindowInstance.m_history.goBack(); return true; }
                       catch (e) { return false; } })()"""
    return any(value is True for value in steamui.evaluate(script))


MENU = {"home": "Home", "library": "Library", "store": "Store", "friends": "Friends & Chat",
        "chat": "Friends & Chat", "media": "Media", "screenshots": "Media", "recordings": "Media",
        "downloads": "Downloads", "settings": "Settings"}


def go(page: str) -> bool:
    """Open a main page (home, library, store, friends, media, downloads, settings) or a route.
    Main pages are opened through Big Picture's own menu entries (never Power)."""
    if page.startswith("/"):
        return steamui.navigate(page)
    label = MENU.get(page.strip().lower())
    if not label:
        return False
    menu = next((p for p in steamui._pages() if p.get("title", "").startswith("MainMenu")), None)
    if menu is None:
        return steamui.navigate(PAGES[page.strip().lower()])
    script = f"""(() => {{
      const want = {json.dumps(label)};
      const item = [...document.querySelectorAll('[role=menuitem]')].find(e => (e.innerText || '').trim() === want);
      if (!item) return false;
      item.click();
      return true;
    }})()"""
    ok = bool(asyncio.run(steamui._eval(menu["webSocketDebuggerUrl"], script, timeout=4)))
    if ok:
        time.sleep(0.5)
    return ok


_DIALOG_JS = r"""(() => { const vis = e => !!(e && e.getClientRects().length);
  const d = [...document.querySelectorAll('.ModalOverlayContent.active')].find(vis);
  return d ? (d.innerText || '').slice(0, 400) : null; })()"""


def dialog_text() -> str | None:
    """The text of the dialog that lies over the page, or None. The page's own content is no dialog."""
    value = _run(_DIALOG_JS)
    return value if isinstance(value, str) else None


def dismiss_dialog() -> bool:
    """Close a leftover dialog (proxy, etc.): Cancel or Close if it has one, else Back. Never Power, never OK."""
    if dialog_text() is None:
        return False
    items = snapshot().get("items") or []
    leave = next((i for i in items if (i.get("label") or "").strip().lower() in ("cancel", "close", "not now")), None)
    if not (leave and act(leave["id"]).startswith("ok")):
        back()
    _until(lambda: dialog_text() is None, 1.5)
    return True


def _until(true, seconds: float, step: float = 0.1) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if true():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(step)


def nested_name(item: dict) -> str:
    """What a submenu is called: its button, or the row it belongs to when the button only says "Manage"."""
    label, row = (item.get("label") or "").strip(), (item.get("row") or "").strip()
    return row if row and _GENERIC.match(label) else label


def open_nested(label: str) -> bool:
    """Open a submenu or dialog of the settings tab that is open. True only when something opened."""
    want = (label or "").strip().lower()
    items = [i for i in snapshot().get("items") or [] if i.get("role") in ("button", "link")]
    item = next((i for i in items if want and want in ((i.get("label") or "").strip().lower(), nested_name(i).lower())), None)
    if item is None:
        item = next((i for i in items if want and want in nested_name(i).lower()), None)
    return item is not None and _open_item(item)


def _open_item(item: dict) -> bool:
    before = (steamui.current_route(), dialog_text(), _heading())
    if not act(item["id"]).startswith("ok"):
        return False
    return _until(lambda: (steamui.current_route(), dialog_text(), _heading()) != before, 2.5, 0.15)


def _heading() -> str:
    """The first headings and the number of controls: enough to see that a page without its own route opened."""
    return str(_run("""(() => { const vis = e => !!(e && e.getClientRects().length);
      const h = [...document.querySelectorAll('[role=heading]')].filter(vis).map(e => (e.innerText || '').split('\\n')[0]);
      return h.slice(0, 3).join('|') + '#' + document.querySelectorAll('[role=checkbox],[role=combobox],[role=slider]').length; })()"""))


def tab_from_route(route: str = "") -> str:
    """Settings tab name for a Steam route, including nested pages under that tab."""
    route = route or steamui.current_route() or ""
    if not route.startswith("/settings"):
        return ""
    best = ""
    best_len = 0
    for tab in load_catalog().get("tabs") or []:
        tab_route = str(tab.get("route") or "")
        label = str(tab.get("label") or "")
        if tab_route and (route == tab_route or route.startswith(tab_route.rstrip("/") + "/")):
            if len(tab_route) > best_len:
                best, best_len = label, len(tab_route)
    if best:
        return best
    slug = route.rstrip("/").split("/")[-1].replace("-", " ").replace("_", " ")
    for tab in load_catalog().get("tabs") or []:
        label = str(tab.get("label") or "")
        if label.lower() == slug or label.lower().replace(" & ", " ") == slug:
            return label
    return ""


def on_settings_tab(label: str) -> bool:
    want = (label or "").strip().lower()
    if not want:
        return False
    current = tab_from_route().lower()
    if current == want:
        return True
    route = (steamui.current_route() or "").lower()
    compact = re.sub(r"[^a-z0-9]+", "", want)
    return bool(compact) and compact in re.sub(r"[^a-z0-9]+", "", route)


def restore_settings(tab: str, nested: str = "") -> bool:
    """Return to a settings tab (and nested page) after a click left that context."""
    dismiss_dialog()
    route = steamui.current_route() or ""
    if route.startswith("/settings/") and route.count("/") > 2:
        back()
        time.sleep(0.3)
        dismiss_dialog()
    if not open_settings_tab(tab):
        return False
    if nested:
        snap = snapshot()
        still_parent = any(nested.strip().lower() in ((i.get("label") or "").strip().lower(), nested_name(i).lower())
                           and i.get("role") in ("button", "link") for i in snap.get("items") or [])
        if still_parent and not open_nested(nested):
            return False
    return True


def refresh_tab(label: str) -> None:
    """Update one catalog tab from the live page after downloads or nested changes."""
    catalog = load_catalog()
    tabs = catalog.get("tabs") or []
    snap = snapshot()
    live = _controls_from(snap)
    if not live:
        return
    for tab in tabs:
        if str(tab.get("label") or "").lower() != (label or "").strip().lower():
            continue
        nested = [c for c in tab.get("controls") or [] if c.get("nested")]
        tab["controls"] = live + nested
        tab["route"] = snap.get("route") or tab.get("route") or ""
        try:
            with open(CATALOG, "w", encoding="utf-8") as handle:
                json.dump(catalog, handle, indent=1)
        except OSError:
            log.exception("steam catalog refresh failed")
        return


def selected_tab() -> str:
    """The settings tab that is open now, as Steam marks it."""
    return str(_run("""(() => { const t = [...document.querySelectorAll('.PageListColumn [role=tab]')]
      .find(t => t.offsetParent && t.getAttribute('aria-selected') === 'true'); return t ? t.innerText.trim() : ''; })()""") or "")


def settings_tabs() -> list[str]:
    return [str(t) for t in _run("""[...document.querySelectorAll('.PageListColumn [role=tab]')]
      .filter(t => t.offsetParent).map(t => (t.innerText || '').trim())""") or []]


def open_settings_tab(label: str) -> bool:
    """Open a settings tab by its visible name (Customization, Display, …). True only when Steam shows it."""
    dismiss_dialog()
    if not (steamui.current_route() or "").startswith("/settings") or not settings_tabs():
        steamui.navigate("/settings")
        if not _until(settings_tabs, 4.0):
            return False
    want = label.strip().lower()
    names = settings_tabs()
    name = next((t for t in names if t.lower() == want), None) or next((t for t in names if want in t.lower()), None)
    if name is None:
        return False
    for _ in range(2):
        _run(f"""(() => {{ const t = [...document.querySelectorAll('.PageListColumn [role=tab]')]
          .find(t => t.offsetParent && t.innerText.trim() === {json.dumps(name)}); if (t) t.click(); return !!t; }})()""")
        if _until(lambda: selected_tab() == name and (steamui.current_route() or "") != "/settings", 2.0):
            time.sleep(0.25)  # its controls are drawn a moment after the tab is marked
            return True
    return selected_tab() == name


def fill_search(text: str) -> bool:
    """Put text into the search field of Steam's search page, as typing does."""
    script = """(() => { const f = [...document.querySelectorAll('input')].find(e => e.offsetParent && e.type !== 'checkbox');
      if (!f) return null; f.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(f, %s);
      f.dispatchEvent(new Event('input', {bubbles: true})); return f.value; })()""" % json.dumps(text)
    return _until(lambda: _run(script) == text, 3.0, 0.3)


# ---- settings catalog --------------------------------------------------------------
_SKIP_NESTED = re.compile(
    r"\b(delete|remove|forget|reset|factory|sign out|log out|uninstall|power|points shop|faq|"
    r"offline mode|add controller|add game|pair steam link|check for updates|diagnostics|"
    r"create report|third-party|licenses|visit the)\b",
    re.I,
)
# Buttons that lead to another page or dialog, by what such buttons are called; everything else (Run, Apply, Reset) acts.
_NESTED = re.compile(r"\b(details|advanced|configure|manage|management|preferences|settings|view|adjust|edit|customi[sz]e|"
                     r"calibrat\w*|other network|show notification toasts|set\.\.\.)", re.I)
_GENERIC = re.compile(r"^(details|configure|manage|edit|set\.\.\.|view|customi[sz]e)$", re.I)


# Steam's own status bar and web view, seen when a submenu has nothing of its own to read.
_TOP_BAR = re.compile(r"^(controller details|update available|view notifications|internet settings|view account|"
                      r"search for games or profiles.*|https?://.*|.* hdmi/dp audio)$", re.I)
# Controls whose text on the page isn't their name: (settings tab, text) -> what people call it.
_CALLED = {("Display", "SMALLER"): "User Interface Scale", ("Display", "COOL"): "Night Mode Tint",
           ("Display", "and"): "Night Mode Start Time", ("Display", "MIN"): "Color Vibrance",
           ("Accessibility", "SMALLER TEXT"): "Text Size", ("System", "Select preferred language"): "Language",
           ("Compatibility", "Default compatibility tool:"): "Default Compatibility Tool"}
_CLOCK = re.compile(r"^\d{1,2}(:\d{2})? ?(AM|PM)$", re.I)


def called(tab: str, control: dict) -> str:
    """The name a person would use for a control."""
    label = (control.get("label") or "").strip()
    if (tab, label) in _CALLED:
        return _CALLED[tab, label]
    if tab == "Display" and _CLOCK.match(label):
        return "Night Mode End Time"
    if control.get("role") == "combobox" and re.search(r"\btime$", label, re.I) and tab == "System":
        return "Time Zone"
    return nested_name(control)


def _controls_from(snap: dict, nested: str = "") -> list[dict]:
    controls = []
    for item in snap.get("items") or []:
        if item.get("role") == "tab" or _TOP_BAR.match(item.get("label") or ""):
            continue
        row = {k: v for k, v in item.items() if k in ("role", "label", "section", "desc", "row")}
        if nested:
            row["nested"] = nested
        controls.append(row)
    return controls


def _crawl_nested(tab: str, snap: dict) -> list[dict]:
    """The controls inside this tab's submenus and dialogs, each marked with the submenu's name."""
    extra: list[dict] = []
    names: list[str] = []
    for item in snap.get("items") or []:
        text = f"{item.get('label') or ''} {item.get('row') or ''}"
        if item.get("role") not in ("button", "link") or not _NESTED.search(item.get("label") or "") or _SKIP_NESTED.search(text):
            continue
        name = nested_name(item)
        if name.lower() not in (n.lower() for n in names) and not ((item.get("label") or "") == "Details" and "Details" in seen_labels(names, snap)):
            names.append(name)
    own = {(c["role"], c["label"], c.get("section")) for c in _controls_from(snap)}
    for name in names[:12]:
        if not open_settings_tab(tab) or not open_nested(name):
            continue
        time.sleep(0.4)
        inside = [c for c in _controls_from(snapshot(), nested=name)
                  if (c["role"], c["label"], c.get("section")) not in own]  # "Advanced View" repeats the whole page
        extra.append({"role": "page", "label": name, "nested": name, "section": ""})
        extra.extend(inside)
        plain = next((i for i in snapshot().get("items") or [] if i.get("label") == "Basic View"), None)
        if plain and name == "Advanced View":  # a switch, not a page: leave it as it was
            act(plain["id"])
            time.sleep(0.2)
        elif not dismiss_dialog() and steamui.current_route() != snap.get("route"):
            back()
            time.sleep(0.4)
    return extra


def seen_labels(names: list[str], snap: dict) -> set[str]:
    """Button labels of the submenus collected so far (one controller's Details page is enough: they are alike)."""
    return {i.get("label") for i in snap.get("items") or [] if nested_name(i) in names}


def _tab_route(tab: str, snap: dict) -> str:
    """/settings alone is shown for the tab Steam opens first; it has a route of its own as well."""
    route = snap.get("route") or ""
    return f"/settings/{tab.lower()}" if route == "/settings" else route


def crawl_settings() -> dict:
    """Visit every settings tab and submenu and record its controls. Reads and navigates only."""
    before = steamui.current_route() or "/library/home"
    dismiss_dialog()
    steamui.navigate("/settings")
    _until(settings_tabs, 4.0)
    catalog = {"time": int(time.time()), "tabs": []}
    missed = []
    try:
        for tab in settings_tabs():
            if not open_settings_tab(tab):
                missed.append(tab)
                continue
            snap = snapshot()
            controls = _controls_from(snap) + _crawl_nested(tab, snap)
            catalog["tabs"].append({"label": tab, "route": _tab_route(tab, snap), "controls": controls})
    finally:
        steamui.navigate(before if before.startswith("/") else "/library/home")
    if not catalog["tabs"]:
        raise RuntimeError("Steam's settings didn't open")
    os.makedirs(os.path.dirname(CATALOG), exist_ok=True)
    with open(CATALOG, "w", encoding="utf-8") as handle:
        json.dump(catalog, handle, indent=1)
    log.info("steam catalog: %d tabs, %d controls%s", len(catalog["tabs"]), sum(len(t["controls"]) for t in catalog["tabs"]),
             f"; not reached: {', '.join(missed)}" if missed else "")
    return catalog


def fingerprint() -> str:
    """Cheap Steam UI fingerprint: route plus visible control labels."""
    try:
        snap = snapshot()
    except Exception:  # noqa: BLE001
        return steamui.current_route() or ""
    labels = [f"{i.get('role')}:{i.get('label')}" for i in snap.get("items") or []]
    return (snap.get("route") or "") + "|" + "|".join(labels[:80])


def load_catalog() -> dict:
    try:
        with open(CATALOG, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"tabs": []}


def catalog_summary(limit_per_tab: int = 14) -> str:
    """One line per settings tab: its sections and control labels (for routing a request)."""
    lines = []
    for tab in load_catalog().get("tabs") or []:
        names = []
        for control in tab.get("controls") or []:
            name = control.get("label") or ""
            if name and name not in names and len(name) < 40:
                names.append(name)
        sections = []
        for control in tab.get("controls") or []:
            section = control.get("section") or ""
            if section and section not in sections:
                sections.append(section)
        head = ", ".join(sections[:6])
        lines.append(f"{tab['label']}: {head + ' | ' if head else ''}{', '.join(names[:limit_per_tab])}")
    return "\n".join(lines)


def catalog_lines() -> list[str]:
    """Every settings control as one line: Tab | Section | kind: names (radio groups merged)."""
    lines = []
    for tab in load_catalog().get("tabs") or []:
        groups: dict[tuple[str, str], list[str]] = {}
        order: list[tuple[str, str]] = []
        for control in tab.get("controls") or []:
            role = control.get("role") or ""
            kind = {"checkbox": "toggle", "switch": "toggle", "radio": "choice", "combobox": "dropdown",
                    "slider": "slider"}.get(role, "button" if role in ("button", "link") else "")
            if not kind or not control.get("label"):
                continue
            nest = control.get("nested") or ""
            section = " / ".join(p for p in (nest, control.get("section") or "") if p)
            key = (section, kind if kind == "choice" else f"{kind}:{control['label']}")
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(control["label"])
        for section, kind in order:
            names = groups[(section, kind)]
            if kind == "choice":
                text = "choice of: " + ", ".join(names[:12])
            else:
                text = kind.replace(":", " ")
            lines.append(f"{tab['label']} | {section or '-'} | {text}")
    return lines
