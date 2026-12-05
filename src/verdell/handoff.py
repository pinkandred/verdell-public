"""Handoff between Collective members.

Compact by construction. The recipient gets the result, not the reasoning that produced it:
artifact references, established facts, constraints, and the contract. Never the producer's
transcript.

Facts are derived by Verdell from the ledger and deterministic validation, not copied from what
the producing member said about its own work. A producer's claims are not evidence (frozen I11).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .artifacts.ledger import ArtifactLedger
from .artifacts.models import ArtifactContract, RelationKind
from .artifacts.validation import validate
from .executions import Author, ExecutionStore
from .ids import new_id
from .projects import ProjectStore
from .storage import Database


@dataclass(frozen=True, slots=True)
class Handoff:
    id: str
    project_id: str
    from_execution_id: str
    from_member_id: str
    to_member_id: str
    objective_id: str
    artifact_ids: tuple[str, ...]
    facts: tuple[str, ...]
    constraints: tuple[str, ...]
    contract: ArtifactContract
    created_by: Author
    created_at: float

    def render(self) -> str:
        lines = ["Handoff (from Verdell; facts are verified by Verdell, not claimed by the producer):"]
        for label, items in (("Artifacts", self.artifact_ids), ("Established facts", self.facts),
                             ("Constraints you must respect", self.constraints)):
            if items:
                lines.append(f"{label}:")
                lines.extend(f"- {item}" for item in items)
        lines.append("Contract for what you deliver:")
        lines.append(f"- purpose: {self.contract.purpose}")
        lines.extend(f"- requirement: {r}" for r in self.contract.requirements)
        return "\n".join(lines)


_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS hand_handoffs (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          from_execution_id TEXT NOT NULL,
          from_member_id TEXT NOT NULL,
          to_member_id TEXT NOT NULL,
          objective_id TEXT NOT NULL,
          artifact_ids_json TEXT NOT NULL,
          facts_json TEXT NOT NULL,
          constraints_json TEXT NOT NULL,
          contract_json TEXT NOT NULL,
          created_by TEXT NOT NULL,
          created_at REAL NOT NULL
        )
    """),
)


class HandoffService:
    def __init__(self, db: Database, *, ledger: ArtifactLedger, executions: ExecutionStore, projects: ProjectStore) -> None:
        self._db, self._ledger, self._executions, self._projects = db, ledger, executions, projects
        db.migrate("handoffs", _SCHEMA_VERSION, _MIGRATIONS)

    def create(self, *, from_execution_id: str, to_member_id: str, objective_id: str, artifact_ids: tuple[str, ...],
               constraints: tuple[str, ...] = (), created_by: Author) -> Handoff:
        source = self._executions.get(from_execution_id)
        objective = self._projects.get_objective(objective_id)
        project = self._projects.get(source.project_id)
        if objective.project_id != source.project_id:
            raise ValueError("handoff objective belongs to a different project")
        if to_member_id == source.member_id:
            raise ValueError("a handoff goes to a different member")
        facts: list[str] = []
        for artifact_id in artifact_ids:
            artifact = self._ledger.get(artifact_id)
            if artifact.project_id != source.project_id:
                raise ValueError(f"{artifact_id} belongs to a different project")
            prov = self._ledger.provenance(artifact_id)
            facts.append(f"{artifact.id} is a {artifact.kind} ({artifact.media_type}, {artifact.size_bytes} bytes, "
                         f"{artifact.content_hash[:19]}…) titled {artifact.title!r}, status {artifact.status.value}, "
                         f"produced by execution {prov.execution_id}")
            if prov.contract.checks:
                report = validate(self._ledger.bytes_of(artifact_id), prov.contract.checks,
                                  palette=project.direction.palette)
                facts.append(f"{artifact.id} deterministic checks: {report.summary()}")
            for rel in self._ledger.relations(artifact_id):
                if rel["kind"] == "companion_of" and rel["to_artifact_id"] == artifact_id:
                    companion = self._ledger.get(rel["from_artifact_id"])
                    facts.append(f"{companion.id} is a {companion.kind} describing {artifact.id}")
        all_constraints = tuple(f"avoid: {a}" for a in project.direction.avoid) + tuple(constraints)
        handoff = Handoff(id=new_id("handoff"), project_id=source.project_id, from_execution_id=source.id,
                          from_member_id=source.member_id, to_member_id=to_member_id, objective_id=objective_id,
                          artifact_ids=tuple(artifact_ids), facts=tuple(facts), constraints=all_constraints,
                          contract=objective.contract, created_by=created_by, created_at=time.time())
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO hand_handoffs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (handoff.id, handoff.project_id, handoff.from_execution_id, handoff.from_member_id,
                          handoff.to_member_id, handoff.objective_id, json.dumps(list(handoff.artifact_ids)),
                          json.dumps(list(handoff.facts)), json.dumps(list(handoff.constraints)),
                          json.dumps(handoff.contract.as_dict()), str(created_by), handoff.created_at))
        return handoff

    def receiver_visible_ids(self, handoff: Handoff) -> tuple[str, ...]:
        """Explicit handoff artifacts plus companions of those artifacts (``companion_of`` only)."""
        return self.expand_visible(handoff.artifact_ids)

    def expand_visible(self, artifact_ids: tuple[str, ...]) -> tuple[str, ...]:
        visible: list[str] = []
        seen: set[str] = set()
        for artifact_id in artifact_ids:
            if artifact_id not in seen:
                seen.add(artifact_id)
                visible.append(artifact_id)
            for rel in self._ledger.relations(artifact_id):
                if rel["kind"] != RelationKind.COMPANION_OF.value or rel["to_artifact_id"] != artifact_id:
                    continue
                companion_id = rel["from_artifact_id"]
                if companion_id not in seen:
                    seen.add(companion_id)
                    visible.append(companion_id)
        return tuple(visible)

    def get(self, handoff_id: str) -> Handoff:
        row = self._db.read_one("SELECT * FROM hand_handoffs WHERE id = ?", (handoff_id,))
        if row is None:
            raise LookupError(handoff_id)
        return Handoff(id=row["id"], project_id=row["project_id"], from_execution_id=row["from_execution_id"],
                       from_member_id=row["from_member_id"], to_member_id=row["to_member_id"],
                       objective_id=row["objective_id"], artifact_ids=tuple(json.loads(row["artifact_ids_json"])),
                       facts=tuple(json.loads(row["facts_json"])), constraints=tuple(json.loads(row["constraints_json"])),
                       contract=ArtifactContract.from_dict(json.loads(row["contract_json"])),
                       created_by=Author.parse(row["created_by"]), created_at=row["created_at"])
