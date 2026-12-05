"""The Project Brain's records: what a project knows, its finished working sessions, and their searchable archive.

Universal project substrate: nothing here knows whether the project is creative, technical or anything else. A
working system (LAB, COLLECTIVE) archives its sessions here and reads the project's memory back into its prompts.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from ..history import events as history
from ..ids import new_id
from ..storage import Database

#: Kinds of durable project knowledge. Each answers a question a new working session asks, in any kind of project.
#: ``proof`` is how this project shows work is done (a test command, a review, a look at a render), not that a check
#: passed once.
MEMORY_KINDS = ("decision", "convention", "state", "thread", "constraint", "discovery", "proof")
ACTIVE, DEMOTED, SUPERSEDED = "active", "demoted", "superseded"

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_brain_memory (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          text TEXT NOT NULL,
          why TEXT NOT NULL,
          status TEXT NOT NULL,
          pinned INTEGER NOT NULL,
          source_json TEXT NOT NULL,
          replaces TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_brain_memory_project_idx ON proj_brain_memory(project_id, status);
        CREATE TABLE IF NOT EXISTS proj_sessions (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          system TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          title TEXT NOT NULL,
          started_at REAL NOT NULL,
          ended_at REAL NOT NULL,
          summary TEXT NOT NULL,
          consolidation_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_sessions_project_idx ON proj_sessions(project_id, ended_at);
        CREATE VIRTUAL TABLE IF NOT EXISTS proj_session_archive USING fts5(
          project_id UNINDEXED, session_id UNINDEXED, message_id UNINDEXED, role UNINDEXED, at UNINDEXED, content,
          tokenize = 'porter unicode61'
        )
    """),
    # Practice Memory: how the project has learned to succeed. Structured (method, applicability, what not to do,
    # evidence, provenance), searchable on its own, and versioned like memory (replaces / status / pinned).
    (2, """
        CREATE TABLE IF NOT EXISTS proj_practices (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL,
          body_json TEXT NOT NULL,
          triggers_json TEXT NOT NULL,
          evidence_json TEXT NOT NULL,
          strength_json TEXT NOT NULL,
          source_json TEXT NOT NULL,
          related_json TEXT NOT NULL,
          scope TEXT NOT NULL,
          status TEXT NOT NULL,
          pinned INTEGER NOT NULL,
          replaces TEXT NOT NULL,
          replaced_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_practices_project_idx ON proj_practices(project_id, status);
        CREATE VIRTUAL TABLE IF NOT EXISTS proj_practice_index USING fts5(
          practice_id UNINDEXED, project_id UNINDEXED, text, tokenize = 'porter unicode61'
        );
        CREATE TABLE IF NOT EXISTS proj_practice_uses (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          practice_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          subject TEXT NOT NULL,
          outcome TEXT NOT NULL,
          at REAL NOT NULL
        )
    """),
)


@dataclass(frozen=True, slots=True)
class Memory:
    id: str
    project_id: str
    kind: str
    text: str
    why: str
    status: str
    pinned: bool
    source: dict
    replaces: str
    created_at: float
    updated_at: float

    def as_product(self) -> dict:
        return {"id": self.id, "kind": self.kind, "text": self.text, "why": self.why, "status": self.status,
                "pinned": self.pinned, "source": self.source, "replaces": self.replaces,
                "created_at": self.created_at, "updated_at": self.updated_at}


@dataclass(frozen=True, slots=True)
class Session:
    id: str
    project_id: str
    system: str
    conversation_id: str
    title: str
    started_at: float
    ended_at: float
    summary: str
    consolidation: dict = field(default_factory=dict)

    def as_product(self) -> dict:
        return {"id": self.id, "system": self.system, "title": self.title, "started_at": self.started_at,
                "ended_at": self.ended_at, "summary": self.summary, "consolidation": self.consolidation}


class BrainStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("brain", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    # ── sessions and the archive ─────────────────────────────────────────────
    def archive_session(self, *, project_id: str, system: str, conversation_id: str, title: str, started_at: float,
                        messages: list) -> Session:
        now = time.time()
        session_id = new_id("project_session")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_sessions VALUES (?, ?, ?, ?, ?, ?, ?, '', '{}')",
                         (session_id, project_id, system, conversation_id, title, started_at, now))
            for message in messages:
                conn.execute("INSERT INTO proj_session_archive VALUES (?, ?, ?, ?, ?, ?)",
                             (project_id, session_id, message.id, message.role, message.created_at, message.content))
            history.append(conn, project_id=project_id, kind="session.archived", ref_kind="session",
                           ref_id=session_id, at=now, actor="human:chris", system=system,
                           summary=f"Fresh start: “{title}” archived", search=title,
                           refs={"conversation_id": conversation_id, "started_at": started_at,
                                 "messages": len(messages)})
        return self.session(session_id)

    def session(self, session_id: str) -> Session:
        row = self._db.read_one("SELECT * FROM proj_sessions WHERE id = ?", (session_id,))
        if row is None:
            raise LookupError(session_id)
        return _session(row)

    def sessions(self, project_id: str, limit: int = 30) -> list[Session]:
        return [_session(r) for r in self._db.read(
            "SELECT * FROM proj_sessions WHERE project_id = ? ORDER BY ended_at DESC LIMIT ?", (project_id, limit))]

    def set_session_outcome(self, session_id: str, *, summary: str, consolidation: dict, title: str = "") -> Session:
        with self._db.transaction() as conn:
            if title:
                conn.execute("UPDATE proj_sessions SET title = ? WHERE id = ?", (title, session_id))
            conn.execute("UPDATE proj_sessions SET summary = ?, consolidation_json = ? WHERE id = ?",
                         (summary, json.dumps(consolidation), session_id))
            applied = consolidation.get("applied") or []
            if applied or summary:
                row = conn.execute("SELECT project_id, system, title FROM proj_sessions WHERE id = ?",
                                   (session_id,)).fetchone()
                history.append(conn, project_id=row["project_id"], kind="session.consolidated", ref_kind="session",
                               ref_id=session_id, actor="verdell", system=row["system"],
                               weight=history.ORDINARY if applied else history.DETAIL,
                               summary=f"Session “{row['title']}” consolidated"
                                       + (f": {len(applied)} change{'s' if len(applied) != 1 else ''} to what the "
                                          "project knows" if applied else ""),
                               search=f"{row['title']} {summary}",
                               refs={"applied": [a.get("id") for a in applied if isinstance(a, dict)][:12]})
        return self.session(session_id)

    def search_archive(self, project_id: str, query: str, limit: int = 8) -> list[dict]:
        """Archived messages of this project that best match ``query`` (BM25)."""
        terms = _fts_terms(query)
        if not terms:
            return []
        rows = self._db.read(
            "SELECT session_id, message_id, role, at, content, bm25(proj_session_archive) AS rank, "
            "snippet(proj_session_archive, 5, '[', ']', ' … ', 24) AS snip "
            "FROM proj_session_archive WHERE proj_session_archive MATCH ? AND project_id = ? ORDER BY rank LIMIT ?",
            (" OR ".join(terms), project_id, limit))
        return [dict(r) for r in rows]

    # ── memory ───────────────────────────────────────────────────────────────
    def add_memory(self, *, project_id: str, kind: str, text: str, why: str = "", source: dict | None = None,
                   replaces: str = "", pinned: bool = False) -> Memory:
        if kind not in MEMORY_KINDS:
            kind = "discovery"
        now = time.time()
        memory_id = new_id("brain_memory")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_brain_memory VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (memory_id, project_id, kind, text.strip(), why.strip(), ACTIVE, int(pinned),
                          json.dumps(source or {}), replaces, now, now))
            if replaces:
                conn.execute("UPDATE proj_brain_memory SET status = ?, updated_at = ? WHERE id = ? AND project_id = ?",
                             (SUPERSEDED, now, replaces, project_id))
            _memory_event(conn, project_id=project_id, memory_id=memory_id, kind=kind, text=text, why=why,
                          source=source or {}, replaces=replaces, at=now)
        return self.memory(memory_id)

    def memory(self, memory_id: str) -> Memory:
        row = self._db.read_one("SELECT * FROM proj_brain_memory WHERE id = ?", (memory_id,))
        if row is None:
            raise LookupError(memory_id)
        return _memory(row)

    def memories(self, project_id: str, *, status: str | None = ACTIVE) -> list[Memory]:
        if status is None:
            rows = self._db.read("SELECT * FROM proj_brain_memory WHERE project_id = ? ORDER BY created_at",
                                 (project_id,))
        else:
            rows = self._db.read("SELECT * FROM proj_brain_memory WHERE project_id = ? AND status = ? "
                                 "ORDER BY pinned DESC, created_at", (project_id, status))
        return [_memory(r) for r in rows]

    def set_memory(self, memory_id: str, **fields) -> Memory:
        allowed = {"text", "why", "status", "pinned", "kind"}
        sets, values = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(key)
            sets.append(f"{key} = ?")
            values.append(int(value) if key == "pinned" else value)
        now = time.time()
        sets.append("updated_at = ?")
        values.append(now)
        with self._db.transaction() as conn:
            before = conn.execute("SELECT * FROM proj_brain_memory WHERE id = ?", (memory_id,)).fetchone()
            conn.execute(f"UPDATE proj_brain_memory SET {', '.join(sets)} WHERE id = ?", (*values, memory_id))
            if before is not None:
                _memory_change_events(conn, _memory(before), fields, at=now)
        return self.memory(memory_id)


_STATUS_EVENT = {DEMOTED: ("memory.set_aside", "set aside"), ACTIVE: ("memory.restored", "brought back"),
                 SUPERSEDED: ("memory.superseded", "no longer current")}


def _memory_event(conn, *, project_id: str, memory_id: str, kind: str, text: str, why: str, source: dict,
                  replaces: str, at: float) -> None:
    """History of one piece of project knowledge: added, or a new version that replaces an older one."""
    by = str(source.get("by") or "")
    label = kind.capitalize()
    if replaces and by == "chris":
        event, verb, weight = "memory.corrected", "corrected by Chris", history.HEADLINE
    elif replaces:
        event, verb, weight = "memory.replaced", "updated", history.HEADLINE
    else:
        event, verb = "memory.added", "recorded"
        weight = history.HEADLINE if kind in ("decision", "constraint", "convention") else history.ORDINARY
    history.append(conn, project_id=project_id, kind=event, ref_kind="memory", ref_id=memory_id, at=at, weight=weight,
                   actor="human:chris" if by == "chris" else "verdell", supersedes=replaces,
                   summary=f"{label} {verb}: {text}", search=f"{text} {why}",
                   refs={"memory_kind": kind, "session_id": source.get("session_id"), "turn_id": source.get("turn_id"),
                         "message_id": source.get("message_id"), "materials": source.get("materials"), "by": by})


def _memory_change_events(conn, before: "Memory", fields: dict, *, at: float) -> None:
    status = fields.get("status")
    if status and status != before.status and status in _STATUS_EVENT:
        event, verb = _STATUS_EVENT[status]
        history.append(conn, project_id=before.project_id, kind=event, ref_kind="memory", ref_id=before.id, at=at,
                       actor="human:chris" if status != SUPERSEDED else "verdell",
                       summary=f"{before.kind.capitalize()} {verb}: {before.text}", search=before.text,
                       refs={"memory_kind": before.kind, "from": before.status, "to": status})
    if "pinned" in fields and bool(fields["pinned"]) != before.pinned:
        history.append(conn, project_id=before.project_id, kind="memory.pinned" if fields["pinned"] else
                       "memory.unpinned", ref_kind="memory", ref_id=before.id, at=at, weight=history.DETAIL,
                       actor="human:chris", summary=f"{'Pinned' if fields['pinned'] else 'Unpinned'}: {before.text}",
                       search=before.text, refs={"memory_kind": before.kind})
    if ("text" in fields and fields["text"] != before.text) or ("kind" in fields and fields["kind"] != before.kind):
        history.append(conn, project_id=before.project_id, kind="memory.edited", ref_kind="memory", ref_id=before.id,
                       at=at, actor="human:chris",
                       summary=f"Edited: {fields.get('text') or before.text}", search=f"{before.text} {fields.get('text', '')}",
                       refs={"memory_kind": fields.get("kind") or before.kind, "from_kind": before.kind})


def _fts_terms(query: str) -> list[str]:
    stop = {"the", "and", "for", "that", "this", "with", "was", "are", "you", "have", "what", "how", "why", "when",
            "can", "not", "but", "did", "does", "from", "into", "about", "just", "our", "its", "should",
            "would", "could", "there", "they", "them", "then", "than", "been", "were", "will", "your", "all", "any"}
    words = [w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query or "")]
    seen: list[str] = []
    for word in words:
        if word not in stop and word not in seen:
            seen.append(word)
    return [f'"{w}"' for w in seen[:24]]


def _memory(row) -> Memory:
    return Memory(row["id"], row["project_id"], row["kind"], row["text"], row["why"], row["status"],
                  bool(row["pinned"]), json.loads(row["source_json"] or "{}"), row["replaces"], row["created_at"],
                  row["updated_at"])


def _session(row) -> Session:
    return Session(row["id"], row["project_id"], row["system"], row["conversation_id"], row["title"],
                   row["started_at"], row["ended_at"], row["summary"], json.loads(row["consolidation_json"] or "{}"))
