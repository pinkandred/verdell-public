"""The project's history index: an append-only list of what happened, each entry pointing at the record that proves it.

History is immutable; the present may adopt an old state. An event never copies a record's body (a decision's text,
a practice's method, a file, a transcript). It holds only enough to order and relate history: the project, when it
happened (``at``, from the authoritative record) and in what order it was recorded (``seq``), what kind of thing
happened, who did it, the record it points at, related ids (turn, execution, session, checkpoint, materials, the
record it replaced), and a short summary a person can read. The authoritative data stays where it already lives.

Stores append their event in the same transaction as the write it describes, so a record and its history commit
together. Nothing updates or deletes an event: SQLite triggers refuse it.

``precision`` says how far the time can be trusted: ``exact`` (written when it happened, or taken from an immutable
timestamp) or ``approximate`` (reconstructed for a record older than this index from a mutable ``updated_at``).
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass, field

from ..ids import new_id
from ..storage import Database

EXACT, APPROXIMATE = "exact", "approximate"

#: How much an event matters to a person reading history: 2 headline, 1 ordinary, 0 detail (kept for provenance and
#: snapshots, left out of a timeline unless asked).
HEADLINE, ORDINARY, DETAIL = 2, 1, 0

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_events (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          id TEXT NOT NULL UNIQUE,
          project_id TEXT NOT NULL,
          at REAL NOT NULL,
          kind TEXT NOT NULL,
          weight INTEGER NOT NULL,
          actor TEXT NOT NULL,
          system TEXT NOT NULL,
          ref_kind TEXT NOT NULL,
          ref_id TEXT NOT NULL,
          supersedes TEXT NOT NULL,
          refs_json TEXT NOT NULL,
          summary TEXT NOT NULL,
          precision TEXT NOT NULL,
          recorded_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_events_project_idx ON proj_events(project_id, at, seq);
        CREATE INDEX IF NOT EXISTS proj_events_ref_idx ON proj_events(ref_kind, ref_id);
        CREATE VIRTUAL TABLE IF NOT EXISTS proj_event_index USING fts5(
          event_id UNINDEXED, project_id UNINDEXED, text, tokenize = 'porter unicode61'
        );
        CREATE TABLE IF NOT EXISTS proj_event_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL
        )
    """),
)

#: Trigger bodies hold semicolons, so they are created one statement at a time (the migration runner splits on ';').
_IMMUTABLE = (
    "CREATE TRIGGER IF NOT EXISTS proj_events_no_update BEFORE UPDATE ON proj_events "
    "BEGIN SELECT RAISE(ABORT, 'project history is immutable'); END",
    "CREATE TRIGGER IF NOT EXISTS proj_events_no_delete BEFORE DELETE ON proj_events "
    "BEGIN SELECT RAISE(ABORT, 'project history is immutable'); END",
)

def ensure(db: Database) -> None:
    """Create the history index if this database does not have it yet. Every store that writes history calls this,
    so an event can always be appended in the same transaction as its record."""
    if getattr(db, "_history_ready", False):
        return
    db.migrate("history", _SCHEMA_VERSION, _MIGRATIONS)
    with db.transaction() as conn:
        for statement in _IMMUTABLE:
            conn.execute(statement)
        conn.execute("INSERT OR IGNORE INTO proj_event_meta VALUES ('capture_since', ?)", (repr(time.time()),))
    db._history_ready = True


_ABSOLUTE = re.compile(r"(?<![\w.:/])(?:/|~/)(?:[\w.@+-]+/)+([\w.@+-]+)")


def clean(text: str, limit: int = 200) -> str:
    """A summary a person reads: one line, no workstation paths (a path becomes its last part)."""
    text = _ABSOLUTE.sub(lambda m: m.group(1), " ".join(str(text or "").split()))
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def append(conn: sqlite3.Connection, *, project_id: str, kind: str, ref_kind: str, ref_id: str, summary: str,
           at: float | None = None, weight: int = ORDINARY, actor: str = "", system: str = "", supersedes: str = "",
           refs: dict | None = None, search: str = "", precision: str = EXACT, once: bool = False) -> str | None:
    """Append one event inside the caller's transaction. ``once`` skips it when the same record already has an event
    of this kind (creation events, and anything a backfill might also derive). Returns the event id, or ``None``."""
    if not (project_id or "").startswith("prj_"):
        return None
    if once and conn.execute("SELECT 1 FROM proj_events WHERE ref_kind = ? AND ref_id = ? AND kind = ? LIMIT 1",
                             (ref_kind, ref_id, kind)).fetchone():
        return None
    event_id = new_id("project_event")
    now = time.time()
    refs = {k: v for k, v in (refs or {}).items() if v not in (None, "", [], {})}
    summary = clean(summary)
    conn.execute("INSERT INTO proj_events(id, project_id, at, kind, weight, actor, system, ref_kind, ref_id, supersedes,"
                 " refs_json, summary, precision, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (event_id, project_id, now if at is None else at, kind, weight, actor or "", system or "", ref_kind,
                  ref_id, supersedes or "", json.dumps(refs), summary, precision, now))
    words = " ".join([summary, kind.replace(".", " ").replace("_", " "), _words_of(search)])
    conn.execute("INSERT INTO proj_event_index VALUES (?, ?, ?)", (event_id, project_id, clean(words, 1200)))
    return event_id


def _words_of(text: str) -> str:
    # File names read as words too: player_movement.gd → player movement gd.
    return re.sub(r"[_./\\-]+", " ", str(text or ""))


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    id: str
    project_id: str
    at: float
    kind: str
    weight: int
    actor: str
    system: str
    ref_kind: str
    ref_id: str
    supersedes: str
    refs: dict
    summary: str
    precision: str
    recorded_at: float
    score: float = field(default=0.0, compare=False)

    @property
    def order(self) -> tuple[float, int]:
        return (self.at, self.seq)


class EventStore:
    """Reading the index (writes go through :func:`append`)."""

    def __init__(self, db: Database) -> None:
        self._db = db
        ensure(db)

    def append(self, **fields) -> str | None:
        with self._db.transaction() as conn:
            return append(conn, **fields)

    def capture_since(self) -> float:
        row = self._db.read_one("SELECT value FROM proj_event_meta WHERE key = 'capture_since'")
        return float(row["value"]) if row else 0.0

    def meta(self, key: str) -> str:
        row = self._db.read_one("SELECT value FROM proj_event_meta WHERE key = ?", (key,))
        return row["value"] if row else ""

    def set_meta(self, key: str, value: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_event_meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (key, value))

    def get(self, event_id: str) -> Event:
        row = self._db.read_one("SELECT * FROM proj_events WHERE id = ?", (event_id,))
        if row is None:
            raise LookupError(event_id)
        return _event(row)

    def list(self, project_id: str, *, since: float | None = None, until: float | None = None, min_weight: int = 0,
             kinds: tuple[str, ...] = (), limit: int = 500) -> list[Event]:
        sql, args = "SELECT * FROM proj_events WHERE project_id = ? AND weight >= ?", [project_id, min_weight]
        if since is not None:
            sql += " AND at >= ?"
            args.append(since)
        if until is not None:
            sql += " AND at <= ?"
            args.append(until)
        if kinds:
            sql += f" AND kind IN ({','.join('?' for _ in kinds)})"
            args.extend(kinds)
        rows = self._db.read(sql + " ORDER BY at DESC, seq DESC LIMIT ?", (*args, limit))
        return sorted((_event(r) for r in rows), key=lambda e: e.order)

    def for_ref(self, ref_kind: str, ref_id: str) -> list[Event]:
        return [_event(r) for r in self._db.read(
            "SELECT * FROM proj_events WHERE ref_kind = ? AND ref_id = ? ORDER BY at, seq", (ref_kind, ref_id))]

    def mentioning(self, project_id: str, key: str, value: str) -> list[Event]:
        """Events whose related refs name ``value`` under ``key`` (e.g. every event of one turn)."""
        pattern = f'%"{key}": "{value}"%'
        return [_event(r) for r in self._db.read(
            "SELECT * FROM proj_events WHERE project_id = ? AND (refs_json LIKE ? OR ref_id = ?) ORDER BY at, seq",
            (project_id, pattern, value))]

    def search(self, project_id: str, words: list[str], limit: int = 60) -> list[Event]:
        """Events of this project whose index text shares words with the query, best first (BM25)."""
        terms = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in words]
        terms = [t for t in terms if t]
        if not terms:
            return []
        rows = self._db.read(
            "SELECT e.*, bm25(proj_event_index) AS rank FROM proj_event_index JOIN proj_events e "
            "ON e.id = proj_event_index.event_id WHERE proj_event_index MATCH ? AND proj_event_index.project_id = ? "
            "ORDER BY rank LIMIT ?", (" OR ".join(f"{t}*" for t in terms), project_id, limit))
        return [_event(r, score=-float(r["rank"])) for r in rows]

    def text_of(self, event_id: str) -> str:
        row = self._db.read_one("SELECT text FROM proj_event_index WHERE event_id = ?", (event_id,))
        return row["text"] if row else ""


def _event(row, score: float = 0.0) -> Event:
    return Event(row["seq"], row["id"], row["project_id"], row["at"], row["kind"], row["weight"], row["actor"],
                 row["system"], row["ref_kind"], row["ref_id"], row["supersedes"], json.loads(row["refs_json"] or "{}"),
                 row["summary"], row["precision"], row["recorded_at"], score)
