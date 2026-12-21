"""Look up installed games and app guides. Tools return text; they do not click."""

from __future__ import annotations

import logging
import re

from voicepilot.tools import store

log = logging.getLogger("voicepilot")

TOOLS = {
    "list_installed_games": "list installed Steam games and their appids",
    "identify_game": "match a spoken game name, or the running game, to an installed title",
    "game_guide": "pause key, menus, and common actions for one game",
    "find_game_action": "where a goal lives in a game and which control to use",
    "app_guide": "Discord or Telegram: where mute, join, or draft-message lives",
}

_APP_ALIASES = {
    "discord": "discord",
    "telegram": "telegram",
}


def list_tools() -> list[dict]:
    return [{"name": name, "help": help_text} for name, help_text in TOOLS.items()]


def _installed() -> list[dict]:
    from voicepilot.skills import games

    try:
        found = games.installed()
    except Exception:  # noqa: BLE001
        found = []
    if found:
        return found
    return [{"appid": pack["appid"], "name": pack["name"]} for pack in store.list_game_packs()]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def identify_game(query: str = "", game: dict | None = None) -> dict | None:
    """Best installed game for a spoken name, appid, or the running game dict."""
    store.ensure_packs()
    if game and game.get("appid"):
        pack = store.load_game(str(game["appid"]))
        return pack or {"appid": str(game["appid"]), "name": game.get("name") or "", "kind": "game"}
    said = _norm(query)
    if not said:
        from voicepilot.skills import games

        running = []
        try:
            running = games.running()
        except Exception:  # noqa: BLE001
            running = []
        if running:
            return identify_game(game=running[0])
        return None
    if said.isdigit():
        pack = store.load_game(said)
        if pack:
            return pack
    from voicepilot.skills import games

    ranked = []
    try:
        ranked = games.candidates(query)
    except Exception:  # noqa: BLE001
        ranked = []
    if ranked and ranked[0].get("score", 0) >= 0.6:
        return store.load_game(ranked[0]["appid"]) or {
            "appid": ranked[0]["appid"], "name": ranked[0]["name"], "kind": "game"}
    for item in _installed():
        name = _norm(item.get("name") or "")
        if said == name or said in name or name in said:
            return store.load_game(item["appid"]) or {**item, "kind": "game"}
    return None


def _format_game(pack: dict) -> str:
    lines = [f"{pack.get('name') or 'Unknown game'} (appid {pack.get('appid') or '?'})"]
    if pack.get("pause"):
        lines.append(f"Pause/menu key: {pack['pause']}")
    if pack.get("menu_keys"):
        lines.append("Menu keys: " + ", ".join(pack["menu_keys"]))
    for screen in pack.get("screens") or []:
        items = ", ".join(screen.get("items") or [])
        how = screen.get("how") or ""
        lines.append(f"Screen {screen.get('name')}: {how}" + (f" [{items}]" if items else ""))
    for action in pack.get("actions") or []:
        steps = "; ".join(action.get("steps") or [])
        lines.append(f"Action {action.get('goal')}: {action.get('where')} -> {action.get('control')}"
                     + (f" ({steps})" if steps else ""))
    if len(lines) == 1:
        lines.append("No menu guide stored yet. Look at the screen.")
    return "\n".join(lines)


def _match_action(pack: dict, goal: str) -> dict | None:
    wanted = _norm(goal)
    if not wanted:
        return None
    best = None
    best_score = 0
    for action in pack.get("actions") or []:
        label = _norm(action.get("goal") or "")
        score = 0
        if wanted == label:
            score = 3
        elif label and (label in wanted or wanted in label):
            score = 2
        else:
            words = set(wanted.split()) & set(label.split())
            score = len(words)
        if score > best_score:
            best, best_score = action, score
    return best if best_score else None


def _format_action(pack: dict, action: dict) -> str:
    steps = "; ".join(action.get("steps") or [])
    return (f"{pack.get('name')}: {action.get('goal')} is at {action.get('where')}. "
            f"Use {action.get('control')}." + (f" Steps: {steps}." if steps else ""))


def _format_app(pack: dict, goal: str = "") -> str:
    lines = [f"{pack.get('name')} app"]
    if pack.get("notes"):
        lines.append(pack["notes"])
    action = _match_action(pack, goal) if goal else None
    if action:
        lines.append(_format_action(pack, action))
        return "\n".join(lines)
    for item in pack.get("actions") or []:
        lines.append(f"Action {item.get('goal')}: {item.get('where')} -> {item.get('control')}")
    return "\n".join(lines)


def _parse_args(args) -> dict:
    if isinstance(args, dict):
        return {str(k): str(v) for k, v in args.items() if v is not None}
    text = str(args or "").strip()
    if not text:
        return {}
    found = {}
    for key in ("game", "appid", "goal", "app", "query"):
        match = re.search(rf"\b{key}\s*[:=]\s*([^,;]+)", text, re.I)
        if match:
            found[key] = match.group(1).strip()
    if not found:
        found["query"] = text
        found["game"] = text
        found["app"] = text
        found["goal"] = text
    return found


def call_tool(name: str, args=None) -> str:
    """Run one tool and return a short briefing. Unknown tools return an error string."""
    store.ensure_packs()
    tool = (name or "").strip()
    parsed = _parse_args(args)
    if tool not in TOOLS:
        return f"Unknown tool {tool!r}. Available: " + ", ".join(TOOLS)
    if tool == "list_installed_games":
        rows = _installed()
        if not rows:
            return "No installed games found."
        return "Installed games:\n" + "\n".join(f"- {g['name']} ({g['appid']})" for g in rows)
    if tool == "identify_game":
        pack = identify_game(parsed.get("query") or parsed.get("game") or parsed.get("appid") or "")
        if not pack:
            return "No installed game matches that name."
        return f"{pack.get('name')} ({pack.get('appid')})"
    if tool == "game_guide":
        pack = identify_game(parsed.get("game") or parsed.get("appid") or parsed.get("query") or "")
        if not pack:
            return "No installed game matches that name."
        return _format_game(pack)
    if tool == "find_game_action":
        pack = identify_game(parsed.get("game") or parsed.get("appid") or "")
        goal = parsed.get("goal") or parsed.get("query") or ""
        if not pack:
            # "Deadlock open settings" as a single string
            blob = parsed.get("query") or ""
            for item in _installed():
                if _norm(item["name"]) and _norm(item["name"]) in _norm(blob):
                    pack = identify_game(item["name"])
                    goal = re.sub(re.escape(item["name"]), " ", blob, flags=re.I).strip() or goal
                    break
        if not pack:
            return "No installed game matches that name."
        action = _match_action(pack, goal)
        if not action:
            return _format_game(pack) + f"\nNo stored action matches {goal!r}."
        return _format_action(pack, action)
    if tool == "app_guide":
        raw = parsed.get("app") or parsed.get("query") or ""
        key = _APP_ALIASES.get(_norm(raw).split(" ")[0] if _norm(raw) else "", "")
        if not key:
            for alias, app_id in _APP_ALIASES.items():
                if alias in _norm(raw) or alias in _norm(parsed.get("goal") or ""):
                    key = app_id
                    break
        pack = store.load_app(key) if key else {}
        if not pack:
            return "Name Discord or Telegram."
        goal = parsed.get("goal") or ""
        if not goal:
            leftover = _norm(raw)
            for alias in _APP_ALIASES:
                leftover = leftover.replace(alias, " ")
            goal = leftover.strip()
        return _format_app(pack, goal)
    return f"Unknown tool {tool!r}."


def tools_for(goal: str, game: dict | None = None) -> list[dict]:
    """The tools worth offering for this request."""
    store.ensure_packs()
    blob = _norm(goal)
    offered = [item for item in list_tools() if item["name"] in ("list_installed_games", "identify_game")]
    if game or identify_game(goal) or any(_norm(g["name"]) in blob for g in _installed() if g.get("name")):
        offered += [item for item in list_tools() if item["name"] in ("game_guide", "find_game_action")]
    if "discord" in blob or "telegram" in blob:
        offered += [item for item in list_tools() if item["name"] == "app_guide"]
    # Keep unique names, stable order.
    seen = set()
    out = []
    for item in offered:
        if item["name"] not in seen:
            seen.add(item["name"])
            out.append(item)
    return out


def prompt_lines(goal: str, game: dict | None = None) -> str:
    rows = tools_for(goal, game)
    if not rows:
        return ""
    lines = ["Tools you may call before acting. Use action call_tool, text = tool name, key = args."]
    for item in rows:
        lines.append(f"- {item['name']}: {item['help']}")
    if game:
        lines.append(f"Running game: {game.get('name')} ({game.get('appid')})")
    return "\n".join(lines)
