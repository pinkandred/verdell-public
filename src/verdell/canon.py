"""Canon: accepted project truth.

Canon is Verdell meaning. It is what has been decided for a project and holds until Chris changes it. It is
not runtime memory: the runtime's notes about how to get work done are operational and live in the runtime;
Canon is what the work must stay true to.

Entries are ``accepted`` (Canon), ``proposed`` (a member or Verdell suggests it; Chris decides), or ``retired``.
Only a human decision, or Verdell acting on Chris's explicit instruction in conversation, accepts an entry.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .history import events as history
from .ids import new_id
from .storage import Database

ACCEPTED = "accepted"
PROPOSED = "proposed"
RETIRED = "retired"
REJECTED = "rejected"
CATEGORIES = ("World & Lore", "Visual", "Characters", "Narrative", "Technical", "Audio", "Direction", "Other")

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_canon (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          category TEXT NOT NULL,
          title TEXT NOT NULL,
          content TEXT NOT NULL,
          status TEXT NOT NULL,
          source_artifact_id TEXT NOT NULL,
          proposed_by TEXT NOT NULL,
          decided_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_canon_project_idx ON proj_canon(project_id, status, created_at)
    """),
)


@dataclass(frozen=True, slots=True)
class CanonEntry:
    id: str
    project_id: str
    category: str
    title: str
    content: str
    status: str
    source_artifact_id: str
    proposed_by: str
    decided_by: str
    created_at: float
    updated_at: float

    def as_product(self) -> dict:
        return {"id": self.id, "category": self.category, "title": self.title, "content": self.content,
                "status": self.status, "authoritative_source": self.source_artifact_id or self.decided_by,
                "source": self.decided_by or self.proposed_by,
                "proposed_by": self.proposed_by}


class CanonStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("canon", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    def add(self, *, project_id: str, title: str, content: str, category: str = "Other", status: str = ACCEPTED,
            source_artifact_id: str = "", proposed_by: str = "human:chris", decided_by: str = "") -> CanonEntry:
        title, content = " ".join((title or "").split())[:160], (content or "").strip()[:8000]
        if not title or not content:
            raise ValueError("a Canon entry needs a title and content")
        if category not in CATEGORIES:
            category = "Other"
        now = time.time()
        entry_id = new_id("canon")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_canon VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (entry_id, project_id, category, title, content, status, source_artifact_id, proposed_by,
                          decided_by if status == ACCEPTED else "", now, now))
            history.append(conn, project_id=project_id, kind=f"canon.{status}", ref_kind="canon", ref_id=entry_id,
                           at=now, weight=history.HEADLINE if status == ACCEPTED else history.ORDINARY,
                           actor=decided_by or proposed_by, summary=f"Canon {_VERB.get(status, status)}: {title}",
                           search=f"{title} {category} {content[:400]}",
                           refs={"category": category, "material": source_artifact_id, "proposed_by": proposed_by})
        return self.get(entry_id)

    def get(self, entry_id: str) -> CanonEntry:
        row = self._db.read_one("SELECT * FROM proj_canon WHERE id = ?", (entry_id,))
        if row is None:
            raise LookupError(entry_id)
        return _entry(row)

    def list(self, project_id: str, status: str | None = ACCEPTED) -> list[CanonEntry]:
        if status is None:
            rows = self._db.read("SELECT * FROM proj_canon WHERE project_id = ? ORDER BY created_at", (project_id,))
        else:
            rows = self._db.read("SELECT * FROM proj_canon WHERE project_id = ? AND status = ? ORDER BY created_at",
                                 (project_id, status))
        return [_entry(r) for r in rows]

    def decide(self, entry_id: str, *, accept: bool, decided_by: str) -> CanonEntry:
        if not decided_by.startswith(("human:", "system:")):
            raise PermissionError("only Chris (or Verdell acting on his instruction) decides Canon")
        with self._db.transaction() as conn:
            now = time.time()
            conn.execute("UPDATE proj_canon SET status = ?, decided_by = ?, updated_at = ? WHERE id = ?",
                         (ACCEPTED if accept else REJECTED, decided_by, now, entry_id))
            _status_event(conn, entry_id, ACCEPTED if accept else REJECTED, decided_by, now)
        return self.get(entry_id)

    def update(self, entry_id: str, *, title: str | None = None, content: str | None = None,
               category: str | None = None) -> CanonEntry:
        current = self.get(entry_id)
        with self._db.transaction() as conn:
            now = time.time()
            conn.execute("UPDATE proj_canon SET title = ?, content = ?, category = ?, updated_at = ? WHERE id = ?",
                         (title or current.title, content or current.content,
                          category if category in CATEGORIES else current.category, now, entry_id))
            # The wording is edited in place (Canon keeps no versions), so history records that it changed and when.
            history.append(conn, project_id=current.project_id, kind="canon.edited", ref_kind="canon", ref_id=entry_id,
                           at=now, actor="human:chris", summary=f"Canon edited: {title or current.title}",
                           search=f"{current.title} {title or ''}")
        return self.get(entry_id)

    def retire(self, entry_id: str) -> CanonEntry:
        with self._db.transaction() as conn:
            now = time.time()
            conn.execute("UPDATE proj_canon SET status = ?, updated_at = ? WHERE id = ?",
                         (RETIRED, now, entry_id))
            _status_event(conn, entry_id, RETIRED, "human:chris", now)
        return self.get(entry_id)


_VERB = {ACCEPTED: "accepted", PROPOSED: "proposed", RETIRED: "retired", REJECTED: "rejected"}


def _status_event(conn, entry_id: str, status: str, actor: str, at: float) -> None:
    row = conn.execute("SELECT project_id, title FROM proj_canon WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        return
    history.append(conn, project_id=row["project_id"], kind=f"canon.{status}", ref_kind="canon", ref_id=entry_id,
                   at=at, weight=history.HEADLINE, actor=actor, summary=f"Canon {_VERB.get(status, status)}: {row['title']}",
                   search=row["title"])


def _entry(row) -> CanonEntry:
    return CanonEntry(id=row["id"], project_id=row["project_id"], category=row["category"], title=row["title"],
                      content=row["content"], status=row["status"], source_artifact_id=row["source_artifact_id"],
                      proposed_by=row["proposed_by"], decided_by=row["decided_by"], created_at=row["created_at"],
                      updated_at=row["updated_at"])
