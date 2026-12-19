"""SQLite persistence layer.

Design notes
------------
* Runtime reads never hit SQLite: every student, question and setting is loaded
  into memory at startup.  SQLite is only used for writes and for the initial
  load, so the gevent event loop is not blocked by SELECTs.
* Writes are tiny and batched by the store's flusher (one transaction per
  second for battle/stat updates).  Admin CRUD writes are immediate because
  they are rare and need to be visible in the UI right away.
* WAL + synchronous=NORMAL gives good crash behaviour with low write latency.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_no TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    klass TEXT NOT NULL DEFAULT '',
    pwd_hash TEXT NOT NULL,
    must_change INTEGER NOT NULL DEFAULT 1,
    battle_score INTEGER NOT NULL DEFAULT 0,
    training_score INTEGER NOT NULL DEFAULT 0,
    elimination_score INTEGER NOT NULL DEFAULT 0,
    games INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    training_sessions INTEGER NOT NULL DEFAULT 0,
    stars INTEGER NOT NULL DEFAULT 0,
    token_ver INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stem TEXT NOT NULL,
    options TEXT NOT NULL,
    answer INTEGER NOT NULL,
    explanation TEXT NOT NULL DEFAULT '',
    tag TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS appeals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL,
    student_no TEXT NOT NULL,
    student_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    resolved_at REAL
);

CREATE TABLE IF NOT EXISTS ai_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_no TEXT NOT NULL,
    student_name TEXT NOT NULL,
    question_id INTEGER,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'auto',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS battles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    mode TEXT NOT NULL,
    players TEXT NOT NULL,
    winner_no TEXT,
    scores TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    duration REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS wrong_answers (
    student_no TEXT NOT NULL,
    question_id INTEGER NOT NULL,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    mastered INTEGER NOT NULL DEFAULT 0,
    last_choice INTEGER NOT NULL DEFAULT -1,
    updated_at REAL NOT NULL,
    PRIMARY KEY (student_no, question_id)
);

CREATE TABLE IF NOT EXISTS mastered (
    student_no TEXT NOT NULL,
    question_id INTEGER NOT NULL,
    mastered_at REAL NOT NULL,
    PRIMARY KEY (student_no, question_id)
);

CREATE TABLE IF NOT EXISTS challenge_log (
    student_no TEXT NOT NULL,
    target_no TEXT NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (student_no, target_no, day)
);

CREATE INDEX IF NOT EXISTS idx_wrong_student ON wrong_answers (student_no);
CREATE INDEX IF NOT EXISTS idx_ai_logs_time ON ai_logs (created_at);
CREATE INDEX IF NOT EXISTS idx_battles_time ON battles (created_at);
"""


class Database:
    """Single-connection SQLite wrapper.

    A single connection + RLock keeps the code simple and is safe here: all
    callers run in the same gevent hub, operations are sub-millisecond, and
    the store batches hot-path writes.
    """

    def __init__(self, path: str) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, timeout=10.0
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA wal_autocheckpoint=200")
        self.init_schema()

    # ------------------------------------------------------------------ schema
    def init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(SCHEMA)
            # lightweight migration for databases created before last_choice
            cols = [r["name"] for r in self._conn.execute("PRAGMA table_info(wrong_answers)")]
            if "last_choice" not in cols:
                self._conn.execute(
                    "ALTER TABLE wrong_answers ADD COLUMN last_choice INTEGER NOT NULL DEFAULT -1"
                )
            self._conn.commit()

    # ------------------------------------------------------------------ basics
    def execute(self, sql: str, params: Iterable[Any] = (), *, commit: bool = True) -> int:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            if commit:
                self._conn.commit()
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> int:
        rows = [tuple(r) for r in rows]
        if not rows:
            return 0
        with self._lock:
            cur = self._conn.executemany(sql, rows)
            self._conn.commit()
            return cur.rowcount

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchone()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Explicit transaction for multi-statement writes."""
        with self._lock:
            try:
                self._conn.execute("BEGIN")
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
            finally:
                self._conn.close()
