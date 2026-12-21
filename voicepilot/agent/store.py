"""SQLite store for the agent: tasks and their steps, memory, the capability index.

One file, ~/.local/share/voice-pilot/rory.db. Structured rows are the source of truth;
nothing here depends on the model. Each thread gets its own connection (sqlite3 objects
must not cross threads); WAL lets the API read while a task writes.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "voice-pilot")
DB_PATH = os.path.join(DATA_DIR, "rory.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, request TEXT NOT NULL, source TEXT, status TEXT NOT NULL,
  domain TEXT, plan TEXT, result TEXT, environment TEXT, memories TEXT,
  created REAL, updated REAL, finished REAL);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id), idx INTEGER NOT NULL,
  goal TEXT, status TEXT NOT NULL, tool TEXT, args TEXT, result TEXT, verified INTEGER,
  attempts INTEGER DEFAULT 0, note TEXT, started REAL, ended REAL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, t REAL, kind TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS user_preferences (
  id INTEGER PRIMARY KEY, scope TEXT, key TEXT, value TEXT, source TEXT, enabled INTEGER DEFAULT 1,
  created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS environment_facts (
  key TEXT PRIMARY KEY, value TEXT, source TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS learned_procedures (
  id INTEGER PRIMARY KEY, name TEXT, scope TEXT, triggers TEXT, steps TEXT, constraints TEXT,
  verification TEXT, source TEXT, confidence REAL DEFAULT 0.5, uses INTEGER DEFAULT 0,
  enabled INTEGER DEFAULT 1, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS episodic_memories (
  id INTEGER PRIMARY KEY, task_id INTEGER, scope TEXT, symptom TEXT, cause TEXT, fix TEXT,
  outcome TEXT, verified INTEGER, confidence REAL, keywords TEXT, enabled INTEGER DEFAULT 1,
  created REAL);
CREATE TABLE IF NOT EXISTS memory_feedback (
  id INTEGER PRIMARY KEY, task_id INTEGER, kind TEXT, text TEXT, applied_to TEXT, created REAL);
CREATE TABLE IF NOT EXISTS capabilities (
  path TEXT PRIMARY KEY, domain TEXT, status TEXT, detail TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', scope TEXT DEFAULT 'global',
  created REAL, updated REAL, shown_at REAL);
CREATE TABLE IF NOT EXISTS capability_gaps (
  id INTEGER PRIMARY KEY, request TEXT, tried TEXT, app TEXT, outcome TEXT, task_id INTEGER, created REAL);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY, text TEXT NOT NULL, due REAL NOT NULL, created REAL, fired REAL, dismissed REAL);
CREATE TABLE IF NOT EXISTS undo_log (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, tool TEXT NOT NULL, args TEXT, back TEXT, t REAL, undone REAL);
CREATE TABLE IF NOT EXISTS power_timers (
  id INTEGER PRIMARY KEY, action TEXT NOT NULL, due REAL, created REAL, done REAL, note TEXT);
CREATE TABLE IF NOT EXISTS game_profiles (
  appid TEXT PRIMARY KEY, game TEXT NOT NULL, settings TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS scenes (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, steps TEXT, created REAL);
CREATE TABLE IF NOT EXISTS profile_active (
  id INTEGER PRIMARY KEY, appid TEXT NOT NULL, old TEXT, applied TEXT);
CREATE INDEX IF NOT EXISTS steps_task ON steps(task_id, idx);
CREATE INDEX IF NOT EXISTS events_task ON events(task_id);
"""

_local = threading.local()
_init_lock = threading.Lock()
_initialized: set[str] = set()


def db(path: str | None = None) -> sqlite3.Connection:
    """This thread's connection (created on first use, schema ensured once per file)."""
    path = path or DB_PATH
    conns = getattr(_local, "conns", None)
    if conns is None:
        conns = _local.conns = {}
    conn = conns.get(path)
    if conn is None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        conn = sqlite3.connect(path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        with _init_lock:
            if path not in _initialized:
                conn.executescript(SCHEMA)
                for migration in ("ALTER TABLE tasks ADD COLUMN pid INTEGER",):
                    try:
                        conn.execute(migration)
                    except sqlite3.OperationalError:
                        pass  # already there
                _initialized.add(path)
        conns[path] = conn
    return conn


def use(path: str) -> None:
    """Point this process at another database file (tests)."""
    global DB_PATH
    DB_PATH = path


def close(path: str) -> None:
    """Let go of this thread's connection to a file that is about to be deleted (tests, benchmarks)."""
    conn = getattr(_local, "conns", {}).pop(path, None)
    if conn is not None:
        conn.close()
    _initialized.discard(path)


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def loads(text, default=None):
    if text in (None, ""):
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def rows(sql: str, *params) -> list[dict]:
    return [dict(r) for r in db().execute(sql, params).fetchall()]


def row(sql: str, *params) -> dict | None:
    found = db().execute(sql, params).fetchone()
    return dict(found) if found else None


def execute(sql: str, *params) -> int:
    cur = db().execute(sql, params)
    return cur.lastrowid


def now() -> float:
    return time.time()
