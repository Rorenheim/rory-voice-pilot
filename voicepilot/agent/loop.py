"""Act, observe, decide next: the v6 task loop.

The engine keeps the checklist (steps table) and the facts; the model sees the request, the checklist, a fresh
state snapshot and the last results, and picks exactly one move: call a tool, mark the current item done,
ask the user, or finish. Item completion is checked (goal check + screen check) before it is accepted.
"""

from __future__ import annotations

import json
import logging
import os
import time

from voicepilot import memory
from voicepilot.agent import context, engine as E, model, state, store
from voicepilot.agent import tools as registry
from voicepilot.core.tasks import Cancelled

log = logging.getLogger("voicepilot")
MAX_ACTIONS = 20
MAX_NO_CHANGE = 3
MAX_DONE_REFUSALS = 2

ACTOR = """You are Rory, an assistant that operates a Linux gaming PC for its user by voice. You do the
user's request yourself with the tools, one action at a time, and you see the real result and the screen
state after each one. Rules:
- Do exactly what the user asked, nothing else. Use the names the user said; never swap in another game,
  app or person. If something the user named is not found, say so; do not install, buy or search instead
  unless they asked.
- Web pages: web_open, then web_look / web_click / web_type / web_read act on what the page shows.
- Pick the one tool that does the job directly. Use screen tools (ui_look, ui_click, ...) for things visible on
  screen that no other tool covers: buttons, popups, banners, menus, fields. Use the controller only for
  Game Mode menus that ignore the mouse.
- After an action, read its result and the new state. If it failed or nothing changed, do something
  different; never repeat the same call. If you cannot do it, finish and say why in plain words.
- When the current checklist item is done, call item_done. When everything is done or answered, call
  finish with a short reply in the user's terms. Never claim something worked unless a result shows it.
- If a needed detail is missing or two things fit equally, ask_user one short question.
- A game running and the user not naming Steam: settings, menus, chat and controls mean the game's own.
  Never play the game itself: menus and settings only. Never buy or pay for anything."""

CONTROL = [
    {"type": "function", "function": {"name": "item_done", "description": "The current checklist item is done.",
                                      "parameters": {"type": "object", "properties": {"summary": {"type": "string"}},
                                                     "required": ["summary"]}}},
    {"type": "function", "function": {"name": "finish", "description": "Everything is done or answered (or cannot "
                                      "be done): give the reply for the user, 1-2 short sentences.",
                                      "parameters": {"type": "object", "properties": {"reply": {"type": "string"}},
                                                     "required": ["reply"]}}},
    {"type": "function", "function": {"name": "ask_user", "description": "Ask the user one short question.",
                                      "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                                                     "required": ["question"]}}},
]


def _more_tools_spec(have: list[str]) -> dict:
    from voicepilot.capabilities import GROUPS

    rest = [g for g in GROUPS if g not in have]
    return {"type": "function", "function": {
        "name": "more_tools", "description": "Get the tools of another group when none of yours fits: "
        + "; ".join(f"{g} = {GROUPS[g]}" for g in rest),
        "parameters": {"type": "object", "properties": {"group": {"type": "string", "enum": rest}},
                       "required": ["group"]}}}


def _filter(request: str, tools: list, found: dict, task_id: int) -> list:
    from voicepilot.agent import conversation

    if conversation.about_rory(request):
        return [t for t in tools if t.permission == "read" and t.domain == "assistant"]
    tools = context.gate_lifecycle(request, tools)
    if context.is_teaching(request):
        return [t for t in tools if t.name.startswith("memory_") or t.permission == "read"]
    if E._only_inspects(request, tools):
        tools = [t for t in tools if t.permission == "read"]
    forbidden = E.forbidden_by_memory(found, tools)
    if forbidden:
        log.info("task %d: tools off because of the user's rules: %s", task_id, forbidden)
    return [t for t in tools if t.name not in forbidden]


MAX_SERVICE_TOOLS = 8
_ARG_ERROR = __import__("re").compile(r"invalid|validation|argument|parameter|field|property|schema|required|"
                                      r"unexpected|expected", __import__("re").I)


def _narrow_services(request: str, tools: list) -> list:
    """A connected service can bring dozens of tools: offer only the few that fit the request."""
    for domain in ("services", "plugins"):
        tools = _narrow(request, tools, domain)
    return tools


def _narrow(request: str, tools: list, domain: str) -> list:
    svc = [t for t in tools if t.domain == domain]
    if len(svc) <= MAX_SERVICE_TOOLS:
        return tools
    keep = set(id(t) for t in context.best_match(request, svc, MAX_SERVICE_TOOLS))
    reads = [t for t in svc if t.permission == "read" and id(t) not in keep]
    for t in reads[:max(0, MAX_SERVICE_TOOLS - len(keep))]:  # fill up with look-ups, never with changes
        keep.add(id(t))
    return [t for t in tools if t.domain != domain or id(t) in keep]


def _choose_model(snap: dict) -> None:
    """Bigger model and context on the desktop with no game running; the small one while gaming."""
    from voicepilot.core import config

    cfg = config.load()
    gaming = bool(snap.get("running_game")) or snap.get("session") == "gamescope"
    big = str(cfg.get("agent_model_desktop") or "").strip()
    if big and not gaming:
        from voicepilot.core import hardware

        big = big if hardware.fits(big) else ""
    model.use(None if gaming or not big else big, 8192)


def _checklist_text(task_id: int, current: int | None) -> str:
    steps = E._steps(task_id)
    if len(steps) <= 1:
        return ""
    lines = [f"{'->' if s['idx'] == current else '  '} {s['idx'] + 1}. [{s['status']}] {s['goal']}" for s in steps]
    return "Checklist:\n" + "\n".join(lines) + "\n"


def _tool_message(result: dict) -> str:
    for key in ("message", "summary", "note", "said"):
        v = result.get(key)
        if isinstance(v, str) and 3 < len(v) < 240 and "call" not in v.lower():
            return v
    return ""


def run(request: str, source: str, token, progress=None, task_id: int | None = None) -> tuple[bool, str]:
    resumed = task_id is not None
    task_id = task_id or E.create(request, source)
    if not resumed and E.asks_to_spend(request):
        reply = ("I don't buy things or spend money for you. I can open the store page so you can buy it "
                 "yourself.")
        E._set_task(task_id, status="failed", result=reply, finished=store.now())
        return False, reply
    if progress is not None:
        progress.stage("thinking", "Looking around")
    from voicepilot import capabilities
    from voicepilot.agent import select

    registry.load()
    env = context.environment()
    snap = state.snapshot()
    _choose_model(snap)
    env_line = "Facts: " + E._compact({k: env.get(k) for k in ("active_game", "games", "apps", "session")
                                       if env.get(k)}, 1500)
    conv = E._conversation()
    saved = store.row("SELECT domain FROM tasks WHERE id=?", task_id)
    groups = [g for g in str((saved or {}).get("domain") or "").split(",") if g in capabilities.GROUPS]
    if not E._steps(task_id) or not groups:
        groups, checklist = select.pick(request, snap, env_line, conv)
        if not E._steps(task_id):
            E._write_plan(task_id, checklist or [request])
    found = memory.retrieve(request, E._scopes(request, env, groups))
    tools = _narrow_services(request, _filter(request, capabilities.for_groups(groups), found, task_id))
    E._set_task(task_id, status="running", environment=env, domain=",".join(groups), memories=found,
                pid=os.getpid())
    E._event(task_id, "context", {"groups": groups, "tools": [t.name for t in tools], "resumed": resumed})
    log.info("task %d: groups=%s tools=%d", task_id, groups, len(tools))

    observations: list[str] = []
    recent: list[str] = []
    tried: dict[str, str] = {}
    blocked: set[str] = set()
    no_change = 0
    refusals = 0
    actions = 0
    final_reply = ""
    last_message = ""
    finished = False
    nudged = False
    try:
        if resumed:
            E._apply_approved(task_id, tools, observations, token, progress)
        while actions < MAX_ACTIONS:
            token.check()
            pending = [s for s in E._steps(task_id) if s["status"] in ("pending", "running", "waiting_user")]
            if not pending:
                break
            item = pending[0]
            total = len(E._steps(task_id))
            if item["status"] == "pending":
                E._set_step(item["id"], status="running", started=store.now())
            if progress is not None:
                progress.step(item["idx"] + 1, total, item["goal"])
                progress.stage("thinking", item["goal"])
            snap = state.snapshot()
            user = (f"{conv}Request: {request}\n{env_line}\nMemory:\n{E._memory_text(found)}\n"
                    f"{_checklist_text(task_id, item['idx'])}"
                    f"Now: {json.dumps(snap, default=str)}\n"
                    f"Last results:\n" + ("\n".join(recent[-3:]) or "(none yet)") + "\n"
                    + (f"Blocked (already tried, changed nothing): {sorted(blocked)}\n" if blocked else "")
                    + f"Current item: {item['goal']}")
            specs = [t.spec() for t in tools] + CONTROL + [_more_tools_spec(groups)]
            reply = model.chat([{"role": "system", "content": ACTOR}, {"role": "user", "content": user}], specs,
                               num_predict=400)
            token.check()
            calls = reply["tool_calls"][:1]  # one move per turn: the next one sees its result
            log.info("task %d move %d: %s", task_id, actions,
                     f"{calls[0]['name']}({E._compact(calls[0]['arguments'], 120)})" if calls
                     else f"text: {reply['content'][:120]!r}")
            if not calls:
                if not nudged and actions == 0 and E._asks_for_change(request):
                    nudged = True  # a plain-text answer to a request to act: one reminder to act or finish
                    recent.append("You answered in text without doing anything. Call the tool that does the "
                                  "request now, or call finish and say why it cannot be done.")
                    continue
                final_reply = reply["content"]
                finished = True
                break
            name, args = calls[0]["name"], calls[0]["arguments"]
            if name == "finish":
                final_reply = str(args.get("reply") or "")
                finished = True
                break
            if name == "ask_user":
                answer = E._wait_for_user(task_id, item["id"], "question", str(args.get("question") or ""),
                                          token, progress, key=f"item{item['idx']}:ask:{actions}")
                recent.append(f"user answered: {answer.get('text') or ('yes' if answer.get('yes') else 'no')}")
                continue
            if name == "more_tools":
                group = str(args.get("group") or "")
                if group in capabilities.GROUPS and group not in groups:
                    groups.append(group)
                    tools = _narrow_services(request, _filter(request, capabilities.for_groups(groups), found, task_id))
                    E._set_task(task_id, domain=",".join(groups))
                    E._event(task_id, "more_tools", {"group": group})
                    recent.append(f"more_tools({group}) -> added: {[t.name for t in tools if t.domain == group]}")
                continue
            if name == "item_done":
                summary = str(args.get("summary") or "done")[:300]
                if E._changed_anything(task_id) and refusals < MAX_DONE_REFUSALS:
                    goal = E._goal_check(task_id, item["goal"], observations + recent[-3:])
                    if not goal.get("achieved") and not goal.get("unverified"):
                        refusals += 1
                        recent.append(f"item_done refused: not done yet: {goal.get('missing') or 'check again'}")
                        continue
                E._set_step(item["id"], status="done", note=summary, ended=store.now())
                observations.append(f"item {item['idx'] + 1} done: {summary}")
                refusals = 0
                continue
            t = next((x for x in tools if x.name == name), None)
            if t is None:
                recent.append(f"{name}: not one of your tools; use a listed tool or more_tools")
                no_change += 1
                if no_change >= MAX_NO_CHANGE:
                    break
                continue
            key = f"{name}:{json.dumps(args, sort_keys=True)}"
            if key in blocked:
                recent.append(f"{name}: blocked, it already changed nothing; do something different")
                no_change += 1
                if no_change >= MAX_NO_CHANGE:
                    break
                continue
            before = state.digest(snap)
            result = E._run_tool(task_id, item, t, args, token, progress, tried)
            actions += 1
            state.forget()
            after = state.digest(state.snapshot())
            ok = bool(result.get("ok")) and result.get("verified") is not False
            changed = after != before or result.get("changed") is True or (
                t.permission != "read" and ok and not result.get("repeat") and result.get("changed") is not False)
            if t.permission == "read":
                changed = ok  # a successful read is progress: it found something
            line = f"{name}({E._compact(args, 160)}) -> {E._compact(result, 700)}"
            if not ok and _ARG_ERROR.search(json.dumps(result, default=str)):
                # the call was shaped wrong: show the exact parameter schema so the next call can be fixed
                line += f"\n  {name} parameters: {E._compact(t.params, 1800)}"
            recent.append(line + ("" if changed else "  [nothing changed]"))
            observations.append(line[:400])
            if ok and _tool_message(result):
                last_message = _tool_message(result)
            if changed:
                no_change = 0
            else:
                no_change += 1
                blocked.add(key)
                if no_change >= MAX_NO_CHANGE:
                    observations.append("stopped: three actions in a row changed nothing")
                    break
    except E.NeedsUser as asked:
        return True, asked.question
    except Cancelled:
        E._set_task(task_id, status="cancelled", finished=store.now())
        raise

    steps = E._steps(task_id)
    open_items = [s for s in steps if s["status"] not in ("done", "skipped")]
    if finished and len(steps) == 1 and open_items:
        E._set_step(steps[0]["id"], status="done", note=(final_reply or "done")[:300], ended=store.now())
        steps = E._steps(task_id)
        open_items = []
    for s in open_items:
        E._set_step(s["id"], status="skipped" if s["status"] == "pending" else "failed", ended=store.now())
    ok = not open_items and any(s["status"] == "done" for s in steps)
    if ok and actions == 0 and E._asks_for_change(request) and not E._changed_anything(task_id):
        ok = False  # finished without doing anything that was asked
    outcome = "success" if ok else "not finished"
    if ok and E._changed_anything(task_id) and E._asks_for_change(request) and not _all_verified(task_id):
        if progress is not None:
            progress.stage("thinking", "Checking it's done")
        goal = E._goal_check(task_id, request, observations)
        if goal.get("unverified"):
            outcome = "unverified"
        elif not goal.get("achieved"):
            ok, outcome = False, "not finished"
            observations.append(f"Not achieved: {goal.get('missing')}")
    simple = len(steps) == 1 and actions == 1 and outcome == "success"
    if final_reply and outcome == "success":
        reply_text = E._honest(final_reply, outcome)
    elif simple and last_message:
        reply_text = last_message
    else:
        if final_reply:
            observations.append(f"draft reply: {final_reply}")
        reply_text = E._reply(request, observations + E._evidence(task_id), ok, outcome)
    E._set_task(task_id, status="done" if ok else "failed", result=reply_text, finished=store.now())
    try:
        E._learn(task_id, request, env, groups, steps, observations, ok)
    except Exception:  # noqa: BLE001 - learning never breaks a reply
        log.exception("learn failed")
    return ok, reply_text


def _all_verified(task_id: int) -> bool:
    """Every change in the task was confirmed by its tool reading the state back: no extra check needed."""
    changes = 0
    for row in store.rows("SELECT data FROM events WHERE task_id=? AND kind='tool'", task_id):
        d = store.loads(row["data"], {})
        t = registry.get(d.get("tool", ""))
        if t is None or t.permission == "read":
            continue
        changes += 1
        if (d.get("result") or {}).get("verified") is not True:
            return False
    return changes > 0
