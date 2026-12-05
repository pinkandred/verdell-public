"""Review authority.

Acceptance belongs to Verdell review policy and the human, never to a producer. Members may leave
*notes* (critique, evidence) on any artifact, but a note moves no status. Only a
:class:`ReviewDecision` by a human or a Verdell policy does.

Vocabulary from the frozen Verdell: approve / revise / uncertain, plus reject. ``uncertain`` is
recorded and changes nothing, so an unjudged artifact never presents as either done or wrong.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from enum import StrEnum

from .artifacts.ledger import ArtifactLedger
from .artifacts.models import ArtifactStatus, RelationKind
from .executions import Author
from .ids import new_id
from .storage import Database


class Decision(StrEnum):
    APPROVE = "approve"
    REVISE = "revise"
    REJECT = "reject"
    UNCERTAIN = "uncertain"


class NotAuthorized(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class ReviewDecision:
    id: str
    artifact_id: str
    decision: Decision
    reviewer: Author
    rationale: str
    evidence: dict
    created_at: float


@dataclass(frozen=True, slots=True)
class ReviewNote:
    id: str
    artifact_id: str
    author_member_id: str
    execution_id: str
    text: str
    created_at: float


_TRANSITION = {
    Decision.APPROVE: ArtifactStatus.ACCEPTED,
    Decision.REVISE: ArtifactStatus.REVISION_REQUESTED,
    Decision.REJECT: ArtifactStatus.REJECTED,
}

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS rev_decisions (
          id TEXT PRIMARY KEY,
          artifact_id TEXT NOT NULL,
          decision TEXT NOT NULL,
          reviewer TEXT NOT NULL,
          rationale TEXT NOT NULL,
          evidence_json TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rev_notes (
          id TEXT PRIMARY KEY,
          artifact_id TEXT NOT NULL,
          author_member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          text TEXT NOT NULL,
          created_at REAL NOT NULL
        )
    """),
)


class ReviewService:
    def __init__(self, db: Database, ledger: ArtifactLedger) -> None:
        self._db, self._ledger = db, ledger
        db.migrate("review", _SCHEMA_VERSION, _MIGRATIONS)

    def add_note(self, *, artifact_id: str, author_member_id: str, execution_id: str, text: str) -> ReviewNote:
        self._ledger.get(artifact_id)
        note = ReviewNote(new_id("note"), artifact_id, author_member_id, execution_id, text, time.time())
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO rev_notes VALUES (?, ?, ?, ?, ?, ?)",
                         (note.id, artifact_id, author_member_id, execution_id, text, note.created_at))
        return note

    def notes(self, artifact_id: str) -> list[ReviewNote]:
        return [ReviewNote(r["id"], r["artifact_id"], r["author_member_id"], r["execution_id"], r["text"], r["created_at"])
                for r in self._db.read("SELECT * FROM rev_notes WHERE artifact_id = ? ORDER BY created_at", (artifact_id,))]

    def decide(self, *, artifact_id: str, decision: Decision, reviewer: Author, rationale: str,
               evidence: dict | None = None) -> ReviewDecision:
        if reviewer.kind not in ("human", "system"):
            raise NotAuthorized("review decisions are made by a human or Verdell policy, never by a Collective member")
        artifact = self._ledger.get(artifact_id)
        if artifact.status in (ArtifactStatus.SUPERSEDED, ArtifactStatus.REJECTED) and decision is Decision.APPROVE:
            raise ValueError(f"{artifact_id} is {artifact.status.value}; it cannot be approved")
        record = ReviewDecision(new_id("review"), artifact_id, decision, reviewer, rationale, dict(evidence or {}),
                                time.time())
        cause = f"review:{record.id}"
        with self._ledger.transaction() as conn:
            conn.execute("INSERT INTO rev_decisions VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (record.id, artifact_id, decision.value, str(reviewer), rationale,
                          json.dumps(record.evidence), record.created_at))
            if decision in _TRANSITION:
                self._ledger._transition(conn, artifact_id, _TRANSITION[decision], cause)
            if decision is Decision.APPROVE:
                # An accepted derivative takes its parent's place: record supersession explicitly.
                for rel in self._ledger.relations(artifact_id):
                    if rel["from_artifact_id"] == artifact_id and rel["kind"] == RelationKind.DERIVED_FROM.value:
                        parent = self._ledger.get(rel["to_artifact_id"])
                        if parent.status is not ArtifactStatus.REJECTED:
                            self._ledger._relate(conn, artifact_id, parent.id, RelationKind.SUPERSEDES)
                            self._ledger._transition(conn, parent.id, ArtifactStatus.SUPERSEDED, cause)
        return record

    def decisions(self, artifact_id: str) -> list[ReviewDecision]:
        return [ReviewDecision(r["id"], r["artifact_id"], Decision(r["decision"]), Author.parse(r["reviewer"]),
                               r["rationale"], json.loads(r["evidence_json"]), r["created_at"])
                for r in self._db.read("SELECT * FROM rev_decisions WHERE artifact_id = ? ORDER BY created_at",
                                       (artifact_id,))]
