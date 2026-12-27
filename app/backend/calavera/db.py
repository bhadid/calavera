"""SQLite persistence: jobs, their log lines, sessions, and the settings document.

One connection guarded by a lock. Every call is a short, local operation, so
it is safe to call from the event loop without a thread hop. Without a path
the database lives in memory only (CALAVERA_IN_MEMORY=1).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    url         TEXT NOT NULL,
    kind        TEXT NOT NULL,
    storefront  TEXT NOT NULL,
    apple_id    TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    artist      TEXT NOT NULL DEFAULT '',
    artists     TEXT NOT NULL DEFAULT '[]',
    artwork_url TEXT NOT NULL DEFAULT '',
    artwork_colors TEXT NOT NULL DEFAULT 'null',
    status      TEXT NOT NULL,
    stage       TEXT NOT NULL DEFAULT '',
    progress    REAL NOT NULL DEFAULT 0,
    detail      TEXT NOT NULL DEFAULT '',
    error       TEXT NOT NULL DEFAULT '',
    result      TEXT NOT NULL DEFAULT '[]',
    options     TEXT NOT NULL DEFAULT '{}',
    session_id  TEXT NOT NULL DEFAULT '',
    session_name TEXT NOT NULL DEFAULT '',
    restricted  INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL,
    started_at  REAL,
    finished_at REAL,
    fetched_at  REAL
);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs (created_at);
CREATE TABLE IF NOT EXISTS job_logs (
    job_id TEXT NOT NULL REFERENCES jobs (id) ON DELETE CASCADE,
    seq    INTEGER NOT NULL,
    ts     REAL NOT NULL,
    line   TEXT NOT NULL,
    PRIMARY KEY (job_id, seq)
);
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    access     TEXT NOT NULL,
    name       TEXT NOT NULL,
    person     TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    seen_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_JSON_COLUMNS = ("result", "options", "artists", "artwork_colors")

# Columns added since the first release, added to databases made before.
_ADDED_COLUMNS = {
    "artists": "TEXT NOT NULL DEFAULT '[]'",
    "artwork_colors": "TEXT NOT NULL DEFAULT 'null'",
    "fetched_at": "REAL",
    # Who added the job: the session's id (never its token) and its name,
    # which stays with the job after the session ended. Empty: not known.
    "session_id": "TEXT NOT NULL DEFAULT ''",
    "session_name": "TEXT NOT NULL DEFAULT ''",
    # Added with restricted access: never goes to the library.
    "restricted": "INTEGER NOT NULL DEFAULT 0",
}


class Database:
    def __init__(self, path: Path | None) -> None:
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path or ":memory:", check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)")}
            for name, definition in _ADDED_COLUMNS.items():
                if name not in columns:
                    self._conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
            # Since 0.21.0: who uses a browser with restricted access.
            if "person" not in {row["name"] for row in self._conn.execute("PRAGMA table_info(sessions)")}:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN person TEXT NOT NULL DEFAULT ''")
            # Until 0.19.0 a job without a destination went to the library.
            self._conn.execute(
                "UPDATE jobs SET options = json_set(options, '$.destination', 'library') "
                "WHERE json_extract(options, '$.destination') IS NULL"
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- jobs ------------------------------------------------------------------
    @staticmethod
    def _job(row: sqlite3.Row) -> dict[str, Any]:
        job = dict(row)
        for col in _JSON_COLUMNS:
            job[col] = json.loads(job[col])
        job["restricted"] = bool(job["restricted"])
        return job

    def insert_job(self, job: dict[str, Any]) -> None:
        row = {**job, **{c: json.dumps(job[c]) for c in _JSON_COLUMNS if c in job}}
        cols = ", ".join(row)
        marks = ", ".join(f":{c}" for c in row)
        with self._lock:
            self._conn.execute(f"INSERT INTO jobs ({cols}) VALUES ({marks})", row)

    def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        for col in _JSON_COLUMNS:
            if col in fields:
                fields[col] = json.dumps(fields[col])
        sets = ", ".join(f"{c} = :{c}" for c in fields)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {sets} WHERE id = :id", {**fields, "id": job_id})

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def list_jobs(self, statuses: Iterable[str] | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM jobs", []
        if statuses is not None:
            args = list(statuses)
            sql += f" WHERE status IN ({', '.join('?' * len(args))})"
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY created_at DESC", args).fetchall()
        return [self._job(r) for r in rows]

    def job_session(self, job_id: str) -> str:
        """The id of the session that added a job; empty if not known."""
        with self._lock:
            row = self._conn.execute("SELECT session_id FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return row[0] if row else ""

    def orphaned_jobs(self) -> list[str]:
        """Waiting jobs added with restricted access by a session that ended."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' AND restricted AND session_id NOT IN (SELECT id FROM sessions)"
            ).fetchall()
        return [row[0] for row in rows]

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    # -- logs ------------------------------------------------------------------
    def append_log(self, job_id: str, line: str, keep: int = 1000) -> None:
        with self._lock:
            seq = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM job_logs WHERE job_id = ?", (job_id,)
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO job_logs (job_id, seq, ts, line) VALUES (?, ?, ?, ?)",
                (job_id, seq, time.time(), line),
            )
            if seq % 100 == 0:
                self._conn.execute("DELETE FROM job_logs WHERE job_id = ? AND seq <= ?", (job_id, seq - keep))

    def get_logs(self, job_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq, ts, line FROM job_logs WHERE job_id = ? ORDER BY seq", (job_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- sessions ----------------------------------------------------------------
    # Every change is one statement on the rows it concerns: a session that
    # was ended cannot come back through another one being written.
    def insert_session(self, session: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, token_hash, access, name, created_at, seen_at) "
                "VALUES (:id, :token_hash, :access, :name, :created_at, :seen_at)", session)

    def get_session(self, *token_hashes: str) -> dict[str, Any] | None:
        """The session with one of these hashes (see auth.token_keys)."""
        marks = ", ".join("?" * len(token_hashes))
        with self._lock:
            row = self._conn.execute(f"SELECT * FROM sessions WHERE token_hash IN ({marks})", token_hashes).fetchone()
        return dict(row) if row else None

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM sessions ORDER BY seen_at DESC, created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def touch_session(self, session_id: str, now: float) -> None:
        with self._lock:
            self._conn.execute("UPDATE sessions SET seen_at = ? WHERE id = ?", (now, session_id))

    def rename_session(self, session_id: str, name: str, person: str, label: str) -> bool:
        """`label`: what the jobs it added say, made from the two."""
        with self._lock:
            found = self._conn.execute(
                "UPDATE sessions SET name = ?, person = ? WHERE id = ?", (name, person, session_id)).rowcount > 0
            if found:
                self._conn.execute("UPDATE jobs SET session_name = ? WHERE session_id = ?", (label, session_id))
        return found

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            return self._conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,)).rowcount > 0

    def delete_sessions(self, keep: str = "", access: str | None = None) -> int:
        """End every session but `keep`, or only those with `access`;
        returns how many."""
        with self._lock:
            return self._conn.execute(
                "DELETE FROM sessions WHERE id != ? AND access = COALESCE(?, access)", (keep, access)).rowcount

    def prune_sessions(self, seen_before: float, limit: int) -> None:
        """Drop sessions not used since `seen_before`, and of each kind of
        access all but the `limit` last used ones."""
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE seen_at < ?", (seen_before,))
            self._conn.execute(
                "DELETE FROM sessions WHERE id IN (SELECT id FROM (SELECT id, ROW_NUMBER() OVER "
                "(PARTITION BY access ORDER BY seen_at DESC, created_at DESC) AS place FROM sessions) WHERE place > ?)",
                (limit,))

    # -- key/value ---------------------------------------------------------------
    def get_kv(self, key: str) -> Any | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def delete_kv(self, key: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM kv WHERE key = ?", (key,))

    def set_kv(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
