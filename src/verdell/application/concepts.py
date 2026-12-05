"""Concept Phase: durable state between an approved proposal and production.

A Concept Artifact is a medium-neutral exploratory piece — a character study, a story
outline, a motif, a mockup — made so Chris can experience the direction before Verdell
commits to production. Meaning lives here, not in chat text.

Existing projects with no Concept Phase row are treated as already past this gate
(grandfathered). New proposal approvals always create a row.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from ..ids import new_id
from ..storage import Database

EXPLORING = "exploring"
PRESENTING = "presenting"
ITERATING = "iterating"
ESTABLISHED = "established"
FAILED = "failed"
INTERRUPTED = "interrupted"

CANDIDATE = "candidate"
ACCEPTED = "accepted"
REJECTED = "rejected"
SUPERSEDED = "superseded"

OPEN = frozenset({EXPLORING, PRESENTING, ITERATING, FAILED, INTERRUPTED})
WORKING = frozenset({EXPLORING, ITERATING})
REACTION = frozenset({PRESENTING})

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_concept_phases (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL UNIQUE,
          proposal_id TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL,
          exploring TEXT NOT NULL DEFAULT '',
          rationale TEXT NOT NULL DEFAULT '',
          iteration INTEGER NOT NULL DEFAULT 0,
          attempts INTEGER NOT NULL DEFAULT 0,
          error TEXT NOT NULL DEFAULT '',
          direction_json TEXT NOT NULL DEFAULT '[]',
          established_at REAL NOT NULL DEFAULT 0,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_concept_phases_status_idx
          ON proj_concept_phases(status, updated_at);
        CREATE TABLE IF NOT EXISTS proj_concept_candidates (
          id TEXT PRIMARY KEY,
          phase_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          artifact_id TEXT NOT NULL DEFAULT '',
          label TEXT NOT NULL DEFAULT '',
          title TEXT NOT NULL,
          purpose TEXT NOT NULL DEFAULT '',
          kind TEXT NOT NULL DEFAULT '',
          medium TEXT NOT NULL DEFAULT '',
          form TEXT NOT NULL DEFAULT '',
          owner TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL,
          iteration INTEGER NOT NULL DEFAULT 0,
          retain TEXT NOT NULL DEFAULT '',
          direction TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_concept_candidates_phase_idx
          ON proj_concept_candidates(phase_id, iteration, created_at)
    """),
)


@dataclass(frozen=True, slots=True)
class ConceptCandidate:
    id: str
    phase_id: str
    project_id: str
    artifact_id: str
    label: str
    title: str
    purpose: str
    kind: str
    medium: str
    form: str
    owner: str
    status: str
    iteration: int = 0
    retain: str = ""
    direction: str = ""
    created_at: float = 0.0

    def as_product(self) -> dict:
        return {
            "id": self.id, "artifact_id": self.artifact_id, "label": self.label,
            "title": self.title, "purpose": self.purpose, "kind": self.kind,
            "medium": self.medium, "form": self.form, "owner": self.owner,
            "status": self.status, "iteration": self.iteration,
            "retain": self.retain, "direction": self.direction,
        }


@dataclass(frozen=True, slots=True)
class ConceptPhase:
    id: str
    project_id: str
    proposal_id: str
    status: str
    exploring: str = ""
    rationale: str = ""
    iteration: int = 0
    attempts: int = 0
    error: str = ""
    direction: tuple[dict, ...] = field(default_factory=tuple)
    established_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0

    def as_product(self, candidates: list[ConceptCandidate] | None = None) -> dict:
        shown = candidates if candidates is not None else []
        current = [c for c in shown if c.status == CANDIDATE]
        accepted = [c for c in shown if c.status == ACCEPTED]
        return {
            "id": self.id,
            "status": self.status,
            "exploring": self.exploring,
            "rationale": self.rationale,
            "iteration": self.iteration,
            "attempts": self.attempts,
            "error": self.error,
            "direction": list(self.direction),
            "established": self.status == ESTABLISHED,
            "established_at": self.established_at,
            "candidates": [c.as_product() for c in current],
            "accepted": [c.as_product() for c in accepted],
            "history": [c.as_product() for c in shown if c.status in {REJECTED, SUPERSEDED}],
        }

    def attention(self) -> dict:
        return {
            "id": self.id,
            "kind": "concept",
            "title": "Here are the concepts. What do you think?",
            "detail": self.exploring or self.rationale or "React to the Concept Artifacts before production begins.",
            "needs_user": True,
            "category": "decision_required",
            "options": ["approve", "reroll", "vary", "combine", "redirect"],
        }


class ConceptStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("concepts", _SCHEMA_VERSION, _MIGRATIONS)

    def get(self, phase_id: str) -> ConceptPhase:
        row = self._db.read_one("SELECT * FROM proj_concept_phases WHERE id = ?", (phase_id,))
        if row is None:
            raise LookupError(phase_id)
        return _phase(row)

    def for_project(self, project_id: str) -> ConceptPhase | None:
        if not project_id:
            return None
        row = self._db.read_one("SELECT * FROM proj_concept_phases WHERE project_id = ?", (project_id,))
        return _phase(row) if row else None

    def production_eligible(self, project_id: str) -> bool:
        """Whether substantive production (first-objective planning, workbench pieces) may begin.

        No Concept Phase row means the project predates this gate, or was never a newly
        approved proposal — leave it where it is.
        """
        phase = self.for_project(project_id)
        return phase is None or phase.status == ESTABLISHED

    def awaiting_reaction(self, project_id: str) -> ConceptPhase | None:
        phase = self.for_project(project_id)
        return phase if phase is not None and phase.status in REACTION else None

    def start(self, *, project_id: str, proposal_id: str = "") -> ConceptPhase:
        existing = self.for_project(project_id)
        if existing is not None:
            return existing
        now = time.time()
        record = ConceptPhase(
            id=new_id("concept"), project_id=project_id, proposal_id=proposal_id,
            status=EXPLORING, created_at=now, updated_at=now,
        )
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proj_concept_phases (id, project_id, proposal_id, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (record.id, project_id, proposal_id, EXPLORING, now, now),
            )
        return record

    def update(self, phase_id: str, **fields) -> ConceptPhase:
        allowed = {"status", "exploring", "rationale", "iteration", "attempts", "error", "established_at"}
        sets, values = [], []
        for key, value in fields.items():
            if key == "direction":
                sets.append("direction_json = ?")
                values.append(json.dumps(list(value)))
            elif key in allowed:
                sets.append(f"{key} = ?")
                values.append(value)
        if not sets:
            return self.get(phase_id)
        sets.append("updated_at = ?")
        values.append(time.time())
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE proj_concept_phases SET {', '.join(sets)} WHERE id = ?", (*values, phase_id))
        return self.get(phase_id)

    def append_direction(self, phase_id: str, entry: dict) -> ConceptPhase:
        phase = self.get(phase_id)
        history = list(phase.direction) + [entry]
        return self.update(phase_id, direction=history)

    def add_candidate(self, *, phase_id: str, project_id: str, artifact_id: str, label: str,
                      title: str, purpose: str, kind: str, medium: str, form: str, owner: str,
                      iteration: int, retain: str = "", direction: str = "",
                      status: str = CANDIDATE) -> ConceptCandidate:
        now = time.time()
        record = ConceptCandidate(
            id=new_id("candidate"), phase_id=phase_id, project_id=project_id,
            artifact_id=artifact_id, label=label, title=title, purpose=purpose, kind=kind,
            medium=medium, form=form, owner=owner, status=status, iteration=iteration,
            retain=retain, direction=direction, created_at=now,
        )
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proj_concept_candidates (id, phase_id, project_id, artifact_id, label, title, "
                "purpose, kind, medium, form, owner, status, iteration, retain, direction, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record.id, phase_id, project_id, artifact_id, label, title, purpose, kind, medium, form,
                 owner, status, iteration, retain, direction, now),
            )
        return record

    def candidates(self, phase_id: str) -> list[ConceptCandidate]:
        return [_candidate(row) for row in self._db.read(
            "SELECT * FROM proj_concept_candidates WHERE phase_id = ? ORDER BY iteration, created_at",
            (phase_id,))]

    def current_candidates(self, phase_id: str) -> list[ConceptCandidate]:
        return [c for c in self.candidates(phase_id) if c.status == CANDIDATE]

    def accepted(self, phase_id: str) -> list[ConceptCandidate]:
        return [c for c in self.candidates(phase_id) if c.status == ACCEPTED]

    def get_candidate(self, candidate_id: str) -> ConceptCandidate:
        row = self._db.read_one("SELECT * FROM proj_concept_candidates WHERE id = ?", (candidate_id,))
        if row is None:
            raise LookupError(candidate_id)
        return _candidate(row)

    def set_candidate_status(self, candidate_id: str, status: str) -> ConceptCandidate:
        with self._db.transaction() as conn:
            conn.execute("UPDATE proj_concept_candidates SET status = ? WHERE id = ?", (status, candidate_id))
        return self.get_candidate(candidate_id)

    def set_round_status(self, phase_id: str, *, from_status: str, to_status: str) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE proj_concept_candidates SET status = ? WHERE phase_id = ? AND status = ?",
                (to_status, phase_id, from_status),
            )

    def interrupted(self) -> list[ConceptPhase]:
        return [_phase(row) for row in self._db.read(
            "SELECT * FROM proj_concept_phases WHERE status IN (?, ?)", (EXPLORING, ITERATING))]


def _phase(row) -> ConceptPhase:
    return ConceptPhase(
        id=row["id"], project_id=row["project_id"], proposal_id=row["proposal_id"],
        status=row["status"], exploring=row["exploring"], rationale=row["rationale"],
        iteration=int(row["iteration"] or 0), attempts=int(row["attempts"] or 0),
        error=row["error"] or "",
        direction=tuple(json.loads(row["direction_json"] or "[]")),
        established_at=float(row["established_at"] or 0),
        created_at=row["created_at"], updated_at=row["updated_at"],
    )


def _candidate(row) -> ConceptCandidate:
    return ConceptCandidate(
        id=row["id"], phase_id=row["phase_id"], project_id=row["project_id"],
        artifact_id=row["artifact_id"], label=row["label"], title=row["title"],
        purpose=row["purpose"], kind=row["kind"], medium=row["medium"], form=row["form"],
        owner=row["owner"], status=row["status"], iteration=int(row["iteration"] or 0),
        retain=row["retain"] or "", direction=row["direction"] or "",
        created_at=row["created_at"],
    )
