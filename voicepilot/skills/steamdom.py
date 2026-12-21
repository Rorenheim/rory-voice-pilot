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
  const visDlg = [...document.querySelectorAll('.DialogBody')].find(vis);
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


def dismiss_dialog() -> bool:
    """Close a leftover settings dialog (proxy, etc.) without touching Power."""
    body = steamui.visible_text().lower()
    snap = snapshot()
    labels = {(i.get("label") or "").lower() for i in snap.get("items") or []}
    if labels & {"suspend system", "turn off system", "restart system", "exit steam"} or \
            "suspend system" in body:
        back()
        time.sleep(0.3)
        return True
    dialog = ("proxy settings" in body or "continue" in labels or "cancel" in labels) and \
             bool(labels & {"enable http proxy", "continue", "cancel"})
    if not dialog and "proxy settings" not in body:
        return False
    cancel = next((i for i in snap.get("items") or [] if (i.get("label") or "").lower() == "cancel"), None)
    if cancel and act(cancel["id"]).startswith("ok"):
        time.sleep(0.3)
        return True
    if steamui.click_label("Cancel"):
        time.sleep(0.3)
        return True
    back()
    time.sleep(0.3)
    return True


def open_nested(label: str) -> bool:
    """Open a nested settings page or dialog by its button label."""
    snap = snapshot()
    want = (label or "").strip().lower()
    item = next((i for i in snap.get("items") or [] if (i.get("label") or "").strip().lower() == want), None)
    if item is None:
        item = next((i for i in snap.get("items") or [] if want and want in (i.get("label") or "").lower()), None)
    if item is None:
        return False
    before = listing(snap)
    if not act(item["id"]).startswith("ok"):
        return False
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        time.sleep(0.2)
        if listing(snapshot()) != before:
            return True
    return True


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
        still_parent = any((i.get("label") or "").strip().lower() == nested.strip().lower()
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


def open_settings_tab(label: str) -> bool:
    """Open a settings tab by its visible name (Customization, Display, …)."""
    dismiss_dialog()
    route = steamui.current_route() or ""
    if route.startswith("/settings/") and route.count("/") > 2:
        back()
        time.sleep(0.35)
    if not (steamui.current_route() or "").startswith("/settings"):
        steamui.navigate("/settings")
        time.sleep(0.6)
    want = json.dumps(label.strip().lower())
    script = f"""(() => {{
      const want = {want};
      const tabs = [...document.querySelectorAll('.PageListColumn [role=tab]')].filter(t => t.offsetParent);
      const hit = tabs.find(t => (t.innerText || '').trim().toLowerCase() === want)
               || tabs.find(t => (t.innerText || '').trim().toLowerCase().includes(want));
      if (!hit) return false;
      hit.click();
      return true;
    }})()"""
    ok = bool(_run(script))
    if ok:
        time.sleep(0.5)
    return ok


# ---- settings catalog --------------------------------------------------------------
_SKIP_NESTED = re.compile(
    r"\b(delete|remove|forget|reset|factory|sign out|log out|uninstall|power|points shop|faq|"
    r"offline mode|add controller|add game|pair steam link|check for updates|diagnostics|"
    r"create report|third-party|licenses|visit the)\b",
    re.I,
)
_NESTED = re.compile(
    r"^(details|show advanced settings|advanced settings|configure|manage|screenshot management|"
    r"toolbar preferences|steam networking|enable advanced host options|enable advanced client options|"
    r"show notification toasts.*|set\.\.\.|edit)$",
    re.I,
)


def _controls_from(snap: dict, nested: str = "") -> list[dict]:
    controls = []
    for item in snap.get("items") or []:
        if item.get("role") == "tab":
            continue
        row = {k: v for k, v in item.items() if k in ("role", "label", "section", "desc")}
        if nested:
            row["nested"] = nested
        controls.append(row)
    return controls


def _crawl_nested(tab: str, snap: dict) -> list[dict]:
    extra: list[dict] = []
    seen = set()
    buttons = [i for i in snap.get("items") or []
               if i.get("role") in ("button", "link") and _NESTED.match((i.get("label") or "").strip())
               and not _SKIP_NESTED.search(i.get("label") or "")]
    # One Details page is enough; controller rows repeat the same nested controls.
    unique = []
    for item in buttons:
        key = (item.get("label") or "").lower()
        if key in seen and key == "details":
            continue
        seen.add(key)
        unique.append(item)
    for item in unique[:8]:
        label = item.get("label") or ""
        before = listing(snapshot())
        live = next((i for i in snapshot().get("items") or []
                     if (i.get("label") or "") == label and i.get("role") == item.get("role")), None)
        if live is None or not act(live["id"]).startswith("ok"):
            continue
        time.sleep(0.45)
        nested = snapshot()
        if listing(nested) == before:
            continue
        extra.extend(_controls_from(nested, nested=label))
        # Leave the nested page. Dialogs use Cancel; pages use Back.
        if not dismiss_dialog():
            back()
        time.sleep(0.4)
        if not open_settings_tab(tab):
            break
        time.sleep(0.25)
        dismiss_dialog()
    return extra


def crawl_settings() -> dict:
    """Visit every settings tab and nested page, then record sections and controls."""
    before = steamui.current_route() or "/library/home"
    dismiss_dialog()
    steamui.navigate("/settings")
    time.sleep(1.0)
    tabs = [t["label"] for t in snapshot().get("tabs") or []]
    catalog = {"time": int(time.time()), "tabs": []}
    for tab in tabs:
        if not open_settings_tab(tab):
            continue
        time.sleep(0.4)
        dismiss_dialog()
        snap = snapshot()
        controls = _controls_from(snap)
        controls.extend(_crawl_nested(tab, snap))
        dismiss_dialog()
        catalog["tabs"].append({"label": tab, "route": snap.get("route") or "", "controls": controls})
    steamui.navigate(before if before.startswith("/") else "/library/home")
    os.makedirs(os.path.dirname(CATALOG), exist_ok=True)
    with open(CATALOG, "w", encoding="utf-8") as handle:
        json.dump(catalog, handle, indent=1)
    log.info("steam catalog: %d tabs, %d controls", len(catalog["tabs"]),
             sum(len(t["controls"]) for t in catalog["tabs"]))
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
