"""Every Steam page and Gamescope feature on the real TV: do it, read it back, put it back.

python3 -m voicepilot.bench.live_gamemode [steam] [settings] [gamescope] [screen]    (no word = all of them)

The screen changes by itself while this runs. It only starts in Game Mode with no game running. The screen part
(refresh rate, HDR) comes last because a TV may go black for a moment. A watchdog process restores the old values
after 15 seconds should this one hang.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import subprocess
import sys
import time

ATOMS = ("GAMESCOPE_FPS_LIMIT", "GAMESCOPE_NEW_SCALING_FILTER", "GAMESCOPE_NEW_SCALING_SCALER", "GAMESCOPE_FSR_SHARPNESS",
         "GAMESCOPE_VRR_ENABLED", "GAMESCOPE_ALLOW_TEARING", "GAMESCOPE_COMPOSITE_FORCE", "GAMESCOPE_COLOR_NIGHT_MODE",
         "GAMESCOPE_COLOR_SDR_GAMUT_WIDENESS", "GAMESCOPE_SDR_ON_HDR_CONTENT_BRIGHTNESS", "GAMESCOPE_BLUR_MODE",
         "GAMESCOPE_LOW_LATENCY", "GAMESCOPE_RESHADE_EFFECT", "GAMESCOPE_BLUR_RADIUS", "GAMESCOPE_HDR_ITM_ENABLE",
         "GAMESCOPE_HDR_ITM_SDR_NITS", "GAMESCOPE_HDR_ITM_TARGET_NITS")
PAGES = ("home", "library", "downloads", "friends", "media", "store", "wishlist", "news", "search")
VIEWS = ("installed", "favorites", "collections", "non-steam")
MENUS = ("notifications", "friends", "quick settings", "performance", "music")
FEATURES = (("set_fps_limit", {"fps": 90}), ("set_scaling", {"filter": "fsr"}), ("set_scaling", {"sharpness": 5}),
            ("set_vrr", {"enabled": True}), ("set_tearing", {"allowed": True}), ("set_low_latency", {"enabled": True}),
            ("set_composite_force", {"enabled": True}), ("set_night_mode", {"strength": 40}), ("set_color_vibrance", {"percent": 40}),
            ("set_blur", {"mode": "always"}), ("set_sdr_brightness_in_hdr", {"nits": 250}), ("set_hdr_itm", {"enabled": True}))
READS = ("get_display_state", "get_modes", "get_hdr_state", "get_focus", "get_performance", "list_apps", "list_reshade_effects", "list_convars")

results: list[tuple[str, str, str]] = []  # (what, ok / unverified / not supported / FAIL, detail)


def _run(fn, **args) -> dict:
    try:
        out = fn(**args)
        return asyncio.run(out) if inspect.iscoroutine(out) else out
    except Exception as exc:  # noqa: BLE001 - one broken row must not stop the rest, or the clean-up
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def note(what: str, result: dict) -> bool:
    if result.get("outcome") == "unavailable":
        verdict = "not supported"
    elif not result.get("ok") or result.get("verified") is False:
        verdict = "FAIL"
    else:
        verdict = "unverified" if "verified" in result and result["verified"] is None else "ok"
    detail = str(result.get("reason") or result.get("error") or result.get("check") or result.get("message") or "")[:150]
    results.append((what, verdict, detail))
    print(f"{verdict:14} {what:45} {detail if verdict != 'ok' else ''}", flush=True)
    return verdict == "ok"


def steam() -> None:
    from voicepilot.integrations.steam_mcp import server as s

    for page in PAGES:
        note(f"page {page}", _run(s.open_page, page=page))
    for view in VIEWS:
        note(f"library {view}", _run(s.library_view, tab=view))
    note("search in the library", _run(s.search, text="deck", where="library"))
    for tab in MENUS:
        note(f"side menu {tab}", _run(s.open_menu, which="quick_access", tab=tab))
        time.sleep(0.4)
        _run(s.back)
    note("the Steam menu", _run(s.open_menu, which="main"))
    _run(s.back)
    for name in ("get_notifications", "list_collections", "get_downloads", "get_client_state", "get_controllers", "list_games"):
        result = _run(getattr(s, name))
        note(name.replace("_", " "), {"ok": result.get("ok"), "error": result.get("error") or result.get("reason")})


def settings() -> None:
    """Open every settings page and submenu, read one control of each kind, and move one of each there and back."""
    from voicepilot.bench.coverage import NOT_AUTOMATED
    from voicepilot.integrations.steam_mcp import server as s
    from voicepilot.skills import steam_settings

    entries = [e for e in steam_settings.entries() if e["tab"] not in NOT_AUTOMATED]
    for e in entries:
        if e["kind"] == "tab":
            note(f"settings {e['name']}", _run(s.open_page, page="settings", tab=e["name"]))
        elif e["kind"] == "submenu":
            note(f"settings {e['tab']} > {e['name']}", _run(s.open_page, page="settings", tab=e["tab"], submenu=e["name"]))
    seen = set()
    for e in entries:
        if e["kind"] in ("toggle", "dropdown", "slider", "choice") and (e["kind"], e["tab"]) not in seen:
            seen.add((e["kind"], e["tab"]))
            result = _run(s.read_setting, name=f"{e['tab']} {e['name']}")
            note(f"read {e['tab']} > {e['name']} ({e['kind']})", result)
    for name, there, back in (("Reduce Motion", "turn on Reduce Motion", "turn off Reduce Motion"),):
        before = _run(s.read_setting, name=name)
        if not before.get("ok"):
            note(f"change {name}", before)
            continue
        was_on = str(before.get("value")).lower() in ("on", "true", "1")
        note(f"change {name}", _run(s.set_setting, request=back if was_on else there))
        note(f"put back {name}", _run(s.set_setting, request=there if was_on else back))


def gamescope() -> None:
    from voicepilot.integrations.gamescope_mcp import server as g

    for name in READS:
        note(f"read {name[4:] if name.startswith('get_') else name}".replace("_", " "), _run(getattr(g, name)))
    for name, args in FEATURES:
        before = _raw()
        note(f"{name[4:].replace('_', ' ')} {list(args.values())[0]}", _run(getattr(g, name), **args))
        time.sleep(1.0)  # Steam may set it back a moment later: that is a finding too
        result = _run(getattr(g, name), **args)
        if result.get("ok") and result.get("before") not in (None, result.get("after")):
            note(f"{name[4:].replace('_', ' ')} stays set", {"ok": False, "error": f"it was back at {result['before']} after a second"})
        _put_back(before)
    if _run(g.set_hdr_itm, enabled=False).get("ok") is False:
        note("fake HDR off", {"ok": False})


def screen() -> None:
    from voicepilot.integrations.gamescope_mcp import server as g

    state = _run(g.get_display_state)
    hz, hdr = int(state.get("refresh_hz") or 60), bool(state.get("hdr_output"))
    guard = subprocess.Popen([sys.executable, "-c", "import sys, time; time.sleep(15); from voicepilot.integrations.gamescope_mcp "
                              f"import server as g; g.set_refresh_rate({hz}); g.set_hdr({hdr})"], start_new_session=True)
    try:
        note("refresh rate", _run(g.set_refresh_rate, hz=60 if hz != 60 else 120))
        time.sleep(2)
        note("refresh rate back", _run(g.set_refresh_rate, hz=hz))
        note("HDR", _run(g.set_hdr, enabled=not hdr))
        time.sleep(2)
    finally:
        note("HDR back", _run(g.set_hdr, enabled=hdr))
        guard.kill()


def _raw() -> dict[str, str]:
    """The properties exactly as gamescope has them, to be written back untouched."""
    from voicepilot.integrations.gamescope_mcp import server as g

    out = subprocess.run(["xprop", "-root", *ATOMS], env=g._control_display(), capture_output=True, text=True, timeout=5).stdout  # noqa: SLF001
    found = {}
    for line in out.splitlines():
        if ") = " in line:
            name, value = line.split("(", 1)[0], line.split(") = ", 1)[1]
            found[name] = value.strip()
    return found


def _put_back(before: dict[str, str]) -> None:
    from voicepilot.integrations.gamescope_mcp import server as g

    now = _raw()
    for name in ATOMS:
        if now.get(name) == before.get(name):
            continue
        if name not in before:
            args = ["-remove", name]
        elif name == "GAMESCOPE_RESHADE_EFFECT":
            args = ["-f", name, "8s", "-set", name, before[name].strip('"')]
        else:
            args = ["-f", name, "32c", "-set", name, before[name].replace(" ", "")]
        subprocess.run(["xprop", "-root", *args], env=g._control_display(), capture_output=True, timeout=5)  # noqa: SLF001


def main() -> int:
    from voicepilot.control import session
    from voicepilot.integrations.gamescope_mcp import server as g
    from voicepilot.skills import games, steamui

    if session.session() != "gamescope":
        print("This needs Game Mode.")
        return 2
    if games.running():
        print(f"{games.running()[0]['name']} is running. Close it first.")
        return 2
    parts = [a for a in sys.argv[1:] if not a.startswith("-")] or ["steam", "settings", "gamescope", "screen"]
    route, focus, before = steamui.current_route(), _run(g.get_focus), _raw()
    try:
        for part in parts:
            print(f"---- {part}", flush=True)
            {"steam": steam, "settings": settings, "gamescope": gamescope, "screen": screen}[part]()
    finally:
        _put_back(before)
        if route:
            steamui.navigate(route)
        if focus.get("appid") and focus["appid"] != 769:
            _run(g.focus_app, app=str(focus["appid"]))
        left = {k: (v, _raw().get(k)) for k, v in before.items() if _raw().get(k) != v}
        print("everything is back as it was" if not left else f"NOT PUT BACK: {left}")
    count = {v: sum(1 for r in results if r[1] == v) for v in ("ok", "unverified", "not supported", "FAIL")}
    print(", ".join(f"{n} {k}" for k, n in count.items()))
    path = os.path.join(os.path.expanduser("~/.local/share/voice-pilot"), "live_gamemode.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"at": time.strftime("%F %T"), "results": results}, handle, indent=1)
    return 1 if count["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
