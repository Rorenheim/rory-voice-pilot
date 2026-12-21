"""Memory: preferences, environment facts, learned procedures, episodes (past tasks and fixes).

Structured rows in the agent's SQLite store are the source of truth. Retrieval is by scope
(game, domain) and keyword overlap, weighted by verified status and recency; no embeddings.
Explicit teaching beats inference: rows carry a source (taught / observed / inferred).
"""

from __future__ import annotations

import re
import time

from voicepilot.agent import store

_STOP = set("a an the to of and or in on for my me it is be do does did not no please can you could would this "
            "that with from at as why how what out find fix".split())


def keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in _STOP}


def _score(row_words: set[str], want: set[str], scope_hit: bool, verified: bool, created: float) -> float:
    overlap = len(row_words & want) / max(1, len(want))
    age_days = max(0.0, (time.time() - (created or 0)) / 86400)
    return overlap + (0.6 if scope_hit else 0) + (0.3 if verified else 0) + max(0, 0.2 - age_days / 365)


def retrieve(request: str, scopes: list[str], limit: int = 3) -> dict:
    want = keywords(request)
    scopes_low = {s.lower() for s in scopes}
    prefs = [r for r in store.rows("SELECT * FROM user_preferences WHERE enabled=1")
             if (r["scope"] or "global").lower() in scopes_low | {"global"}]
    procs = []
    for r in store.rows("SELECT * FROM learned_procedures WHERE enabled=1"):
        words = keywords(" ".join([r["name"] or "", r["scope"] or "", r["triggers"] or ""]))
        s = _score(words, want, (r["scope"] or "").lower() in scopes_low, (r["confidence"] or 0) >= 0.7, r["created"])
        if s >= 0.5:
            procs.append((s, r))
    eps = []
    for r in store.rows("SELECT * FROM episodic_memories WHERE enabled=1 ORDER BY created DESC LIMIT 200"):
        words = keywords(" ".join([r["symptom"] or "", r["cause"] or "", r["keywords"] or "", r["scope"] or ""]))
        s = _score(words, want, (r["scope"] or "").lower() in scopes_low, bool(r["verified"]), r["created"])
        if s >= 0.6:
            eps.append((s, r))
    return {
        "preferences": [{"id": r["id"], "scope": r["scope"], "key": r["key"], "value": r["value"],
                         "source": r["source"]} for r in prefs[:8]],
        "procedures": [{"id": r["id"], "name": r["name"], "scope": r["scope"], "steps": store.loads(r["steps"], []),
                        "constraints": store.loads(r["constraints"], []), "confidence": r["confidence"]}
                       for _s, r in sorted(procs, key=lambda p: -p[0])[:limit]],
        "episodes": [{"id": r["id"], "scope": r["scope"], "symptom": r["symptom"], "cause": r["cause"],
                      "fix": r["fix"], "outcome": r["outcome"], "verified": bool(r["verified"])}
                     for _s, r in sorted(eps, key=lambda p: -p[0])[:limit]],
    }


def is_empty(found: dict) -> bool:
    return not any(found.get(k) for k in ("preferences", "procedures", "episodes"))


def add_preference(scope: str, key: str, value: str, source: str = "taught") -> int:
    old = store.row("SELECT id FROM user_preferences WHERE scope=? AND key=?", scope, key)
    if old:
        store.execute("UPDATE user_preferences SET value=?, source=?, enabled=1, updated=? WHERE id=?",
                      value, source, store.now(), old["id"])
        return old["id"]
    return store.execute("INSERT INTO user_preferences (scope, key, value, source, created, updated) "
                         "VALUES (?,?,?,?,?,?)", scope, key, value, source, store.now(), store.now())


def add_procedure(name: str, scope: str, triggers: list[str], steps: list[str], constraints: list[str],
                  source: str = "taught", confidence: float = 0.8) -> int:
    return store.execute(
        "INSERT INTO learned_procedures (name, scope, triggers, steps, constraints, verification, source, "
        "confidence, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
        name, scope, store.dumps(triggers), store.dumps(steps), store.dumps(constraints), "[]", source,
        confidence, store.now(), store.now())


def add_episode(task_id: int, scope: str, symptom: str, cause: str, fix: str, outcome: str,
                verified: bool, confidence: float = 0.6) -> int:
    return store.execute(
        "INSERT INTO episodic_memories (task_id, scope, symptom, cause, fix, outcome, verified, confidence, "
        "keywords, created) VALUES (?,?,?,?,?,?,?,?,?,?)", task_id, scope, symptom, cause, fix, outcome,
        1 if verified else 0, confidence, " ".join(sorted(keywords(f"{symptom} {cause} {fix}"))), store.now())


def feedback(task_id: int | None, kind: str, text: str, applied_to: str = "") -> None:
    store.execute("INSERT INTO memory_feedback (task_id, kind, text, applied_to, created) VALUES (?,?,?,?,?)",
                  task_id, kind, text, applied_to, store.now())


TABLES = {"preference": "user_preferences", "procedure": "learned_procedures", "episode": "episodic_memories"}


def listing() -> dict:
    return {kind: store.rows(f"SELECT * FROM {table} ORDER BY id DESC LIMIT 200") for kind, table in TABLES.items()}


def set_enabled(kind: str, row_id: int, enabled: bool) -> None:
    store.execute(f"UPDATE {TABLES[kind]} SET enabled=? WHERE id=?", 1 if enabled else 0, int(row_id))


def delete(kind: str, row_id: int) -> None:
    store.execute(f"DELETE FROM {TABLES[kind]} WHERE id=?", int(row_id))


def edit(kind: str, row_id: int, changes: dict) -> None:
    allowed = {"preference": {"scope", "key", "value"},
               "procedure": {"name", "scope", "triggers", "steps", "constraints"},
               "episode": {"symptom", "cause", "fix", "outcome", "scope"}}[kind]
    for key, value in changes.items():
        if key in allowed:
            value = store.dumps(value) if isinstance(value, (list, dict)) else str(value)
            store.execute(f"UPDATE {TABLES[kind]} SET {key}=? WHERE id=?", value, int(row_id))
