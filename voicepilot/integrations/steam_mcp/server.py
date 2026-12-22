"""Steam MCP server: the Steam client as typed tools, so Game Mode (Steam's UI on gamescope) is operable.

Backend: Steam's CEF debugger (127.0.0.1:8080, page "SharedJSContext") running SteamClient.* and the
client's own stores (appStore, appDetailsStore, collectionStore, friendStore, g_FriendsUIApp). Settings
panels have no API, so those go through the existing DOM helpers (skills/steamdom, steam_settings).

Rules every tool follows:
- read tools come first and never change anything;
- a set tool reads the state before and after and returns {"before", "after", "verified"};
- if Steam or a function is missing, the answer is outcome "unavailable" with the reason, never a
  silent success;
- purchases, wallet, auth, account/password, parental unlock, family sharing and Console are not
  exposed at all.
Permission classes travel in each tool's meta and are enforced by the agent's engine.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.request

from mcp.server.mcpserver import MCPServer

server = MCPServer("rory-steam", instructions="Steam client: pages, library, game properties, downloads, "
                   "settings, controllers, client state, media, music, friends, cloud, power.")

from voicepilot.core import outcome  # noqa: E402

DEBUG_URL = "http://127.0.0.1:8080/json"
READ, REV, SENS = ({"permission": p} for p in ("read", "reversible", "sensitive"))
BIG_PICTURE_ONLY = {"customization", "display", "audio", "system", "keyboard", "power", "internet", "accessibility"}
BLOCKED_SETTINGS = re.compile(r"\b(account|password|family|parental|security|steam ?guard|wallet|purchase|"
                              r"payment|sign ?out|log ?out|authori[sz])", re.I)


# ---------------------------------------------------------------- CDP

class SteamUnavailable(RuntimeError):
    pass


def _ws_url() -> str:
    try:
        tabs = json.load(urllib.request.urlopen(DEBUG_URL, timeout=2))
    except Exception as exc:  # noqa: BLE001
        raise SteamUnavailable(f"Steam's debugger at 127.0.0.1:8080 isn't reachable ({exc.__class__.__name__}). "
                               "Is Steam running?") from exc
    for t in tabs:
        if t.get("title") == "SharedJSContext":
            return t["webSocketDebuggerUrl"]
    raise SteamUnavailable("Steam is running but its SharedJSContext page isn't there yet.")


async def js(body: str, timeout: float = 8.0):
    """Run `body` (the inside of an async function, ending in a return) in Steam's JS context."""
    import websockets

    expr = "(async () => { try {" + body + "} catch (e) { return {__error: String(e && e.message || e)}; } })()"
    async with websockets.connect(_ws_url(), max_size=20_000_000, open_timeout=3, close_timeout=1) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("Steam did not answer in time")
            msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=left))
            if msg.get("id") == 1:
                value = ((msg.get("result") or {}).get("result") or {}).get("value")
                if isinstance(value, dict) and "__error" in value:
                    raise RuntimeError(value["__error"])
                return value


def _unsupported(reason: str) -> dict:
    return {"ok": False, "outcome": "unavailable", "reason": reason}


def guarded(fn):
    """Turn Steam-unavailable and JS errors into honest answers."""
    import functools

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except SteamUnavailable as exc:
            return _unsupported(str(exc))
        except Exception as exc:  # noqa: BLE001
            return outcome.from_error(exc)
    return wrapper


# JS snippets shared by tools
_DETAILS = """const details = (id) => new Promise(res => { let h = SteamClient.Apps.RegisterForAppDetails(id, d => {
  res(d); try { h && h.unregister(); } catch (e) {} }); setTimeout(() => res(null), 3000); });"""
_DOWNLOADS = """const downloads = () => new Promise(res => { let h = SteamClient.Downloads.RegisterForDownloadItems(
  (active, items) => { res({active, items: items || []}); try { h && h.unregister(); } catch (e) {} });
  setTimeout(() => res(null), 3000); });"""


async def _appid(game: str) -> tuple[int, str]:
    """Resolve a game name or app id to (appid, name); installed games first, then the whole library."""
    from voicepilot.integrations import steam

    game = str(game or "").strip()
    if game.isdigit():
        return int(game), game
    hit = steam.find_game(game)
    if hit:
        return int(hit["appid"]), hit["name"]
    found = await js("""const want = %s.toLowerCase().replace(/[^a-z0-9]/g, "");
      const all = (collectionStore.allAppsCollection && collectionStore.allAppsCollection.allApps) || [];
      const norm = s => (s || "").toLowerCase().replace(/[^a-z0-9]/g, "");
      const a = all.find(x => norm(x.display_name) === want) || all.find(x => want && norm(x.display_name).includes(want));
      return a ? [a.appid, a.display_name] : null;""" % json.dumps(game))
    if not found:
        raise RuntimeError(f"no game called {game!r} in your Steam library")
    return int(found[0]), found[1]


async def _wait(check, seconds: float, every: float = 0.5):
    """Poll an async check until it returns truthy or time runs out; returns the last value."""
    end = time.monotonic() + seconds
    value = await check()
    while not value and time.monotonic() < end:
        await asyncio.sleep(every)
        value = await check()
    return value


async def _running() -> list[int]:
    from voicepilot.skills import games as running_games

    ids = await js("return (SteamUIStore.RunningApps || []).map(a => Number(a.appid));")
    if ids:
        return ids
    try:  # the store is empty on the desktop client: fall back to processes
        return [int(g["appid"]) for g in await _blocking(running_games.running) if str(g.get("appid", "")).isdigit()]
    except Exception:  # noqa: BLE001
        return []


def _blocking(fn, *args):
    return asyncio.to_thread(fn, *args)


# ---------------------------------------------------------------- capability check

PROBES = {
    "launch": "Apps.RunGame", "close": "Apps.TerminateApp", "cancel_launch": "Apps.CancelLaunch",
    "set_launch_options": "Apps.SetAppLaunchOptions", "set_compat_tool": "Apps.SpecifyCompatTool",
    "verify_files": "Apps.VerifyApp", "open_controller_config": "Apps.ShowControllerConfigurator",
    "install": "Installs.OpenInstallWizard", "uninstall": "Installs.OpenUninstallWizard",
    "move_install": "InstallFolder.MoveInstallFolderForApp", "list_install_folders": "InstallFolder.GetInstallFolders",
    "get_downloads": "Downloads.RegisterForDownloadItems", "pause_all_downloads": "Downloads.EnableAllDownloads",
    "pause_download": "Downloads.PauseAppUpdate", "resume_download": "Downloads.ResumeAppUpdate",
    "queue_download": "Downloads.QueueAppUpdate", "remove_download": "Downloads.RemoveFromDownloadList",
    "go_offline": "User.GoOffline", "go_online": "User.GoOnline", "check_for_updates": "Updates.CheckForUpdates",
    "apply_updates": "Updates.ApplyUpdates", "restart_steam": "User.StartRestart",
    "exit_big_picture": "UI.ExitBigPictureMode", "get_ui_mode": "UI.GetUIMode",
    "list_screenshots": "Screenshots.GetLastScreenshotTaken", "open_screenshots_folder": "Screenshots.ShowScreenshotsOnDisk",
    "music_play_pause": "Music.TogglePlayPause", "music_next": "Music.PlayNext", "music_previous": "Music.PlayPrevious",
    "music_shuffle": "Music.SetPlayingShuffled", "music_repeat": "Music.SetPlayingRepeatStatus",
    "music_volume": "Music.IncreaseVolume", "invite_to_game": "Friends.InviteUserToGame",
    "retry_cloud_sync": "Cloud.RetryAppSync", "resolve_cloud_conflict": "Cloud.ResolveAppSyncConflict",
    "list_startup_movies": "Customization.GetLocalStartupMovies", "suspend": "System.SuspendPC",
    "restart_pc": "System.RestartPC", "shutdown_pc": "System.ShutdownPC", "add_shortcut": "Apps.AddShortcut",
    "set_auto_update": "Apps.SetAppAutoUpdateBehavior", "get_progress": "Apps.GetMyAchievementsForApp",
    "turn_off_controller": "Input.TurnOffController", "identify_controller": "Input.IdentifyController",
    "open_url": "URL.ExecuteSteamURL",
}


@server.tool(meta=READ)
@guarded
async def capabilities() -> dict:
    """Which Steam tools work on this Steam build (each mapped SteamClient function exists or not)."""
    found = await js("""const p = %s; const out = {};
      for (const [tool, path] of Object.entries(p)) { const [ns, fn] = path.split(".");
        out[tool] = !!(SteamClient[ns] && typeof SteamClient[ns][fn] === "function"); }
      out.set_favorite = typeof collectionStore !== "undefined" && typeof collectionStore.SetAppsAsFavorite === "function";
      out.settings_dom = !!document; out.friends = typeof friendStore !== "undefined";
      out.chat = typeof g_FriendsUIApp !== "undefined"; return out;""" % json.dumps(PROBES))
    return {"ok": True, "tools": found}


# ---------------------------------------------------------------- navigation

@server.tool(meta=READ)
@guarded
async def get_current_page() -> dict:
    """The Steam page on screen now (Big Picture / Game Mode route) and the UI mode."""
    from voicepilot.skills import steamui

    route = await _blocking(steamui.current_route)
    mode = await js("return await SteamClient.UI.GetUIMode();")
    return {"ok": True, "route": route, "ui_mode": {4: "big picture / game mode", 7: "desktop"}.get(mode, mode)}


# page -> how Steam's own navigator opens it in Big Picture, and the start of the route that shows it worked
_NAV = {"home": ("nav.Home()", "/library/home"), "library": ("nav.LibraryTab('AllGames')", "/library"),
        "downloads": ("nav.Downloads()", "/downloads"),
        "media": ("win.Navigate('/media')", "/media"), "store": ("nav.SteamWeb('https://store.steampowered.com/')", "/steamweb"),
        "wishlist": ("nav.SteamWeb('https://store.steampowered.com/wishlist/')", "/steamweb"),
        "news": ("nav.SteamWeb('https://store.steampowered.com/news/')", "/steamweb"),
        "profile": ("nav.SteamWeb('https://steamcommunity.com/my/')", "/steamweb"),
        "search": ("win.Navigate('/search')", "/search"), "collections": ("nav.LibraryTab('Collections')", "/library")}
_SAME_PAGE = {"screenshots": "media", "recordings": "media", "chat": "friends", "friends & chat": "friends", "games": "library"}
_WINDOW = """const win = SteamUIStore.WindowStore.GamepadUIMainWindowInstance; if (!win) return null;
  const nav = win.Navigator; win.MenuStore.CloseSideMenus();"""


async def _navigate(call: str, starts: str) -> dict:
    """Run one of Steam's own navigation calls and look whether the page changed to it."""
    from voicepilot.skills import steamui

    before = await _blocking(steamui.current_route)
    if await js(f"{_WINDOW} {call}; return true;") is None:
        return _unsupported("this page can only be opened in Big Picture or Game Mode")

    async def there():
        return str(await _blocking(steamui.current_route) or "").startswith(starts)
    good = bool(await _wait(there, 4, 0.2))
    after = await _blocking(steamui.current_route)
    return {"ok": good, "before": before, "after": after, "verified": good,
            **({} if good else {"reason": f"Steam still shows {after or 'another page'}"})}


@server.tool(meta=READ)
@guarded
async def open_page(page: str = "", tab: str = "", submenu: str = "") -> dict:
    """Open a Steam page: home, library, store, wishlist, friends, media, downloads, search, settings. For settings:
    tab such as display, audio, controller, and submenu = a page on that tab, such as Adjust Display Colors."""
    from voicepilot.skills import steam_settings, steamui

    page, tab = (page or "").lower().strip(), (tab or "").strip()
    before = await _blocking(steamui.current_route)
    if not before and tab.lower() in BIG_PICTURE_ONLY and await js("return await SteamClient.UI.GetUIMode();") == 7:
        return _unsupported(f"Steam's desktop window has no {tab} settings tab: it exists only in Big Picture "
                            "and Game Mode. Call open_big_picture first, then open the tab.")
    if tab or submenu or "setting" in page:
        said = f"{tab or page.replace('settings', '')} {submenu}".strip()
        entry = await _blocking(steam_settings.page_named, said, "") if said else None
        if entry and before:
            sub = entry["nested"] if submenu or entry["kind"] == "submenu" else ""
            if submenu and not sub:
                return {"ok": False, "reason": f"there is no {submenu} on the {entry['tab']} page", "submenus": [
                    e["name"] for e in steam_settings.entries() if e["kind"] == "submenu" and e["tab"] == entry["tab"]]}
            ok, msg = await _blocking(steam_settings.open_page, entry["tab"], sub)
        elif said:
            ok, msg = await _blocking(steamui.open_tab, tab or said)
        else:
            ok, msg = await _blocking(steamui.open_settings)
        after = await _blocking(steamui.current_route)
        return {"ok": ok, "message": msg, "before": before, "after": after, "verified": bool(ok),
                **({} if ok else {"reason": msg})}
    name = _SAME_PAGE.get(page, page or "library")
    if before and name == "friends":  # Game Mode shows them in the Quick Access menu, not on a page
        shown = await open_menu("quick_access", "friends")
        return {**shown, "message": "Your friends list is open."} if shown.get("ok") else shown
    if before and name in _NAV:
        return {**await _navigate(*_NAV[name]), "message": f"Steam's {name} is open."}
    ok, msg = await _blocking(steamui.open_page, page)
    return {"ok": ok, "message": msg, "before": before, "after": await _blocking(steamui.current_route), "verified": None}


@server.tool(meta=REV)
@guarded
async def open_big_picture() -> dict:
    """Switch the desktop Steam client to Big Picture mode (needed for Big Picture-only settings tabs)."""
    before = await js("return await SteamClient.UI.GetUIMode();")
    if before != 4:
        await js('SteamClient.URL.ExecuteSteamURL("steam://open/bigpicture"); return true;')

    async def bp():
        return await js("return await SteamClient.UI.GetUIMode();") == 4
    now = await _wait(bp, 8)
    return {"ok": True, "before": "big picture" if before == 4 else "desktop", "after": "big picture" if now else "desktop",
            "verified": bool(now)}


@server.tool(meta=READ)
@guarded
async def open_game_page(game: str, section: str = "page") -> dict:
    """Open a game's page in Steam. section: page, properties, controller, achievements, dlc, workshop,
    screenshots, news, store."""
    appid, name = await _appid(game)
    urls = {"page": f"steam://nav/games/details/{appid}", "properties": f"steam://gameproperties/{appid}",
            "controller": f"steam://controllerconfig/{appid}", "achievements": f"steam://url/SteamIDAchievementsPage/{appid}",
            "dlc": f"steam://openurl/https://store.steampowered.com/dlc/{appid}",
            "workshop": f"steam://url/SteamWorkshopPage/{appid}", "screenshots": f"steam://open/screenshots/{appid}",
            "news": f"steam://appnews/{appid}", "store": f"steam://store/{appid}"}
    url = urls.get(section.lower().strip())
    if not url:
        return {"ok": False, "error": f"unknown section {section!r}; use one of {', '.join(urls)}"}
    await js(f"SteamClient.URL.ExecuteSteamURL({json.dumps(url)}); return true;")
    return {"ok": True, "game": name, "appid": appid, "opened": section}


@server.tool(meta=READ)
@guarded
async def open_store_page(appid: int) -> dict:
    """Open any game's store page by app id, owned or not."""
    await js(f"SteamClient.URL.ExecuteSteamURL('steam://store/{int(appid)}'); return true;")
    return {"ok": True, "appid": int(appid), "opened": "store"}


@server.tool(meta=READ)
@guarded
async def back() -> dict:
    """Go back one page in Steam's UI, or close the side menu that is open."""
    from voicepilot.skills import steamdom, steamui

    if await js("""const m = (SteamUIStore.WindowStore.GamepadUIMainWindowInstance || {}).MenuStore;
      if (!m || !m.IsAnySideMenuVisible()) return false; m.CloseSideMenus(); return true;"""):
        return {"ok": True, "message": "The menu is closed.", "verified": True}
    before = await _blocking(steamui.current_route)
    await _blocking(steamdom.back)

    async def moved():
        return await _blocking(steamui.current_route) != before
    good = bool(await _wait(moved, 2, 0.2))
    return {"ok": good, "before": before, "after": await _blocking(steamui.current_route), "verified": good,
            **({"message": "Went back one page."} if good else {"reason": "there is no page to go back to"})}


QUICK_ACCESS = {"notifications": 0, "remote play": 1, "voice chat": 2, "friends": 3, "quick settings": 4,
                "performance": 5, "help": 6, "music": 7}


@server.tool(meta=READ)
@guarded
async def open_menu(which: str = "quick_access", tab: str = "") -> dict:
    """Open Game Mode's side menus: 'quick_access' (the ... menu) or 'main' (the Steam menu). tab, for quick access:
    notifications, friends, voice chat, quick settings, performance, music, help, remote play."""
    key = (tab or "").lower().strip().replace("_", " ")
    if key and key not in QUICK_ACCESS:
        return {"ok": False, "reason": f"quick access has no {tab}", "tabs": list(QUICK_ACCESS)}
    number = QUICK_ACCESS.get(key)
    call = "m.OpenMainMenu()" if which == "main" else f"m.OpenQuickAccessMenu({'' if number is None else number})"
    done = await js("""const w = SteamUIStore.WindowStore.GamepadUIMainWindowInstance;
      if (!w || !w.MenuStore) return null; const m = w.MenuStore;
      for (let i = 0; i < 4; i++) {  // while Steam comes back from an app it ignores the first call
        %s; await new Promise(r => setTimeout(r, 400)); if (m.IsAnySideMenuVisible()) break; }
      return {open: !!m.IsAnySideMenuVisible(), tab: m.m_eQuickAccessTab};""" % call)
    if not done:
        return _unsupported("Side menus exist only in Game Mode / Big Picture.")
    good = done["open"] and (number is None or which == "main" or done["tab"] == number)
    name = "The Steam menu" if which == "main" else "Quick access" + (f", {key}," if key else "")
    return {"ok": good, "message": f"{name} is open.", "opened": which, "verified": good,
            **({} if good else {"reason": "Steam didn't open the menu"})}


@server.tool(meta=READ)
@guarded
async def get_notifications() -> dict:
    """The notifications waiting in Steam's tray, newest first, as Steam words them."""
    rows = await js("""const text = o => { const out = []; const walk = (v, d) => { if (d > 4 || v == null) return;
        if (typeof v === 'string') { if (v.length > 2 && v.length < 200 && !/^(https?:|[0-9a-f]{16,}|#)/i.test(v)) out.push(v); }
        else if (typeof v === 'object' && !v.$$typeof) Object.values(v).slice(0, 12).forEach(x => walk(x, d + 1)); };
        walk(o, 0); return [...new Set(out)].slice(0, 4).join(' - '); };
      return (NotificationStore.GetNotificationsInTray() || []).flat().flatMap(g => (g && g.notifications) || [])
        .map(n => ({new: !!n.bNewIndicator, time: n.rtCreated, type: n.eType, text: text(n.data)}))
        .sort((a, b) => b.time - a.time).slice(0, 15);""")
    rows = rows or []
    return {"ok": True, "count": len(rows), "notifications": rows}


# ---------------------------------------------------------------- search, library views, collections

@server.tool(meta=READ)
@guarded
async def search(text: str, where: str = "library") -> dict:
    """Search Steam: where = library (the user's games, on Steam's search page) or store."""
    from urllib.parse import quote

    from voicepilot.skills import steamdom

    if where == "store":
        url = f"https://store.steampowered.com/search/?term={quote(text)}"
        return {**await _navigate(f"nav.SteamWeb({json.dumps(url)})", "/steamweb"), "message": f"The store shows results for {text}."}
    opened = await _navigate("win.Navigate('/search')", "/search")
    if not opened["ok"]:
        return opened
    if not await _blocking(steamdom.fill_search, text):
        return {"ok": False, "reason": "Steam's search field didn't take the text"}
    return {"ok": True, "message": f"Steam shows results for {text}.", "verified": True}


LIBRARY_TABS = {"all games": "AllGames", "installed": "Installed", "favorites": "Favorites", "collections": "Collections",
                "great on deck": "GreatOnDeck", "non-steam": "DesktopApps", "soundtracks": "Soundtracks"}


async def _collections() -> list[dict]:
    return await js("""return collectionStore.userCollections.map(c => ({id: c.id, name: c.displayName,
      own: !!c.bIsEditable, games: (c.allApps || []).slice(0, 40).map(a => a.display_name), count: (c.allApps || []).length}));""") or []


def _named(name: str, rows: list[dict]) -> dict | None:
    import difflib

    def plain(text):
        return re.sub(r"[^a-z0-9]+", "", str(text or "").lower().replace("collection", ""))
    want = plain(name)
    hit = next((r for r in rows if plain(r["name"]) == want), None) or \
        next((r for r in rows if want and (want in plain(r["name"]) or plain(r["name"]) in want)), None)
    if hit or not want:
        return hit
    best = max(rows, key=lambda r: difflib.SequenceMatcher(None, want, plain(r["name"])).ratio(), default=None)
    return best if best and difflib.SequenceMatcher(None, want, plain(best["name"])).ratio() >= 0.75 else None


@server.tool(meta=READ)
@guarded
async def library_view(tab: str = "") -> dict:
    """Open the library on one of its tabs (all games, installed, favorites, collections, great on deck, non-steam,
    soundtracks) or on one of the user's collections, by name."""
    key = (tab or "all games").lower().strip()
    known = next((v for k, v in LIBRARY_TABS.items() if key in (k, k.replace(" ", "")) or key.rstrip("s") == k.rstrip("s")), None)
    if known:
        return {**await _navigate(f"nav.LibraryTab({json.dumps(known)})", "/library"), "message": f"The library shows {tab or 'all games'}."}
    rows = await _collections()
    hit = _named(tab, rows)
    if hit is None:
        return {"ok": False, "reason": f"the library has no {tab}", "tabs": list(LIBRARY_TABS), "collections": [r["name"] for r in rows]}
    return {**await _navigate(f"nav.Collection({json.dumps(hit['id'])})", "/library/collection"), "message": f"The collection {hit['name']} is open."}


@server.tool(meta=READ)
@guarded
async def list_collections() -> dict:
    """The user's Steam library collections and the games in them."""
    return {"ok": True, "collections": [{k: r[k] for k in ("name", "count", "games")} for r in await _collections()]}


@server.tool(meta=REV)
@guarded
async def edit_collection(name: str, game: str = "", action: str = "add") -> dict:
    """Change a library collection: action add or remove (a game), create (with a first game, or empty) or delete."""
    rows = await _collections()
    hit = _named(name, [r for r in rows if r["own"]])
    if action == "create" or (action == "add" and hit is None):
        appid = (await _appid(game))[0] if game else None
        await js("""const c = collectionStore.NewUnsavedCollection(%s, undefined, []);
          %s await collectionStore.SaveCollection(c); return true;""" % (
            json.dumps(name), f"c.AsDragDropCollection().AddApps([appStore.GetAppOverviewByAppID({appid})]);" if appid else ""))

        async def made():
            return _named(name, await _collections())
        now = await _wait(made, 4)
        return {"ok": bool(now), "before": None, "after": name, "verified": bool(now), "message": f"The collection {name} is there."}
    if hit is None:
        return {"ok": False, "reason": f"there is no collection called {name}", "collections": [r["name"] for r in rows]}
    if action == "delete":
        await js("await collectionStore.DeleteCollection(%s); return true;" % json.dumps(hit["id"]))

        async def gone():
            return all(r["id"] != hit["id"] for r in await _collections())
        good = bool(await _wait(gone, 4))
        return {"ok": good, "before": hit["name"], "after": None, "verified": good, "message": f"The collection {hit['name']} is deleted."}
    appid, title = await _appid(game)
    await js("await collectionStore.AddOrRemoveApp([%d], %s, %s); return true;" % (appid, "true" if action == "add" else "false", json.dumps(hit["id"])))
    count = "return collectionStore.GetCollection(%s).allApps.some(a => a.appid === %d);" % (json.dumps(hit["id"]), appid)

    async def right():
        return bool(await js(count)) == (action == "add")
    good = bool(await _wait(right, 4))
    return {"ok": good, "game": title, "before": action != "add", "after": action == "add", "verified": good,
            "message": f"{title} is {'in' if action == 'add' else 'out of'} {hit['name']}."}


# ---------------------------------------------------------------- library

@server.tool(meta=READ)
@guarded
async def list_games(which: str = "installed", limit: int = 60) -> dict:
    """List games: which = installed, all, running, recent."""
    data = await js("""const c = %s === "all" ? collectionStore.allAppsCollection : collectionStore.localGamesCollection;
      const apps = ((c && c.allApps) || []).filter(a => a.app_type === 1 || a.app_type === undefined);
      return apps.map(a => ({appid: a.appid, name: a.display_name, minutes: a.minutes_playtime_forever,
        last_played: a.rt_last_time_played, installed: !!a.installed}));""" % json.dumps(which))
    games = data or []
    if which == "running":
        ids = set(await _running())
        games = [g for g in games if g["appid"] in ids]
    if which == "recent":
        games = sorted(games, key=lambda g: -(g.get("last_played") or 0))
    else:
        games = sorted(games, key=lambda g: g["name"] or "")
    return {"ok": True, "count": len(games), "games": games[:max(1, min(int(limit), 300))]}


@server.tool(meta=READ)
@guarded
async def get_game(game: str) -> dict:
    """One game's state: installed, running, size, playtime, last played, Proton/compat tool, launch
    options, install folder, build, cloud status."""
    appid, name = await _appid(game)
    d = await js(_DETAILS + f"""const d = await details({appid}); const o = appStore.GetAppOverviewByAppID({appid});
      if (!d && !o) return null;
      return {{name: (o && o.display_name) || (d && d.strDisplayName), installed: !!(o && o.installed),
        size_bytes: d && d.lDiskUsageBytes, minutes_played: o && o.minutes_playtime_forever,
        last_played: o && o.rt_last_time_played, launch_options: d && d.strLaunchOptions,
        compat_tool: d && d.strCompatToolName, compat_tool_name: d && d.strCompatToolDisplayName,
        install_folder: d && d.strInstallFolder, build: d && d.nBuildID, cloud_enabled: d && d.bCloudEnabledForApp,
        cloud_status: d && d.eCloudStatus, cloud_used: d && d.strCloudBytesUsed, auto_update: d && d.eAutoUpdateValue}};""")
    if not d:
        return {"ok": False, "error": f"Steam has no details for {name}"}
    d.update(appid=appid, running=appid in await _running())
    return {"ok": True, **d}


@server.tool(meta=REV)
@guarded
async def launch(game: str) -> dict:
    """Start a game through Steam and confirm it is running."""
    appid, name = await _appid(game)
    before = appid in await _running()
    if before:
        return {"ok": True, "game": name, "before": "running", "after": "running", "verified": True}
    await js(f'SteamClient.Apps.RunGame("{appid}", "", -1, 100); return true;')

    async def up():
        return appid in await _running()
    running = await _wait(up, 15)
    return {"ok": True, "game": name, "before": "not running", "after": "running" if running else "launching",
            "verified": bool(running), "check": "game process seen" if running else "no game process after 15 s"}


@server.tool(meta=REV)
@guarded
async def close(game: str) -> dict:
    """Close a running game through Steam and confirm it stopped."""
    appid, name = await _appid(game)
    if appid not in await _running():  # it may still be starting: then the launch is stopped
        await js(f'SteamClient.Apps.CancelLaunch("{appid}"); return true;')
        return {"ok": True, "game": name, "before": "not running", "after": "not running", "verified": True}
    await js(f'SteamClient.Apps.TerminateApp("{appid}", false); return true;')

    async def down():
        return appid not in await _running()
    stopped = await _wait(down, 12)
    return {"ok": True, "game": name, "before": "running", "after": "stopped" if stopped else "still running",
            "verified": bool(stopped)}


@server.tool(meta=REV)
@guarded
async def cancel_launch(game: str) -> dict:
    """Cancel a game that is still starting."""
    appid, name = await _appid(game)
    await js(f'SteamClient.Apps.CancelLaunch("{appid}"); return true;')
    return {"ok": True, "game": name}


# ---------------------------------------------------------------- game properties

async def _detail(appid: int, key: str):
    return await js(_DETAILS + f"const d = await details({appid}); return d ? d[{json.dumps(key)}] : null;")


@server.tool(meta=REV)
@guarded
async def set_launch_options(game: str, options: str) -> dict:
    """Set a game's launch options (e.g. '-novid', 'gamemoderun %command%'). Empty string clears them.
    The old value is returned so it can be restored."""
    appid, name = await _appid(game)
    before = await _detail(appid, "strLaunchOptions")
    await js(f"SteamClient.Apps.SetAppLaunchOptions({appid}, {json.dumps(options)}); return true;")
    await asyncio.sleep(0.4)
    after = await _detail(appid, "strLaunchOptions")
    return {"ok": True, "game": name, "before": before, "after": after, "verified": after == options}


def _compat_tools() -> list[dict]:
    """Installed compat tools: Valve's Proton builds in the libraries and custom ones in compatibilitytools.d."""
    from voicepilot.integrations import steam

    tools = []
    for lib in steam.libraries():
        common = os.path.join(lib, "steamapps", "common")
        for d in sorted(os.listdir(common)) if os.path.isdir(common) else []:
            if not d.lower().startswith("proton"):
                continue
            low = d.lower()
            if "experimental" in low:
                internal = "proton_experimental"
            elif "hotfix" in low:
                internal = "proton_hotfix"
            else:
                m = re.search(r"(\d+)(?:\.(\d+))?", d)
                internal = f"proton_{m.group(1)}" if m and int(m.group(1)) >= 5 else \
                    (f"proton_{m.group(1)}{m.group(2) or ''}" if m else low.replace(" ", "_"))
            tools.append({"name": d, "internal": internal})
    custom = os.path.join(steam.STEAM_ROOT, "compatibilitytools.d")
    for d in sorted(os.listdir(custom)) if os.path.isdir(custom) else []:
        tools.append({"name": d, "internal": d})
    return tools


@server.tool(meta=READ)
@guarded
async def list_compat_tools() -> dict:
    """Proton versions and other compatibility tools installed on this machine."""
    return {"ok": True, "tools": _compat_tools()}


@server.tool(meta=REV)
@guarded
async def set_compat_tool(game: str, tool: str) -> dict:
    """Force a Proton version for a game ('Proton Experimental', 'Proton 9', 'GE-Proton10-4', ...).
    Use tool='' (or clear_compat_tool) to go back to Steam's default."""
    appid, name = await _appid(game)
    want = tool.strip().lower()
    match = next((t for t in _compat_tools() if want in (t["name"].lower(), t["internal"].lower())), None) or \
        next((t for t in _compat_tools() if want and want.replace(" ", "") in t["name"].lower().replace(" ", "")), None)
    if want and not match:
        return {"ok": False, "error": f"{tool!r} isn't installed", "installed": [t["name"] for t in _compat_tools()]}
    internal = match["internal"] if match else ""
    before = await _detail(appid, "strCompatToolDisplayName")
    await js(f"SteamClient.Apps.SpecifyCompatTool({appid}, {json.dumps(internal)}); return true;")
    await asyncio.sleep(0.5)
    after_internal = await _detail(appid, "strCompatToolName")
    after = await _detail(appid, "strCompatToolDisplayName")
    return {"ok": True, "game": name, "before": before, "after": after or "Steam default",
            "verified": (after_internal or "") == internal or (not internal and not after_internal)}


@server.tool(meta=REV)
@guarded
async def clear_compat_tool(game: str) -> dict:
    """Stop forcing a Proton version for a game (Steam picks the default again)."""
    return await set_compat_tool(game, "")


@server.tool(meta=SENS)
@guarded
async def verify_files(game: str) -> dict:
    """Verify a game's files (re-downloads anything broken; can take a while)."""
    appid, name = await _appid(game)
    await js(f"SteamClient.Apps.VerifyApp({appid}); return true;")
    return {"ok": True, "game": name, "started": "file verification (see downloads)"}


@server.tool(meta=READ)
@guarded
async def open_controller_config(game: str) -> dict:
    """Open Steam Input's controller layout editor for a game."""
    appid, name = await _appid(game)
    await js(f"SteamClient.Apps.ShowControllerConfigurator({appid}); return true;")
    return {"ok": True, "game": name, "opened": "controller configurator"}


# ---------------------------------------------------------------- install / storage

@server.tool(meta=READ)
@guarded
async def list_install_folders() -> dict:
    """Steam library folders with free space and the number of games in each."""
    folders = await js("""return (await SteamClient.InstallFolder.GetInstallFolders()).map(f => ({index: f.nFolderIndex,
      path: f.strFolderPath, free: f.strFreeSpace, capacity: f.strCapacity, games: (f.vecApps || []).length,
      default: f.bIsDefaultFolder}));""")
    return {"ok": True, "folders": folders}


@server.tool(meta=SENS)
@guarded
async def install(game: str) -> dict:
    """Open Steam's install dialog for a game (you confirm the folder in Steam)."""
    appid, name = await _appid(game)
    await js(f"SteamClient.Installs.OpenInstallWizard([{appid}]); return true;")
    return {"ok": True, "game": name, "opened": "install dialog"}


@server.tool(meta=SENS)
@guarded
async def uninstall(game: str) -> dict:
    """Open Steam's uninstall confirmation for a game."""
    appid, name = await _appid(game)
    await js(f"SteamClient.Installs.OpenUninstallWizard([{appid}], false); return true;")
    return {"ok": True, "game": name, "opened": "uninstall confirmation"}


@server.tool(meta=SENS)
@guarded
async def move_install(game: str, folder_index: int) -> dict:
    """Move an installed game to another library folder (index from list_install_folders)."""
    appid, name = await _appid(game)
    await js(f"SteamClient.InstallFolder.MoveInstallFolderForApp({appid}, {int(folder_index)}); return true;")
    return {"ok": True, "game": name, "started": f"move to folder {folder_index}"}


# ---------------------------------------------------------------- downloads

def _summarise_downloads(dl: dict | None) -> dict:
    if not dl:
        return {"active": None, "items": []}
    items = []
    for client in dl["items"]:
        for it in client.get("item_data") or []:
            info = (it.get("update_type_info") or [{}])[0]
            items.append({"appid": it.get("appid"), "active": it.get("active"), "paused": it.get("paused"),
                          "completed": it.get("completed"), "queue_index": it.get("queue_index"),
                          "percent": info.get("overall_percent_complete"),
                          "eta_s": info.get("overall_estimated_time_remaining_sec")})
    return {"active": dl["active"], "items": items}


async def _downloads() -> dict:
    return _summarise_downloads(await js(_DOWNLOADS + "return await downloads();"))


@server.tool(meta=READ)
@guarded
async def get_downloads() -> dict:
    """The download queue: what's downloading, paused, queued or done, with percent and time left."""
    from voicepilot.skills import games

    found = await _downloads()
    names = {str(g["appid"]): g["name"] for g in games.installed()}
    for item in found["items"]:
        item["game"] = names.get(str(item["appid"]), f"app {item['appid']}")
        item["state"] = ("done" if item["completed"] else "downloading" if item["active"] else "paused" if item["paused"] else
                         "queued" if (item["queue_index"] or 0) >= 0 else "update available, not queued")
    return {"ok": True, **found}


@server.tool(meta=REV)
@guarded
async def pause_all_downloads(paused: bool = True) -> dict:
    """Pause (paused=true) or resume (paused=false) all Steam downloads."""
    before = (await _downloads())["active"]
    await js(f"SteamClient.Downloads.EnableAllDownloads({'false' if paused else 'true'}); return true;")
    await asyncio.sleep(0.6)
    after = (await _downloads())["active"]
    return {"ok": True, "before": "downloading" if before else "paused", "after": "downloading" if after else "paused",
            "verified": (not after) if paused else bool(after)}


async def _download_op(game: str, fn: str, want) -> dict:
    appid, name = await _appid(game)
    before = next((i for i in (await _downloads())["items"] if i["appid"] == appid), None)
    await js(f"SteamClient.Downloads.{fn}({appid}); return true;")
    await asyncio.sleep(0.6)
    after = next((i for i in (await _downloads())["items"] if i["appid"] == appid), None)
    return {"ok": True, "game": name, "before": before, "after": after, "verified": want(after)}


@server.tool(meta=REV)
@guarded
async def pause_download(game: str) -> dict:
    """Pause one game's download or update."""
    return await _download_op(game, "PauseAppUpdate", lambda a: bool(a and (a["paused"] or not a["active"])))


@server.tool(meta=REV)
@guarded
async def resume_download(game: str) -> dict:
    """Resume (or start) one game's download or update."""
    return await _download_op(game, "ResumeAppUpdate", lambda a: bool(a and not a["paused"]))


@server.tool(meta=REV)
@guarded
async def queue_download(game: str) -> dict:
    """Add a game's pending update to the download queue."""
    return await _download_op(game, "QueueAppUpdate", lambda a: a is not None)


@server.tool(meta=REV)
@guarded
async def move_download(game: str, direction: str = "up") -> dict:
    """Move a game up or down in the download queue."""
    fn = "MoveAppUpdateUp" if direction.lower().startswith("u") else "MoveAppUpdateDown"
    return await _download_op(game, fn, lambda a: a is not None)


@server.tool(meta=REV)
@guarded
async def remove_download(game: str) -> dict:
    """Remove a game from the download queue (its files stay)."""
    return await _download_op(game, "RemoveFromDownloadList", lambda a: a is None or bool(a.get("completed")))


# ---------------------------------------------------------------- Steam settings (DOM)

@server.tool(meta=READ)
@guarded
async def list_settings(tab: str = "") -> dict:
    """Steam's own settings (not in-game settings): tabs, or the controls on one tab with their kind and
    choices. Comes from the crawled catalog; empty means the catalog hasn't been built yet."""
    from voicepilot.skills import steamdom

    cat = await _blocking(steamdom.load_catalog)
    tabs = {t.get("label", ""): t for t in cat.get("tabs") or [] if isinstance(t, dict)}
    if not tab:
        return {"ok": True, "tabs": [{"tab": k, "controls": len(t.get("controls") or [])} for k, t in tabs.items()]}
    key = next((k for k in tabs if k.lower() == tab.lower()), None) or \
        next((k for k in tabs if tab.lower() in k.lower()), None)
    if not key:
        return {"ok": False, "error": f"no settings tab like {tab!r}", "tabs": list(tabs)}
    controls = tabs[key].get("controls") or []
    slim = [{k: c.get(k) for k in ("label", "kind", "state", "value", "options", "section") if c.get(k) not in (None, "", [])}
            for c in controls][:80]
    return {"ok": True, "tab": key, "controls": slim}


@server.tool(meta=READ)
@guarded
async def read_setting(name: str) -> dict:
    """What one of Steam's own settings is set to, by name: 'Reduce Motion', 'download region', 'sleep after'."""
    from voicepilot.skills import steam_settings

    if BLOCKED_SETTINGS.search(name):
        return {"ok": False, "outcome": "declined", "reason": "account, security, family and payment settings are off limits"}
    return await _blocking(steam_settings.read, name)


@server.tool(meta=REV)
@guarded
async def set_setting(request: str) -> dict:
    """Change one of Steam's own settings, described in words: 'turn on Reduce Motion', 'set startup movie
    to Deck', 'Display: scale to 125%'. The setting is opened, changed and read back. Not for in-game
    settings."""
    from voicepilot.skills import steam_settings

    if BLOCKED_SETTINGS.search(request):
        return {"ok": False, "outcome": "declined", "reason": "account, security, family and payment settings are off limits"}
    ok, message = await _blocking(steam_settings.change, request)
    return {"ok": ok, "message": message, "verified": bool(ok), "check": message, **({} if ok else {"reason": message})}


# ---------------------------------------------------------------- Steam Input / controllers

@server.tool(meta=READ)
@guarded
async def get_controllers() -> dict:
    """Controllers connected to this PC (as Linux sees them)."""
    try:
        import evdev
    except ImportError:
        return _unsupported("python-evdev is not installed")
    pads = []
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            caps = dev.capabilities().get(evdev.ecodes.EV_KEY, [])
            if evdev.ecodes.BTN_SOUTH in caps or evdev.ecodes.BTN_GAMEPAD in caps:
                pads.append(dev.name)
        except OSError:
            continue
    return {"ok": True, "controllers": sorted(set(pads))}


@server.tool(meta=READ)
@guarded
async def open_controller_settings() -> dict:
    """Open Steam's controller settings page."""
    return await open_page("settings", "controller")


# ---------------------------------------------------------------- client

@server.tool(meta=READ)
@guarded
async def get_client_state() -> dict:
    """Steam client state: UI mode, offline or online, logged-in name."""
    s = await js("""const mode = await SteamClient.UI.GetUIMode();
      let offline = null; try { offline = !!(SteamUIStore.CurrentUser && SteamUIStore.CurrentUser.bIsOfflineMode); } catch (e) {}
      return {mode, offline};""")
    return {"ok": True, "ui_mode": {4: "big picture / game mode", 7: "desktop"}.get(s["mode"], s["mode"]),
            "offline": s["offline"]}


@server.tool(meta=SENS)
@guarded
async def set_offline(offline: bool = True) -> dict:
    """Switch Steam to offline mode (offline=true) or back online. Steam restarts to do it."""
    await js("SteamClient.User.%s(); return true;" % ("GoOffline" if offline else "GoOnline"))
    return {"ok": True, "requested": "offline" if offline else "online", "note": "Steam restarts to apply this"}


@server.tool(meta=READ)
@guarded
async def check_for_updates() -> dict:
    """Ask Steam to check for a client update."""
    await js("await SteamClient.Updates.CheckForUpdates(); return true;")
    return {"ok": True, "checked": True}


@server.tool(meta=SENS)
@guarded
async def apply_updates() -> dict:
    """Install a downloaded Steam client update (Steam restarts)."""
    await js("SteamClient.Updates.ApplyUpdates(''); return true;")
    return {"ok": True, "started": "client update"}


@server.tool(meta=SENS)
@guarded
async def restart_steam() -> dict:
    """Restart the Steam client."""
    await js("SteamClient.User.StartRestart(false); return true;")
    return {"ok": True, "started": "Steam restart"}


@server.tool(meta=REV)
@guarded
async def exit_big_picture() -> dict:
    """Leave Big Picture mode for the desktop Steam window (has no effect in Game Mode)."""
    await js("SteamClient.UI.ExitBigPictureMode(); return true;")
    return {"ok": True}


# ---------------------------------------------------------------- media

@server.tool(meta=REV)
@guarded
async def take_screenshot() -> dict:
    """Take a screenshot the way Steam does it, in Game Mode: it lands in Steam's screenshots, under the game on screen."""
    from voicepilot.control import session
    from voicepilot.control.uinput import devices

    if session.session() != "gamescope":
        return _unsupported("Steam's own screenshots are only taken in Game Mode")

    async def newest():
        return await js("""const l = await Promise.race([SteamClient.Screenshots.GetLastScreenshotTaken(), new Promise(r => setTimeout(() => r(null), 1500))]);
          return l ? {app: l.nAppID, id: l.hHandle, time: l.nCreated, file: l.strUrl} : null;""")
    before = await newest()
    shot = None

    async def taken():
        nonlocal shot
        shot = await newest()
        return bool(shot) and shot != before
    held = devices.pad_held()
    try:
        await _blocking(devices.steam_screenshot)
        good = bool(await _wait(taken, 3, 0.2))
    finally:
        if not held:
            await asyncio.sleep(0.8)  # unplugged right after the Steam button, Steam opens its menu over the game
            await _blocking(devices.drop_idle_pad)
    if not good:
        return {"ok": False, "verified": False, "reason": "Steam didn't save a screenshot"}
    return {"ok": True, "verified": True, "screenshot": shot}


@server.tool(meta=READ)
@guarded
async def last_screenshot() -> dict:
    """The most recent Steam screenshot and how much space screenshots use."""
    s = await js("""const last = await Promise.race([SteamClient.Screenshots.GetLastScreenshotTaken(), new Promise(r => setTimeout(() => r(null), 1500))]);
      let used = null; try { used = await Promise.race([SteamClient.Screenshots.GetTotalDiskSpaceUsage(), new Promise(r => setTimeout(() => r(null), 1500))]); } catch (e) {}
      return {last: last ? {app: last.nAppID, file: last.strUrl, time: last.nCreated} : null, disk_bytes: used};""")
    return {"ok": True, **s}


@server.tool(meta=READ)
@guarded
async def open_screenshots(game: str = "") -> dict:
    """Open the screenshots view (Steam's media page), optionally for one game."""
    if game:
        return await open_game_page(game, "screenshots")
    return await open_page("media")


# ---------------------------------------------------------------- music

async def _music(call: str) -> dict:
    await js(f"SteamClient.Music.{call}; return true;")
    return {"ok": True, "done": call.split("(")[0], "check": "Steam does not report music state back"}


@server.tool(meta=REV)
@guarded
async def music_play_pause() -> dict:
    """Play or pause Steam music."""
    return await _music("TogglePlayPause()")


@server.tool(meta=REV)
@guarded
async def music_next() -> dict:
    """Next track in Steam music."""
    return await _music("PlayNext()")


@server.tool(meta=REV)
@guarded
async def music_previous() -> dict:
    """Previous track in Steam music."""
    return await _music("PlayPrevious()")


@server.tool(meta=REV)
@guarded
async def music_volume(direction: str = "up") -> dict:
    """Steam music volume one step up or down, or 'mute' to toggle mute."""
    d = direction.lower()
    return await _music("ToggleMuteVolume()" if d.startswith("m") else
                        ("IncreaseVolume()" if d.startswith("u") else "DecreaseVolume()"))


@server.tool(meta=REV)
@guarded
async def music_shuffle(on: bool = True) -> dict:
    """Turn Steam music shuffle on or off."""
    return await _music(f"SetPlayingShuffled({'true' if on else 'false'})")


@server.tool(meta=REV)
@guarded
async def music_repeat(mode: str = "all") -> dict:
    """Steam music repeat: off, all, one."""
    return await _music("SetPlayingRepeatStatus(%d)" % {"off": 0, "all": 1, "one": 2}.get(mode.lower(), 1))


# ---------------------------------------------------------------- friends & chat

_FRIENDS = """const friends = () => (friendStore.allFriends || []).map(f => { const p = f.m_persona || {};
  return {accountid: f.m_unAccountID, steamid: p.m_steamid && String(p.m_steamid.ConvertTo64BitString ? p.m_steamid.ConvertTo64BitString() : p.m_steamid),
    name: f.m_strNickname || p.m_strPlayerName, state: p.m_ePersonaState, game: p.m_strGameExtraInfo || null,
    appid: p.m_unGamePlayedAppID || 0}; });"""


async def _friend(name: str) -> dict:
    found = await js(_FRIENDS + """const want = %s.toLowerCase(); const all = friends();
      return all.find(f => (f.name || "").toLowerCase() === want) || all.find(f => (f.name || "").toLowerCase().includes(want)) || null;"""
                     % json.dumps(name))
    if not found:
        raise RuntimeError(f"no friend called {name!r}")
    return found


@server.tool(meta=READ)
@guarded
async def list_friends(online_only: bool = True) -> dict:
    """Your Steam friends and what they're playing (online ones by default)."""
    states = {0: "offline", 1: "online", 2: "busy", 3: "away", 4: "snooze", 5: "looking to trade", 6: "looking to play"}
    all_ = await js(_FRIENDS + "return friends();") or []
    out = [{"name": f["name"], "status": states.get(f["state"], f["state"]), "playing": f["game"]}
           for f in all_ if not online_only or f["state"]]
    return {"ok": True, "count": len(out), "friends": sorted(out, key=lambda f: (not f["playing"], f["name"] or ""))}


@server.tool(meta=REV)
@guarded
async def open_chat(friend: str) -> dict:
    """Open a friend: their chat, in Game Mode inside the friends list."""
    from voicepilot.skills import steamdom, steamui

    f = await _friend(friend)
    await js(f'SteamClient.URL.ExecuteSteamURL("steam://friends/message/{f["steamid"]}"); return true;')
    if not await _blocking(steamui.current_route):
        return {"ok": True, "friend": f["name"]}

    async def shown():
        return await _blocking(steamdom.chat_open, f["name"])
    good = bool(await _wait(shown, 3, 0.2))
    if not good:  # some Steam versions ignore the link here
        await open_menu("quick_access", "friends")
        good = bool((await _blocking(steamdom.press, f["name"])).get("ok")) and bool(await _wait(shown, 2, 0.2))
    return {"ok": good, "friend": f["name"], "verified": good, **({} if good else {"reason": f"Steam didn't open {f['name']}"})}


@server.tool(meta=SENS)
@guarded
async def send_message(friend: str, text: str) -> dict:
    """Send a Steam chat message to a friend. Always asks you to confirm the exact text first."""
    f = await _friend(friend)
    # A chat Steam hasn't opened yet has no message list, and sending into it throws. Opening the chat
    # window first sets it up (and shows the user what is being sent).
    await js(f'SteamClient.URL.ExecuteSteamURL("steam://friends/message/{f["steamid"]}"); return true;')

    async def ready():
        return await js("""const c = g_FriendsUIApp.ChatStore.GetFriendChat(%d, false);
          return !!c && Array.isArray(c.m_rgChatMessages);""" % int(f["accountid"]))
    if not await _wait(ready, 6):
        return _unsupported("The chat with this friend didn't open, so nothing was sent.")
    sent = await js("""const chat = g_FriendsUIApp.ChatStore.GetFriendChat(%d, false);
      if (!chat) return null; const before = (chat.m_rgChatMessages || []).length;
      if (typeof chat.SubmitChatMessage === "function") await chat.SubmitChatMessage(%s);
      else if (typeof chat.SendChatMessage === "function") await chat.SendChatMessage(%s);
      else return "no-method";
      await new Promise(r => setTimeout(r, 800)); return {before, after: (chat.m_rgChatMessages || []).length};"""
                    % (int(f["accountid"]), json.dumps(text), json.dumps(text)))
    if sent == "no-method" or sent is None:
        return _unsupported("This Steam build's chat store has no send function I can call.")
    return {"ok": True, "friend": f["name"], "before": sent["before"], "after": sent["after"],
            "verified": sent["after"] > sent["before"]}


@server.tool(meta=SENS)
@guarded
async def invite_to_game(friend: str, game: str = "") -> dict:
    """Invite a friend to the game you're playing (or a named game)."""
    f = await _friend(friend)
    if game:
        appid, _ = await _appid(game)
        await js(f'SteamClient.Friends.InviteUserToGame("{f["steamid"]}", {appid}, ""); return true;')
    else:
        await js(f'SteamClient.Friends.InviteUserToCurrentGame("{f["steamid"]}", ""); return true;')
    return {"ok": True, "friend": f["name"], "invited": game or "current game"}


# ---------------------------------------------------------------- cloud

@server.tool(meta=READ)
@guarded
async def get_cloud_state(game: str) -> dict:
    """Steam Cloud state for a game: enabled, status, space used."""
    appid, name = await _appid(game)
    s = await js(_DETAILS + f"""const d = await details({appid}); if (!d) return null;
      return {{available: d.bCloudAvailable, enabled: d.bCloudEnabledForApp, account: d.bCloudEnabledForAccount,
        status: d.eCloudStatus, sync: d.eCloudSync, used: d.strCloudBytesUsed, quota: d.strCloudBytesAvailable}};""")
    return {"ok": bool(s), "game": name, **(s or {})}


@server.tool(meta=REV)
@guarded
async def retry_cloud_sync(game: str) -> dict:
    """Retry a failed Steam Cloud sync for a game."""
    appid, name = await _appid(game)
    await js(f"SteamClient.Cloud.RetryAppSync({appid}); return true;")
    return {"ok": True, "game": name}


@server.tool(meta=SENS)
@guarded
async def resolve_cloud_conflict(game: str, keep: str) -> dict:
    """Resolve a Steam Cloud save conflict: keep='local' (this PC's saves) or 'cloud'."""
    appid, name = await _appid(game)
    keep_local = keep.lower().startswith("l")
    await js(f"SteamClient.Cloud.ResolveAppSyncConflict({appid}, {'true' if keep_local else 'false'}); return true;")
    return {"ok": True, "game": name, "kept": "local" if keep_local else "cloud"}


# ---------------------------------------------------------------- customization

@server.tool(meta=READ)
@guarded
async def list_startup_movies() -> dict:
    """Startup (boot) movies available to pick: downloaded from the Points Shop and local files."""
    s = await js("""let local = [], dl = [];
      try { local = (await SteamClient.Customization.GetLocalStartupMovies()) || []; } catch (e) {}
      try { dl = (await SteamClient.Customization.GetDownloadedStartupMovies("")) || []; } catch (e) {}
      const name = m => m.strMovieName || m.strTitle || m.strName || m.strMovieURL || JSON.stringify(m).slice(0, 80);
      return {local: local.map(name), downloaded: dl.map(name)};""")
    return {"ok": True, **s, "how_to_change": "set_setting('set startup movie to <name>')"}


# ---------------------------------------------------------------- power

async def _power(fn: str, what: str) -> dict:
    await js(f"SteamClient.System.{fn}(); return true;")
    return {"ok": True, "started": what}


@server.tool(meta=SENS)
@guarded
async def suspend() -> dict:
    """Put the PC to sleep."""
    return await _power("SuspendPC", "suspend")


@server.tool(meta=SENS)
@guarded
async def restart_pc() -> dict:
    """Restart the PC."""
    return await _power("RestartPC", "restart")


@server.tool(meta=SENS)
@guarded
async def shutdown_pc() -> dict:
    """Shut down the PC."""
    return await _power("ShutdownPC", "shutdown")


# ---------------------------------------------------------------- library: favourites, updates, achievements

@server.tool(meta=REV)
@guarded
async def set_favorite(game: str, favorite: bool = True) -> dict:
    """Add a game to Steam's favourites, or take it out."""
    return await _in_collection(game, favorite, "SetAppsAsFavorite", "BIsFavorite")


@server.tool(meta=REV)
@guarded
async def set_hidden(game: str, hidden: bool = True) -> dict:
    """Hide a game in the library, or show it again."""
    return await _in_collection(game, hidden, "SetAppsAsHidden", "BIsHidden")


async def _in_collection(game: str, on: bool, change: str, check: str) -> dict:
    appid, name = await _appid(game)
    before = await js(f"return collectionStore.{check}({appid});")
    await js(f"collectionStore.{change}([{appid}], {json.dumps(bool(on))}); return true;")

    async def reached():
        return await js(f"return collectionStore.{check}({appid});") == bool(on)
    good = bool(await _wait(reached, 3))
    return {"ok": good, "game": name, "before": before, "after": bool(on) if good else before, "verified": good}


UPDATES = {"always": 0, "on_launch": 1, "first": 2}


@server.tool(meta=REV)
@guarded
async def set_auto_update(game: str, when: str = "always") -> dict:
    """When Steam updates a game: always, on_launch (only when it is started) or first (before other games)."""
    if when not in UPDATES:
        return {"ok": False, "error": "when must be one of: " + ", ".join(UPDATES)}
    appid, name = await _appid(game)
    before = await _detail(appid, "eAutoUpdateValue")
    await js(f"SteamClient.Apps.SetAppAutoUpdateBehavior({appid}, {UPDATES[when]}); return true;")
    await asyncio.sleep(0.5)
    after = await _detail(appid, "eAutoUpdateValue")
    return {"ok": after == UPDATES[when], "game": name, "before": before, "after": after,
            "verified": after == UPDATES[when]}


@server.tool(meta=READ)
@guarded
async def get_progress(game: str) -> dict:
    """How far the user is in a game: hours played, last two weeks, last played, achievements."""
    appid, name = await _appid(game)
    d = await js(f"""const p = await SteamClient.Apps.GetPlaytime({appid});
      const a = await SteamClient.Apps.GetMyAchievementsForApp(String({appid}));
      const list = ((a && a.data && a.data.rgAchievements) || []);
      const got = list.filter(x => x.bAchieved).sort((x, y) => y.rtUnlocked - x.rtUnlocked);
      return {{minutes: p && p.nPlaytimeForever, recent: p && p.nPlaytimeLastTwoWeeks, last: p && p.rtLastTimePlayed,
        total: list.length, unlocked: got.length, latest: got.slice(0, 3).map(x => x.strName)}};""", 12)
    out = {"ok": True, "game": name, "hours_played": round((d.get("minutes") or 0) / 60, 1),
           "hours_last_two_weeks": round((d.get("recent") or 0) / 60, 1),
           "last_played": time.strftime("%Y-%m-%d", time.localtime(d["last"])) if d.get("last") else None}
    if d.get("total"):
        out["achievements"] = {"unlocked": d["unlocked"], "total": d["total"], "latest": d["latest"]}
    return out


@server.tool(meta=REV)
@guarded
async def add_shortcut(app: str) -> dict:
    """Add an installed Linux app to the Steam library, so it can be started in Game Mode."""
    from voicepilot.integrations import apps

    found = await _blocking(apps.find, app)
    if found is None:
        return {"ok": False, "error": f"no installed app is called {app}"}
    already = await js(f"return (appStore.allApps || []).some(a => a.display_name === {json.dumps(found['name'])});")
    if already:
        return {"ok": True, "app": found["name"], "note": "it is in the Steam library already", "verified": True}
    appid = await js("return await SteamClient.Apps.AddShortcut("
                     + ", ".join(json.dumps(found[k]) for k in ("name", "exe", "args", "command")) + ");")
    return {"ok": bool(appid), "app": found["name"], "appid": appid, "verified": bool(appid)}


# ---------------------------------------------------------------- controllers

@server.tool(meta=REV)
@guarded
async def turn_off_controller() -> dict:
    """Turn off the wireless controller in use."""
    return await _controller("TurnOffController")


@server.tool(meta=REV)
@guarded
async def identify_controller() -> dict:
    """Make the controller in use rumble, to see which one it is."""
    return await _controller("IdentifyController")


# ---- performance overlay: Steam's own slider. Its level and the value Steam stores are numbered differently.
_OVERLAY = {0: 0, 1: 4, 2: 1, 3: 2, 4: 3}


def _fields(data: bytes) -> dict[int, object]:
    """The top-level fields of a protobuf message: numbers as int, nested messages as bytes."""
    out, i = {}, 0

    def varint() -> int:
        nonlocal i
        value = shift = 0
        while True:
            byte = data[i]
            i += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while i < len(data):
        key = varint()
        kind = key & 7
        if kind == 0:
            out[key >> 3] = varint()
        else:
            size = {1: 8, 5: 4}.get(kind) or (varint() if kind == 2 else 0)
            if not size and kind != 2:
                break
            out[key >> 3] = data[i:i + size]
            i += size
    return out


async def _overlay_level() -> int | None:
    """The level Steam reports, None when it says nothing."""
    import base64

    raw = await js("""return await new Promise(done => {
      let reg; const end = v => { try { reg && reg.unregister(); } catch (e) {} done(v); };
      reg = SteamClient.System.Perf.RegisterForStateChanges(b => {
        const u = new Uint8Array(b); let s = ''; for (const x of u) s += String.fromCharCode(x); end(btoa(s)); });
      setTimeout(() => end(null), 1500); });""")
    if not raw:
        return None
    try:
        settings = _fields(base64.b64decode(raw)).get(2)
        shared = _fields(settings).get(1) if isinstance(settings, bytes) else None
        if not isinstance(shared, bytes):
            return None
        value = _fields(shared).get(5, 0)
    except (IndexError, ValueError):
        return None
    return next((level for level, stored in _OVERLAY.items() if stored == value), None)


async def _has_overlay() -> bool:
    return bool(await js("return !!(SteamClient.System && SteamClient.System.Perf && SteamClient.System.Perf.UpdateSettings);"))


@server.tool(meta=READ)
@guarded
async def get_performance_overlay() -> dict:
    """The performance overlay's level, 0 (off) to 4."""
    if not await _has_overlay():
        return _unsupported("Steam's performance overlay exists only in Game Mode")
    level = await _overlay_level()
    return {"ok": True, "level": level} if level is not None else _unsupported("Steam doesn't report the overlay level")


@server.tool(meta=REV)
@guarded
async def set_performance_overlay(level: int) -> dict:
    """Set the performance overlay: 0 = off, 1 = FPS only, up to 4 = everything."""
    import base64

    if level not in _OVERLAY:
        return {"ok": False, "error": "the performance overlay goes from 0 (off) to 4"}
    if not await _has_overlay():
        return _unsupported("Steam's performance overlay exists only in Game Mode")
    before = await _overlay_level()
    # CMsgSystemPerfUpdateSettings {gameid: 0, settings_delta {global {perf_overlay_level}}}
    message = base64.b64encode(bytes([0x08, 0, 0x1A, 4, 0x0A, 2, 0x28, _OVERLAY[level]])).decode()
    await js(f"SteamClient.System.Perf.UpdateSettings({json.dumps(message)}); return true;")
    await asyncio.sleep(0.4)
    after = await _overlay_level()
    if after is None:
        return {"ok": True, "before": before, "verified": None, "note": "Steam doesn't report the level, so I couldn't check it."}
    return {"ok": after == level, "before": before, "after": after, "verified": after == level,
            **({} if after == level else {"error": f"Steam kept the overlay at level {after}"})}


async def _controller(fn: str) -> dict:
    index = await js("""return await new Promise(done => {
      const r = SteamClient.Input.RegisterForActiveControllerChanges(i => { done(i); });
      setTimeout(() => done(null), 1500); });""")
    if index is None or int(index) < 0:
        return _unsupported("Steam reports no active controller; press a button on it first")
    await js(f"SteamClient.Input.{fn}({int(index)}); return true;")
    return {"ok": True, "verified": None}


if __name__ == "__main__":
    server.run("stdio")
