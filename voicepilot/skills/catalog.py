"""Every skill Rory has, registered for the router. Bodies come from the old actions.handle()."""

import re

from voicepilot.control.uinput import devices
from voicepilot.core import events
from voicepilot.router.registry import Context, skill
from voicepilot.skills import answers, desktop, discordctl, games, htpc, messengers, steamui
from voicepilot.skills.common import (SETTINGS, open_steam_settings, planned_screen, resolve_game, said_game,
                                      steam_settings_request, target_running, type_text, use_gpu)

_APP_VOLUME = re.compile(r"\b(game|app|discord|spotify|firefox|steam)\b.{0,20}\bvolume\b|\bvolume\b.{0,20}\b(game|app|discord)\b", re.I)


# ---- games -----------------------------------------------------------------
@skill("open_game", 'start a game. "game" = the game name as said.')
def open_game(ctx: Context):
    name = ctx.field("game", "app", "target")
    options = games.candidates(name) if name else []
    if desktop.resolve_app(name) is not None and (not options or options[0]["score"] < 1.0):
        return desktop.open_app(name)  # an installed app by that name, not a close-sounding game
    game = resolve_game(name, use_gpu())
    if game is None:
        return False, f'No installed game matches "{ctx.intent.get("game")}".'
    games.launch(game["appid"])
    return True, f"Starting {game['name']}."


@skill("close_game", 'quit a game. "game" = the name, or "" for the game running now.')
def close_game(ctx: Context):
    game = target_running(ctx.intent.get("game") or "", use_gpu())
    if game is None:
        return False, "No matching game is running."
    events.emit("working", f"Closing {game['name']}…")
    closed = games.close(game["pid"])
    return closed, f"Closed {game['name']}." if closed else f"{game['name']} did not close."


@skill("pause_game", "pause the current game.")
def pause_game(ctx: Context):
    return htpc.pause_game(False)


@skill("resume_game", "resume the current game.")
def resume_game(ctx: Context):
    return htpc.pause_game(True)


@skill("game_status", "what is running, FPS overlay, Gamescope status.")
def game_status(ctx: Context):
    return htpc.running_status()


@skill("game_info", 'ProtonDB, HowLongToBeat, "will this run", patch notes. "game" = the game or "" for the '
       'running game. "goal" = protondb, hltb, will it run, or patch notes.', speak=True, stage="thinking")
def game_info(ctx: Context):
    now = games.running()
    said = said_game(ctx.intent.get("game") or "")
    game = resolve_game(said, use_gpu()) if said else (now[0] if now else None)
    name = (game or {}).get("name") or said
    return answers.game_fact(ctx.field("goal") or ctx.text, name, use_gpu())


@skill("open_game_page", 'open ProtonDB, SteamGridDB, or the current game\'s Steam page/properties/controller '
       'layout. "target" = protondb, steamgriddb, steam, properties, or controller. "game" = the game or "". '
       'Not for Steam Settings or "show my controllers".')
def open_game_page(ctx: Context):
    gpu = use_gpu()
    target = ctx.field("target", "goal") or ctx.text
    if re.search(r"proton|grid", target, re.I):
        return htpc.open_site(target, ctx.intent.get("game") or "", lambda said: resolve_game(said, gpu))
    return htpc.steam_game_page(ctx.intent.get("game") or "", lambda said: resolve_game(said, gpu), target)


# ---- in-game settings and the screen -----------------------------------------
@skill("change_setting", 'change an in-game setting (resolution, graphics, fps, in-game audio...). "goal" = a '
       'short, precise instruction, e.g. "set resolution to 1920x1080". Volume only when the user names a game '
       'or says in-game.', stage="looking")
def change_setting(ctx: Context):
    gpu = use_gpu()
    game = target_running(ctx.intent.get("game") or "", gpu)
    return planned_screen(ctx.field("goal") or ctx.text, game, ctx.token, gpu, pause_first=bool(game))


@skill("change_controls", 'change key or button bindings. "goal" = a short instruction, e.g. "bind jump to space".',
       stage="looking")
def change_controls(ctx: Context):
    return change_setting(ctx)


@skill("screen_task", 'do something in the app or game on screen by looking at it and using mouse, keyboard or '
       'gamepad: navigate inside an app (a folder in Dolphin, a page in a program), in-game menus, Discord, '
       'any task without a dedicated action. "goal" = the whole instruction.', stage="looking")
def screen_task(ctx: Context):
    from voicepilot.skills import agent

    gpu = use_gpu()
    game = target_running(ctx.intent.get("game") or "", gpu)
    full = (ctx.trace.get("text") or ctx.field("goal") or ctx.text or "").strip()
    in_menu = bool(game) and not re.search(r"\b(steam|discord|desktop|browser|dolphin)\b", full, re.I)
    return agent.run(full, game, gpu, pause_first=in_menu, request=full)


# ---- input -------------------------------------------------------------------
@skill("type_text", 'the user wants text typed. "text" = exactly the words to type, without the command words '
       '("type", "write", "say in chat").')
def type_words(ctx: Context):
    return True, type_text(ctx.intent.get("text") or "")


@skill("gamepad", 'press a controller button or move a stick right now, without looking at the screen. "goal" = '
       'press a, press start, dpad up, left stick up, hold b.')
def gamepad(ctx: Context):
    devices.hold_pad()
    try:
        return devices.pad_command(ctx.field("goal", "text") or ctx.text)
    finally:
        devices.release_pad()


@skill("mouse", 'move or click the mouse. "goal" = click, right click, or move. "text" = optional target name. '
       'Use screen_task if the target must be found on screen.')
def mouse(ctx: Context):
    gpu = use_gpu()
    goal = ctx.field("goal") or ctx.text
    target = ctx.field("target", "text")
    if target or re.search(r"\b(button|menu|settings|icon)\b", goal, re.I):
        return planned_screen(f"{goal} {target}".strip(), target_running(ctx.intent.get("game") or "", gpu),
                              ctx.token, gpu)
    if re.search(r"\bright\b", goal, re.I):
        devices.right_click(0.5, 0.5)
        return True, "Right-clicked."
    if re.search(r"\bmove\b", goal, re.I):
        devices.move(0.5, 0.5)
        return True, "Moved the mouse."
    devices.click(0.5, 0.5)
    return True, "Clicked."


# ---- system and desktop ------------------------------------------------------------
@skill("set_volume", 'change the PC/system volume. "goal" = "increase", "decrease", "mute", "unmute", or "set". '
       '"text" = the amount if said, e.g. "5%" or "40". Bare "increase volume" is system volume. Not for opening '
       'Settings.')
def set_volume(ctx: Context):
    events.emit("working", "Changing volume…")
    app = ctx.field("app", "game")
    if app or _APP_VOLUME.search(ctx.text):
        return htpc.app_volume(ctx.field("goal") or ctx.text, ctx.intent.get("text") or "", app or ctx.text)
    return desktop.set_volume(ctx.field("goal") or ctx.text, ctx.intent.get("text") or "")


@skill("window", 'minimize, maximize, restore, focus, or close a desktop window. "goal" = the verb. "app" = the '
       'app name, or "" / "all" for every window.')
def window(ctx: Context):
    from voicepilot.perceive import screen

    events.emit("working", "Changing windows…")
    if screen.session() == "gamescope":
        gpu = use_gpu()
        goal = ctx.field("goal") or ctx.text
        return planned_screen(f"{goal} {ctx.field('app', 'target')}".strip(),
                              target_running(ctx.intent.get("game") or "", gpu), ctx.token, gpu)
    return desktop.window_action(ctx.field("goal") or ctx.text, ctx.field("app", "target"))


@skill("open_app", 'start a desktop app that is not a game. "app" = Discord, Telegram, Firefox, Steam, Spotify, etc.')
def open_app(ctx: Context):
    app = ctx.field("app", "target", "game")
    if not app:
        return False, "Say which app to open."
    from voicepilot.skills import web

    if web.BROWSER_WORDS.match(web.site_name(app)) and desktop.resolve_app(app) is None:
        return web.open_browser()
    ok, message = desktop.open_app(app)
    if not ok and desktop.resolve_app(app) is None and web.looks_like_site(app):
        return web.open_site(app)  # not an installed app: treat it as a website ("open LinkedIn")
    return ok, message


@skill("hdr", 'turn HDR on or off, or report HDR. "goal" = on, off, or status.')
def hdr(ctx: Context):
    return htpc.hdr(ctx.field("goal") or ctx.text)


@skill("power_limit", 'GPU power limit in watts, or report it. "text" = watts if said. "goal" = set or status.')
def power_limit(ctx: Context):
    return htpc.power_limit(ctx.field("goal") or ctx.text, ctx.intent.get("text") or "")


@skill("screenshot", "take a screenshot.")
def screenshot(ctx: Context):
    return htpc.screenshot()


@skill("plugin_status", 'LSFG/Framegen installed, or a Deck plugin the user asked about. "target" = lsfg, '
       'framegen, css loader, storage cleaner, etc.')
def plugin_status(ctx: Context):
    target = ctx.field("target", "goal") or ctx.text
    if re.search(r"lsfg|framegen|frame gen", target, re.I):
        return htpc.lsfg_status()
    return htpc.plugin_hint(target)


# ---- Steam -------------------------------------------------------------------
@skill("open_steam", 'open a Steam page. "target" = settings, friends, library, downloads, store, big picture, '
       'screenshots, news, or a settings tab such as controller, audio, display, or downloads. "Open settings" is '
       'open_steam with target settings. If the user also asks to change or show something there, put it in "goal".')
def open_steam(ctx: Context):
    target = ctx.field("target", "goal") or ctx.text
    tab = steamui.settings_tab(ctx.text) or steamui.settings_tab(target)
    named = steamui.tab_key(target)
    if (steam_settings_request(ctx.text, ctx.intent) or tab or SETTINGS.search(target)
            or (named and named not in steamui.PAGE_TABS)):
        return open_steam_settings(ctx.text, ctx.intent, ctx.token)
    return steamui.open_page(target)


@skill("steam_settings", 'open Steam settings or one settings tab. "target" = settings, controller, audio, display, '
       'downloads, account, friends, interface, or another tab. "goal" = the short request, e.g. "show connected '
       'controllers".')
def steam_settings(ctx: Context):
    if (ctx.intent.get("target") or "").lower() == "close" or re.search(
            r"\b(close|leave|exit|dismiss|hide)\b.+\bsettings?\b", ctx.text, re.I):
        return steamui.close_settings()
    if re.search(r"\b(change|set|turn|enable|disable|switch|pick|choose|select|toggle|make|different|another)\b",
                 ctx.text, re.I):
        from voicepilot.skills import steam_settings as settings_change

        return settings_change.change(ctx.text, use_gpu())  # asked for a change, not just the page
    from voicepilot.skills import steam_settings as settings_change

    if settings_change.looks_like_setting(ctx.text) and re.search(r"\bas my\b", ctx.text, re.I):
        return settings_change.change(ctx.text, use_gpu())
    return open_steam_settings(ctx.text, ctx.intent, ctx.token)


@skill("steam_input", 'open Steam Input / controller layout. "game" = the game or "" for the running game. "goal" = '
       'apply if the user wants the layout applied.')
def steam_input(ctx: Context):
    gpu = use_gpu()
    ok, message = htpc.steam_input(ctx.intent.get("game") or "", lambda said: resolve_game(said, gpu))
    if ok and re.search(r"\bapply\b", ctx.text, re.I):
        game = target_running(ctx.intent.get("game") or "", gpu)
        return planned_screen("Apply the current Steam Input controller layout", game, ctx.token, gpu)
    return ok, message


# ---- Discord and messengers ---------------------------------------------------------
@skill("discord_join", 'start Discord and join a voice room. "target" = the room as said, e.g. "Deadlock", "lock '
       'room", "lobby". "lock room" or "lock lobby" means the Deadlock Discord room.')
def discord_join(ctx: Context):
    events.emit("working", "Opening Discord…")
    return discordctl.join_room(ctx.field("target", "goal") or ctx.text, ctx.token, use_gpu(for_vision=True))


@skill("discord_leave", "leave the current Discord voice room.")
def discord_leave(ctx: Context):
    return discordctl.leave(ctx.token, use_gpu(for_vision=True))


@skill("discord_mute", 'mute or unmute the Discord microphone. "goal" = mute or unmute.')
def discord_mute(ctx: Context):
    return discordctl.mute(ctx.field("goal") or ctx.text, ctx.token, use_gpu(for_vision=True))


@skill("discord_deafen", 'deafen or undeafen Discord. "goal" = deafen or undeafen.')
def discord_deafen(ctx: Context):
    return discordctl.deafen(ctx.field("goal") or ctx.text, ctx.token, use_gpu(for_vision=True))


@skill("send_message", 'open a messenger, find a contact, and draft a message. Not already sent. "app" = Telegram '
       'or Discord. "contact" = the person. "text" = the message body.')
def send_message(ctx: Context):
    events.emit("working", "Drafting message…")
    return messengers.draft(ctx.field("app") or "Telegram", ctx.field("contact"), ctx.intent.get("text") or "")


@skill("confirm_send", 'the user is confirming a drafted message, e.g. "send it", "yes send", "confirm".')
def confirm_send(ctx: Context):
    return messengers.confirm()


@skill("cancel_send", "drop a drafted message.", in_prompt=False)
def cancel_send(ctx: Context):
    return messengers.cancel()


# ---- answers -----------------------------------------------------------------
@skill("answer_me", 'a general question that is not a device command. "text" = the user\'s question copied '
       'briefly, never the answer itself. "answer me", "what is", "who is", "how do I" when not about controlling '
       'this PC.', speak=True, stage="thinking")
def answer_me(ctx: Context):
    return answers.answer(ctx.field("text") or ctx.text, use_gpu(), speak=True)


# ---- learned macros and the fallback -------------------------------------------------------
@skill("learned", "replay a command the user demonstrated.", in_prompt=False, stage="acting")
def learned(ctx: Context):
    from voicepilot.skills import macros

    return macros.replay(ctx.trace.get("_macro") or {}, use_gpu())


@skill("research", "nothing else fits: find out how, then do it.", in_prompt=False, stage="thinking")
def research(ctx: Context):
    """Unknown request: answer questions; otherwise look up how on the web and do it on screen."""
    if answers.looks_like_question(ctx.text):
        ctx.trace["speak"] = True
        return answers.answer(answers.question_text(ctx.text) or ctx.text, use_gpu(), speak=True)
    from voicepilot.skills import research as how

    return how.run(ctx.text, ctx)


from voicepilot.skills import steam_search, steam_skills, web  # noqa: E402,F401  (registers Steam, search and web)
from voicepilot.router import planner  # noqa: E402,F401  (registers the plan skill)
