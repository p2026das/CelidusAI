# -*- coding: utf-8 -*-
"""Persistent memory for the Design Reviewer: design-pattern library,
critique-acceptance statistics, and learned user preferences.

Pure stdlib (sqlite3) so the server can use it without FreeCAD installed."""

import os
import sqlite3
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
        self._conn = sqlite3.connect(path)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def upsert_pattern(self, signature, name, recipe, known_issues):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._conn:
            cur = self._conn.execute(
                "SELECT times_seen FROM patterns WHERE signature=?", (signature,))
            row = cur.fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO patterns (signature, name, recipe, known_issues,"
                    " times_seen, last_seen) VALUES (?,?,?,?,1,?)",
                    (signature, name, recipe, known_issues, now))
            else:
                self._conn.execute(
                    "UPDATE patterns SET times_seen=times_seen+1, last_seen=?"
                    " WHERE signature=?", (now, signature))

    def match_pattern(self, signature):
        cur = self._conn.execute(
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
        with self._conn:
            self._conn.execute(
                "INSERT INTO issue_stats (issue_type, rule) VALUES (?,?)"
                " ON CONFLICT(issue_type) DO UPDATE SET rule=excluded.rule",
                (issue_type, rule))
            self._conn.execute(
                "UPDATE issue_stats SET %s=%s+1 WHERE issue_type=?"
                % (action, action), (issue_type,))

    def fix_rate(self, issue_type):
        cur = self._conn.execute(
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
        with self._conn:
            self._conn.execute(
                "INSERT INTO preferences (key, value, source) VALUES (?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                " source=excluded.source, times=times+1",
                (key, float(value), source))

    def get_preference(self, key):
        cur = self._conn.execute("SELECT value FROM preferences WHERE key=?", (key,))
        row = cur.fetchone()
        return row[0] if row else None

    def close(self):
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass