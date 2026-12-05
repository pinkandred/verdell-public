"""Evidence: what a project has shown to be true, from any working system.

A proof run in LAB, something Show Me brought back, Chris accepting or sending back a piece of work in the Collective:
each is a record the project keeps, so whichever system works on the project next knows what has been demonstrated
and what has not. Evidence is never inferred from what a model said; each kind is written by the code that observed it.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .history import events as history
from .ids import new_id
from .storage import Database

PROOF, SHOWN, REVIEW = "proof", "shown", "review"

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_evidence (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          system TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL,
          verdict TEXT NOT NULL,
          passed INTEGER,
          artifact_ids_json TEXT NOT NULL,
          source TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_evidence_project_idx ON proj_evidence(project_id, created_at)
    """),
)


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    project_id: str
    system: str
    kind: str
    title: str
    verdict: str
    passed: bool | None
    artifact_ids: tuple[str, ...]
    source: str
    created_at: float

    def as_product(self) -> dict:
        return {"id": self.id, "system": self.system, "kind": self.kind, "title": self.title, "verdict": self.verdict,
                "passed": self.passed, "artifact_ids": list(self.artifact_ids), "source": self.source,
                "created_at": self.created_at}

    def line(self) -> str:
        mark = {True: "passed", False: "did not pass", None: "recorded"}[self.passed]
        where = "LAB" if self.system == "lab" else "Collective"
        return f"- {self.title} — {self.verdict or mark} ({where}, {self.kind})"


class EvidenceStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("evidence", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    def record(self, *, project_id: str, system: str, kind: str, title: str, verdict: str = "",
               passed: bool | None = None, artifact_ids=(), source: str = "") -> Evidence:
        evidence_id = new_id("evidence")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (evidence_id, project_id, system, kind, title[:200], verdict[:500],
                          None if passed is None else int(passed), json.dumps(list(artifact_ids)), source,
                          now))
            _evidence_event(conn, evidence_id, project_id, system, kind, title, verdict, passed, list(artifact_ids),
                            source, now)
        return self.get(evidence_id)

    def get(self, evidence_id: str) -> Evidence:
        row = self._db.read_one("SELECT * FROM proj_evidence WHERE id = ?", (evidence_id,))
        if row is None:
            raise LookupError(evidence_id)
        return _evidence(row)

    def for_project(self, project_id: str, *, limit: int = 30, since: float = 0.0) -> list[Evidence]:
        rows = self._db.read("SELECT * FROM proj_evidence WHERE project_id = ? AND created_at >= ? "
                             "ORDER BY created_at DESC LIMIT ?", (project_id, since, limit))
        return [_evidence(r) for r in rows]


def _evidence_event(conn, evidence_id, project_id, system, kind, title, verdict, passed, artifact_ids, source,
                    at) -> None:
    outcome = {True: "passed", False: "failed", None: "recorded"}[passed]
    if kind == PROOF:
        event, summary = f"proof.{outcome}", f"Proof {outcome}: {title}"
    elif kind == SHOWN:
        event = {True: "evidence.shown", False: "evidence.not_shown", None: "evidence.captured"}[passed]
        summary = f"{'Shown' if passed else 'Not shown' if passed is False else 'Captured'}: {title}"
    else:
        event = {True: "review.accepted", False: "review.rejected", None: "review.noted"}[passed]
        summary = f"{verdict or 'Reviewed'}: {title}"
    # A LAB turn's own proof also shows as the turn's result, so its evidence entry is detail; a person's judgement is
    # a headline.
    weight = history.HEADLINE if kind == REVIEW and passed is not None else \
        history.DETAIL if source.startswith(("ltn_", "pev_")) else history.ORDINARY
    refs = {"materials": artifact_ids[:12], "verdict": verdict[:200], "passed": passed}
    refs["turn_id" if source.startswith("ltn_") else "restore_event" if source.startswith("pev_") else "source"] = source
    history.append(conn, project_id=project_id, kind=event, ref_kind="evidence", ref_id=evidence_id, at=at,
                   weight=weight, actor="human:chris" if kind == REVIEW else "verdell", system=system,
                   summary=summary, search=f"{title} {verdict}", refs=refs)


def _evidence(row) -> Evidence:
    passed = row["passed"]
    return Evidence(row["id"], row["project_id"], row["system"], row["kind"], row["title"], row["verdict"],
                    None if passed is None else bool(passed), tuple(json.loads(row["artifact_ids_json"] or "[]")),
                    row["source"], row["created_at"])
