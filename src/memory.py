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
CREATE TABLE IF NOT EXISTS example_learnings (
    file TEXT PRIMARY KEY,
    hash TEXT,
    recipe TEXT,
    dims TEXT,
    category TEXT DEFAULT '',
    keywords TEXT DEFAULT '',
    learned_at TEXT
);
CREATE TABLE IF NOT EXISTS cad_knowledge (
    key TEXT PRIMARY KEY,
    keywords TEXT,
    concept TEXT,
    idiom TEXT,
    recipe TEXT,
    dims TEXT,
    source TEXT DEFAULT '',
    learned_at TEXT
);
CREATE TABLE IF NOT EXISTS build_outcomes (
    id INTEGER PRIMARY KEY,
    instruction TEXT,
    ir_signature TEXT,
    status TEXT,
    failure_types TEXT DEFAULT '[]',
    repair_actions TEXT DEFAULT '[]',
    tool_seq TEXT DEFAULT '[]',
    keywords TEXT DEFAULT '[]',
    measured_summary TEXT DEFAULT '{}',
    created TEXT
);
CREATE TABLE IF NOT EXISTS failure_patterns (
    id INTEGER PRIMARY KEY,
    keyword TEXT,
    failure_type TEXT,
    occurrence_count INTEGER DEFAULT 1,
    suggested_fix TEXT DEFAULT '',
    last_seen TEXT,
    UNIQUE(keyword, failure_type)
);
CREATE TABLE IF NOT EXISTS proactive_hints (
    keyword TEXT PRIMARY KEY,
    pitfall_text TEXT,
    suggested_params TEXT DEFAULT '{}',
    failure_types TEXT DEFAULT '[]',
    occurrence_count INTEGER DEFAULT 1,
    updated TEXT
);
"""

# Columns added after the initial schema; applied by _migrate().
_MIGRATIONS = [
    "ALTER TABLE example_learnings ADD COLUMN category TEXT DEFAULT ''",
    "ALTER TABLE example_learnings ADD COLUMN keywords TEXT DEFAULT ''",
]


# Words that carry no design meaning when matching a user prompt to a
# learned part; everything else is fair game.
_STOP = {"a", "an", "the", "and", "or", "of", "to", "for", "with", "in",
         "on", "make", "create", "build", "design", "part", "model",
         "from", "me", "please", "new", "my", "it", "is", "are",
         "this", "that", "have", "want", "need", "like", "can", "you"}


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
            self._migrate(conn)
            conn.commit()
            self._local.conn = conn
        return conn

    def _migrate(self, conn):
        """Apply additive schema changes to databases created before a column
        existed. Each ALTER is wrapped so already-migrated DBs stay intact."""
        for stmt in _MIGRATIONS:
            try:
                conn.execute(stmt)
            except sqlite3.OperationalError:
                pass  # duplicate column - already migrated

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

    # -- FreeCAD example learning ----------------------------------------

    def record_example(self, file, h, recipe, dims, category=None,
                       keywords=None):
        """Store (or refresh) what was learned from one FreeCAD example file.
        category/keywords come from the file's location/name (e.g. the
        library category dir); both default to empty strings for legacy rows."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO example_learnings (file, hash, recipe, dims,"
                " category, keywords, learned_at) VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(file) DO UPDATE SET hash=excluded.hash,"
                " recipe=excluded.recipe, dims=excluded.dims,"
                " category=excluded.category, keywords=excluded.keywords,"
                " learned_at=excluded.learned_at",
                (file, h, json.dumps(recipe), json.dumps(dims),
                 category or "", json.dumps(keywords or []), now))

    def has_example(self, file, h):
        """True if this example file was already learned with this content
        hash (so repeated server starts are idempotent)."""
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT hash FROM example_learnings WHERE file=?", (file,))
            row = cur.fetchone()
        return row is not None and row[0] == h

    def example_summaries(self):
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT file, recipe, dims, category, keywords"
                " FROM example_learnings ORDER BY file")
            rows = cur.fetchall()
        out = []
        for r in rows:
            out.append({"file": r[0], "recipe": json.loads(r[1]),
                        "dims": json.loads(r[2]), "category": r[3] or "",
                        "keywords": json.loads(r[4] or "[]")})
        return out

    def known_examples(self, recipe=None, keywords=None, limit=5):
        """Find learned examples that match a build - either by sharing the
        same feature recipe (exact feature-signature match) or by having
        keywords in common with the user's prompt. Ordered by keyword overlap
        then file name. Used to surface 'RELATED DESIGNS' to the model."""
        kw = [k.lower() for k in (keywords or []) if k]
        rows = self.example_summaries()
        scored = []
        for s in rows:
            score = 0
            if recipe and s["recipe"] == recipe:
                score += 100
            if kw and s.get("keywords"):
                overlap = len(set(kw) & set(k.lower() for k in s["keywords"]))
                score += overlap * 10
            if score:
                scored.append((score, s))
        scored.sort(key=lambda t: (-t[0], t[1]["file"]))
        return [s for _, s in scored[:limit]]

    # -- build123d / parametric CAD concept knowledge --------------------

    def upsert_cad_knowledge(self, key, keywords, concept, idiom, recipe,
                             dims, source="", learned_at=None):
        """Store (or refresh) one learned CAD concept (e.g. from the build123d
        docs): keywords trigger it, concept is the modeling idea, idiom is the
        reference code, recipe is the CelidusAI tool sequence."""
        now = learned_at or time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO cad_knowledge (key, keywords, concept, idiom,"
                " recipe, dims, source, learned_at) VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET keywords=excluded.keywords,"
                " concept=excluded.concept, idiom=excluded.idiom,"
                " recipe=excluded.recipe, dims=excluded.dims,"
                " source=excluded.source, learned_at=excluded.learned_at",
                (key, json.dumps(keywords), concept, idiom,
                 json.dumps(recipe), json.dumps(dims), source, now))

    def cad_knowledge_all(self, source=None):
        """All stored CAD concept records, newest first."""
        with self._lock:
            conn = self._conn()
            if source:
                cur = conn.execute(
                    "SELECT key, keywords, concept, idiom, recipe, dims,"
                    " source FROM cad_knowledge WHERE source=?"
                    " ORDER BY rowid", (source,))
            else:
                cur = conn.execute(
                    "SELECT key, keywords, concept, idiom, recipe, dims,"
                    " source FROM cad_knowledge ORDER BY rowid")
            rows = cur.fetchall()
        out = []
        for r in rows:
            out.append({"key": r[0], "keywords": json.loads(r[1]),
                        "concept": r[2], "idiom": r[3],
                        "recipe": json.loads(r[4]), "dims": json.loads(r[5]),
                        "source": r[6]})
        return out

    def cad_knowledge_for(self, keywords, limit=4):
        """Top CAD concepts whose keywords overlap the given prompt keywords
        (stem-tolerant: 'counterbored' hits 'counterbore'). Used to surface
        'CAD CONCEPTS' into a build's system prompt."""
        kw = [k.lower() for k in (keywords or []) if k]
        if not kw:
            return []
        scored = []
        for k in self.cad_knowledge_all():
            overlap = 0
            for wa in kw:
                for wb in k["keywords"]:
                    if wa == wb or wa.startswith(wb) or wb.startswith(wa):
                        overlap += 1
            if overlap:
                scored.append((overlap, k))
        scored.sort(key=lambda t: -t[0])
        return [k for _, k in scored[:limit]]

    # -- self-healing: build outcomes + failure patterns + proactive hints --

    def record_outcome(self, instruction, ir_signature, status,
                        failure_types=None, repair_actions=None,
                        tool_seq=None, keywords=None,
                        measured_summary=None):
        """Record one build outcome (pass OR fail) so the self-healing loop
        can mine recurring failure patterns from accumulated data."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO build_outcomes (instruction, ir_signature,"
                " status, failure_types, repair_actions, tool_seq, keywords,"
                " measured_summary, created) VALUES (?,?,?,?,?,?,?,?,?)",
                (instruction or "", ir_signature or "", status,
                 json.dumps(failure_types or []),
                 json.dumps(repair_actions or []),
                 json.dumps(tool_seq or []),
                 json.dumps(keywords or []),
                 json.dumps(measured_summary or {}), now))

    def get_recent_outcomes(self, limit=500):
        """Recent build outcomes, newest first, for pattern mining."""
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT id, instruction, ir_signature, status, failure_types,"
                " repair_actions, tool_seq, keywords, measured_summary, created"
                " FROM build_outcomes ORDER BY id DESC LIMIT ?", (limit,))
            rows = cur.fetchall()
        return [{"id": r[0], "instruction": r[1], "ir_signature": r[2],
                 "status": r[3], "failure_types": json.loads(r[4] or "[]"),
                 "repair_actions": json.loads(r[5] or "[]"),
                 "tool_seq": json.loads(r[6] or "[]"),
                 "keywords": json.loads(r[7] or "[]"),
                 "measured_summary": json.loads(r[8] or "{}"),
                 "created": r[9]}
                for r in rows]

    def upsert_failure_pattern(self, keyword, failure_type, suggested_fix=""):
        """Insert or increment a (keyword, failure_type) pattern."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO failure_patterns (keyword, failure_type,"
                " occurrence_count, suggested_fix, last_seen)"
                " VALUES (?,?,1,?,?)"
                " ON CONFLICT(keyword, failure_type) DO UPDATE SET"
                " occurrence_count=occurrence_count+1,"
                " suggested_fix=excluded.suggested_fix,"
                " last_seen=excluded.last_seen",
                (keyword, failure_type, suggested_fix, now))

    def get_failure_patterns(self, keyword=None):
        """Failure patterns, optionally filtered by keyword."""
        with self._lock:
            conn = self._conn()
            if keyword:
                cur = conn.execute(
                    "SELECT keyword, failure_type, occurrence_count,"
                    " suggested_fix, last_seen FROM failure_patterns"
                    " WHERE keyword=? ORDER BY occurrence_count DESC",
                    (keyword,))
            else:
                cur = conn.execute(
                    "SELECT keyword, failure_type, occurrence_count,"
                    " suggested_fix, last_seen FROM failure_patterns"
                    " ORDER BY occurrence_count DESC")
            rows = cur.fetchall()
        return [{"keyword": r[0], "failure_type": r[1],
                 "occurrence_count": r[2], "suggested_fix": r[3],
                 "last_seen": r[4]}
                for r in rows]

    def set_proactive_hint(self, keyword, pitfall_text,
                           suggested_params=None, failure_types=None,
                           occurrence_count=1):
        """Upsert a proactive hint for a keyword (replaces if exists)."""
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO proactive_hints (keyword, pitfall_text,"
                " suggested_params, failure_types, occurrence_count, updated)"
                " VALUES (?,?,?,?,?,?)"
                " ON CONFLICT(keyword) DO UPDATE SET"
                " pitfall_text=excluded.pitfall_text,"
                " suggested_params=excluded.suggested_params,"
                " failure_types=excluded.failure_types,"
                " occurrence_count=excluded.occurrence_count,"
                " updated=excluded.updated",
                (keyword, pitfall_text,
                 json.dumps(suggested_params or {}),
                 json.dumps(failure_types or []),
                 occurrence_count, now))

    def get_proactive_hints(self, keywords):
        """Proactive hints whose keyword matches any of the given prompt
        keywords (stem-tolerant: 'flanged' hits 'flange')."""
        kw = [k.lower() for k in (keywords or []) if k]
        if not kw:
            return []
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT keyword, pitfall_text, suggested_params,"
                " failure_types, occurrence_count FROM proactive_hints")
            rows = cur.fetchall()
        out = []
        for r in rows:
            hint_kw = r[0].lower()
            if any(ha == hint_kw or ha.startswith(hint_kw) or hint_kw.startswith(ha)
                   for ha in kw):
                out.append({"keyword": r[0], "pitfall_text": r[1],
                            "suggested_params": json.loads(r[2] or "{}"),
                            "failure_types": json.loads(r[3] or "[]"),
                            "occurrence_count": r[4]})
        return out

    def get_all_proactive_hints(self):
        """All proactive hints (for debugging / inspection)."""
        with self._lock:
            conn = self._conn()
            cur = conn.execute(
                "SELECT keyword, pitfall_text, suggested_params,"
                " failure_types, occurrence_count, updated"
                " FROM proactive_hints ORDER BY occurrence_count DESC")
            rows = cur.fetchall()
        return [{"keyword": r[0], "pitfall_text": r[1],
                 "suggested_params": json.loads(r[2] or "{}"),
                 "failure_types": json.loads(r[3] or "[]"),
                 "occurrence_count": r[4], "updated": r[5]}
                for r in rows]

    def clear_proactive_hints(self):
        """Drop all proactive hints so the miner can re-derive them."""
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM proactive_hints")

    def close(self):
        try:
            with self._lock:
                conn = self._conn()
            conn.close()
        except Exception:  # noqa: BLE001
            pass