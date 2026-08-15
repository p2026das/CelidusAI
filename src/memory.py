# -*- coding: utf-8 -*-
"""Persistent memory for the Design Reviewer: design-pattern library,
critique-acceptance statistics, learned user preferences, and the
self-authoring composite-tool library.

Pure stdlib (sqlite3) so the server can use it without FreeCAD installed.

SQLite connections are thread-bound, and the server touches memory from the
agent worker threads, so each thread gets its own connection (guarded by a
lock for cross-thread ordering)."""

import json
import os
import sqlite3
import threading
import time

DEFAULT_DIR = os.path.join(os.path.expanduser("~"), ".celidusai")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS patterns (
    id INTEGER PRIMARY KEY,
    signature TEXT UNIQUE,
    name TEXT,
    recipe TEXT,
    known_issues TEXT,
    times_seen INTEGER DEFAULT 0,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS issue_stats (
    issue_type TEXT PRIMARY KEY,
    rule TEXT,
    fixed INTEGER DEFAULT 0,
    ignored INTEGER DEFAULT 0,
    approved INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS preferences (
    key TEXT PRIMARY KEY,
    value REAL,
    source TEXT,
    times INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS build_seqs (
    id INTEGER PRIMARY KEY,
    seq TEXT,
    recipe TEXT,
    prompt TEXT,
    created TEXT
);
CREATE TABLE IF NOT EXISTS learned_tools (
    name TEXT PRIMARY KEY,
    definition TEXT,
    times_used INTEGER DEFAULT 0,
    created TEXT
);
"""


class Memory(object):
    def __init__(self, path=None):
        if path is None:
            path = os.environ.get(
                "CELIDUSAI_MEMORY_PATH",
                os.path.join(DEFAULT_DIR, "memory.db"))
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.RLock()

    def _conn(self):
        """Per-thread SQLite connection (SQLite objects are thread-bound)."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path)
            conn.executescript(_SCHEMA)
            conn.commit()
            self._local.conn = conn
        return conn

    def upsert_pattern(self, signature, name, recipe, known_issues):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                "SELECT times_seen FROM patterns WHERE signature=?", (signature,))
            row = cur.fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO patterns (signature, name, recipe, known_issues,"
                    " times_seen, last_seen) VALUES (?,?,?,?,1,?)",
                    (signature, name, recipe, known_issues, now))
            else:
                conn.execute(
                    "UPDATE patterns SET times_seen=times_seen+1, last_seen=?"
                    " WHERE signature=?", (now, signature))

    def match_pattern(self, signature):
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT name, recipe, known_issues, times_seen FROM patterns"
                " WHERE signature=?", (signature,))
            row = cur.fetchone()
        if row is None:
            return None
        return {"name": row[0], "recipe": row[1], "known_issues": row[2],
                "times_seen": row[3]}

    def record_decision(self, issue_type, rule, action):
        if action not in ("fixed", "ignored", "approved"):
            return
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO issue_stats (issue_type, rule) VALUES (?,?)"
                " ON CONFLICT(issue_type) DO UPDATE SET rule=excluded.rule",
                (issue_type, rule))
            conn.execute(
                "UPDATE issue_stats SET %s=%s+1 WHERE issue_type=?"
                % (action, action), (issue_type,))

    def fix_rate(self, issue_type):
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT fixed, ignored FROM issue_stats WHERE issue_type=?",
                (issue_type,))
            row = cur.fetchone()
        if row is None:
            return None
        fixed, ignored = row
        total = fixed + ignored
        if total == 0:
            return 0.0
        return fixed / float(total)

    def set_preference(self, key, value, source):
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO preferences (key, value, source) VALUES (?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                " source=excluded.source, times=times+1",
                (key, float(value), source))

    def get_preference(self, key):
        with self._lock:
            conn = self._conn()
            cur = conn.execute("SELECT value FROM preferences WHERE key=?", (key,))
            row = cur.fetchone()
        return row[0] if row else None

    def record_build_seq(self, seq, prompt=None, recipe=None):
        """Store one successful build's tool-name sequence for mining."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO build_seqs (seq, recipe, prompt, created)"
                " VALUES (?,?,?,?)",
                (json.dumps(seq), json.dumps(recipe or []), prompt or "", now))

    def all_build_seqs(self):
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT id, seq, recipe, prompt FROM build_seqs ORDER BY id")
            rows = cur.fetchall()
        return [{"id": r[0], "seq": json.loads(r[1]), "recipe": json.loads(r[2]),
                 "prompt": r[3]}
                for r in rows]

    def upsert_learned_tool(self, definition):
        """Persist (or refresh) a composite-tool definition by name."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO learned_tools (name, definition, created)"
                " VALUES (?,?,?)"
                " ON CONFLICT(name) DO UPDATE SET definition=excluded.definition",
                (definition["name"], json.dumps(definition), now))

    def list_learned_tools(self):
        with self._lock:
            conn = self._conn()
            cur = conn.execute("SELECT definition, times_used FROM learned_tools")
            rows = cur.fetchall()
        out = []
        for row in rows:
            defn = json.loads(row[0])
            defn["times_used"] = row[1]
            out.append(defn)
        return out

    def bump_learned_usage(self, name):
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE learned_tools SET times_used=times_used+1 WHERE name=?",
                (name,))

    def close(self):
        try:
            with self._lock:
                conn = self._conn()
            conn.close()
        except Exception:  # noqa: BLE001
            pass