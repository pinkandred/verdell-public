"""Verdell's own SQLite store.

Verdell meaning (members, projects, executions, artifacts, handoffs, reviews) lives here.
Hermes execution transcripts live in Hermes's ``state.db``. The two share identifiers,
never tables.

Rules carried from the frozen Verdell storage discipline (invariant I6):

* every write goes through :meth:`Database.transaction`;
* every store prefixes its tables (``coll_``, ``proj_``, ``route_``, ``exec_``, ``art_``,
  ``hand_``, ``rev_``);
* every store declares a schema version and an ordered migration list with exactly one
  entry per version;
* a database written by a newer build is refused rather than silently misread.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Sequence


class SchemaTooNew(RuntimeError):
    """The database was written by a newer Verdell than this one."""


Migration = tuple[int, str]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA busy_timeout = 5000")
        with self.transaction() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS verdell_schema ("
                " store TEXT PRIMARY KEY, version INTEGER NOT NULL, updated_at REAL NOT NULL)"
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def read(self, sql: str, params: Sequence = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params))

    def read_one(self, sql: str, params: Sequence = ()) -> sqlite3.Row | None:
        rows = self.read(sql, params)
        return rows[0] if rows else None

    def migrate(self, store: str, schema_version: int, migrations: Sequence[Migration]) -> None:
        steps = [n for n, _ in migrations]
        if steps != list(range(1, schema_version + 1)):
            raise ValueError(f"{store}: migrations must be exactly 1..{schema_version}, got {steps}")
        with self.transaction() as conn:
            row = conn.execute("SELECT version FROM verdell_schema WHERE store = ?", (store,)).fetchone()
            current = row["version"] if row else 0
            if current > schema_version:
                raise SchemaTooNew(f"{store} schema v{current} is newer than this build (v{schema_version})")
            for number, sql in migrations:
                if number > current:
                    _run_script(conn, sql)
            conn.execute(
                "INSERT INTO verdell_schema(store, version, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(store) DO UPDATE SET version = excluded.version, updated_at = excluded.updated_at",
                (store, schema_version, time.time()),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _run_script(conn: sqlite3.Connection, sql: str) -> None:
    # executescript() would COMMIT the surrounding transaction; run statements one by one instead.
    for statement in (s.strip() for s in sql.split(";")):
        if statement:
            conn.execute(statement)
