"""The artifact ledger: identity, status, lineage, and provenance of every artifact.

Status changes are append-logged. Only :mod:`verdell.review` moves an artifact out of
``proposed``; capture can only create proposed artifacts. A producer never accepts its own work.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict

from ..ids import new_id
from ..storage import Database
from .content_store import ContentStore
from .models import Artifact, ArtifactContract, ArtifactStatus, Provenance, RelationKind

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS art_artifacts (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL,
          media_type TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          size_bytes INTEGER NOT NULL,
          status TEXT NOT NULL,
          created_by_member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS art_artifacts_project_idx ON art_artifacts(project_id, created_at);
        CREATE TABLE IF NOT EXISTS art_provenance (
          artifact_id TEXT PRIMARY KEY REFERENCES art_artifacts(id),
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          hermes_session_id TEXT NOT NULL,
          segment_seq INTEGER NOT NULL,
          route_json TEXT NOT NULL,
          executed_tool TEXT NOT NULL,
          tool_call_id TEXT NOT NULL,
          source_tool TEXT NOT NULL,
          source_tool_call_id TEXT NOT NULL,
          source_path TEXT NOT NULL,
          input_artifact_ids_json TEXT NOT NULL,
          reference_artifact_ids_json TEXT NOT NULL,
          handoff_id TEXT NOT NULL,
          contract_json TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          recorded_at REAL NOT NULL,
          extra_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS art_relations (
          from_artifact_id TEXT NOT NULL REFERENCES art_artifacts(id),
          to_artifact_id TEXT NOT NULL REFERENCES art_artifacts(id),
          kind TEXT NOT NULL,
          created_at REAL NOT NULL,
          PRIMARY KEY (from_artifact_id, to_artifact_id, kind)
        );
        CREATE TABLE IF NOT EXISTS art_status_events (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          artifact_id TEXT NOT NULL REFERENCES art_artifacts(id),
          from_status TEXT NOT NULL,
          to_status TEXT NOT NULL,
          cause TEXT NOT NULL,
          at REAL NOT NULL
        )
    """),
    (2, """
        CREATE TABLE IF NOT EXISTS art_marks (
          artifact_id TEXT NOT NULL REFERENCES art_artifacts(id),
          mark TEXT NOT NULL,
          note TEXT NOT NULL,
          marked_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          PRIMARY KEY (artifact_id, mark)
        )
    """),
)

#: Verdell meanings an artifact can carry beyond its review status.
MARK_PRIME = "prime"          # an important creative anchor / source material
MARK_REFERENCE = "reference"  # research or reference material with provenance
MARK_DELIVERABLE = "deliverable"
MARK_EXPLORATORY = "exploratory"  # work in progress: an idea being tried, not a decision
MARKS = frozenset({MARK_PRIME, MARK_REFERENCE, MARK_DELIVERABLE, MARK_EXPLORATORY})


class ArtifactLedger:
    def __init__(self, db: Database, content: ContentStore) -> None:
        self._db = db
        self.content = content
        db.migrate("artifacts", _SCHEMA_VERSION, _MIGRATIONS)

    # ── creation (capture only) ──────────────────────────────────────────────
    def record(self, *, data: bytes | None = None, kind: str, title: str, media_type: str, provenance: dict,
               relations: list[tuple[RelationKind, str]] = (), stored: tuple[str, int] | None = None) -> Artifact:
        """``stored`` is (content hash, size) for bytes already streamed into the content store."""
        if stored is not None:
            content_hash, size = stored
        else:
            content_hash, size = self.content.put(data), len(data)
        artifact_id = new_id("artifact")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO art_artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (artifact_id, provenance["project_id"], kind, title, media_type, content_hash, size,
                          ArtifactStatus.PROPOSED.value, provenance["member_id"], provenance["execution_id"], now))
            conn.execute(
                "INSERT INTO art_provenance VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, provenance["project_id"], provenance["member_id"], provenance["execution_id"],
                 provenance["hermes_session_id"], provenance["segment_seq"], json.dumps(provenance["route"]),
                 provenance["executed_tool"], provenance.get("tool_call_id", ""), provenance.get("source_tool", ""),
                 provenance.get("source_tool_call_id", ""), provenance.get("source_path", ""),
                 json.dumps(list(provenance.get("input_artifact_ids", ()))),
                 json.dumps(list(provenance.get("reference_artifact_ids", ()))), provenance.get("handoff_id", ""),
                 json.dumps(provenance["contract"].as_dict()), content_hash, now,
                 json.dumps(provenance.get("extra", {}))))
            for relation, target in relations:
                conn.execute("INSERT INTO art_relations VALUES (?, ?, ?, ?)", (artifact_id, target, relation.value, now))
            conn.execute("INSERT INTO art_status_events(artifact_id, from_status, to_status, cause, at) VALUES (?, ?, ?, ?, ?)",
                         (artifact_id, "", ArtifactStatus.PROPOSED.value, f"capture:{provenance['execution_id']}", now))
        return self.get(artifact_id)

    # ── reads ────────────────────────────────────────────────────────────────
    def get(self, artifact_id: str) -> Artifact:
        row = self._db.read_one("SELECT * FROM art_artifacts WHERE id = ?", (artifact_id,))
        if row is None:
            raise LookupError(artifact_id)
        return Artifact(**{k: row[k] for k in row.keys() if k != "status"}, status=ArtifactStatus(row["status"]))

    def bytes_of(self, artifact_id: str) -> bytes:
        return self.content.get(self.get(artifact_id).content_hash)

    def provenance(self, artifact_id: str) -> Provenance:
        row = self._db.read_one("SELECT * FROM art_provenance WHERE artifact_id = ?", (artifact_id,))
        if row is None:
            raise LookupError(artifact_id)
        return Provenance(
            artifact_id=row["artifact_id"], project_id=row["project_id"], member_id=row["member_id"],
            execution_id=row["execution_id"], hermes_session_id=row["hermes_session_id"],
            segment_seq=row["segment_seq"], route=json.loads(row["route_json"]), executed_tool=row["executed_tool"],
            tool_call_id=row["tool_call_id"], source_tool=row["source_tool"],
            source_tool_call_id=row["source_tool_call_id"], source_path=row["source_path"],
            input_artifact_ids=tuple(json.loads(row["input_artifact_ids_json"])),
            reference_artifact_ids=tuple(json.loads(row["reference_artifact_ids_json"])),
            handoff_id=row["handoff_id"], contract=ArtifactContract.from_dict(json.loads(row["contract_json"])),
            content_hash=row["content_hash"], recorded_at=row["recorded_at"], extra=json.loads(row["extra_json"]))

    def relations(self, artifact_id: str) -> list[dict]:
        rows = self._db.read("SELECT * FROM art_relations WHERE from_artifact_id = ? OR to_artifact_id = ?"
                             " ORDER BY created_at", (artifact_id, artifact_id))
        return [dict(r) for r in rows]

    def list_project(self, project_id: str) -> list[Artifact]:
        return [self.get(r["id"]) for r in
                self._db.read("SELECT id FROM art_artifacts WHERE project_id = ? ORDER BY created_at", (project_id,))]

    def status_history(self, artifact_id: str) -> list[dict]:
        return [dict(r) for r in self._db.read("SELECT * FROM art_status_events WHERE artifact_id = ? ORDER BY seq",
                                               (artifact_id,))]

    def export(self, artifact_id: str) -> dict:
        """A self-contained, JSON-ready description of one artifact (used by the CLI and reports)."""
        prov = asdict(self.provenance(artifact_id))
        prov["contract"] = self.provenance(artifact_id).contract.as_dict()
        return {"artifact": {k: (v.value if hasattr(v, "value") else v) for k, v in asdict(self.get(artifact_id)).items()},
                "provenance": prov, "relations": self.relations(artifact_id),
                "status_history": self.status_history(artifact_id)}

    def list_all(self, limit: int = 200) -> list[Artifact]:
        return [self.get(r["id"]) for r in
                self._db.read("SELECT id FROM art_artifacts ORDER BY created_at DESC LIMIT ?", (limit,))]

    def list_execution(self, execution_id: str) -> list[Artifact]:
        return [self.get(r["id"]) for r in
                self._db.read("SELECT id FROM art_artifacts WHERE execution_id = ? ORDER BY created_at", (execution_id,))]

    # ── marks (Verdell meaning, not review status) ───────────────────────────
    def mark(self, artifact_id: str, mark: str, *, note: str = "", marked_by: str = "human:chris") -> None:
        if mark not in MARKS:
            raise ValueError(f"unknown artifact mark {mark!r}")
        self.get(artifact_id)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO art_marks VALUES (?, ?, ?, ?, ?) ON CONFLICT(artifact_id, mark) DO UPDATE SET"
                         " note = excluded.note", (artifact_id, mark, note[:2000], marked_by, time.time()))

    def unmark(self, artifact_id: str, mark: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM art_marks WHERE artifact_id = ? AND mark = ?", (artifact_id, mark))

    def marks(self, artifact_id: str) -> dict[str, str]:
        return {r["mark"]: r["note"] for r in
                self._db.read("SELECT mark, note FROM art_marks WHERE artifact_id = ?", (artifact_id,))}

    def marked(self, project_id: str, mark: str) -> list[Artifact]:
        return [self.get(r["artifact_id"]) for r in self._db.read(
            "SELECT m.artifact_id FROM art_marks m JOIN art_artifacts a ON a.id = m.artifact_id "
            "WHERE a.project_id = ? AND m.mark = ? ORDER BY m.created_at", (project_id, mark))]

    def rebind_project(self, from_project_id: str, to_project_id: str, *, exclude: frozenset[str] = frozenset()) -> int:
        """Move artifacts gathered before a project existed (an idea's references) into the project.

        ``exclude`` stays behind with the idea: research cut-outs an earlier version of the proposal found and the
        approved one does not use are not the project's material.
        """
        skip = sorted(exclude)
        marks = ",".join("?" for _ in skip)
        extra = f" AND id NOT IN ({marks})" if skip else ""
        extra_prov = f" AND artifact_id NOT IN ({marks})" if skip else ""
        with self._db.transaction() as conn:
            cur = conn.execute(f"UPDATE art_artifacts SET project_id = ? WHERE project_id = ?{extra}",
                               (to_project_id, from_project_id, *skip))
            conn.execute(f"UPDATE art_provenance SET project_id = ? WHERE project_id = ?{extra_prov}",
                         (to_project_id, from_project_id, *skip))
            return cur.rowcount

    # ── status (review only) ─────────────────────────────────────────────────
    def _transition(self, conn, artifact_id: str, to_status: ArtifactStatus, cause: str) -> None:
        row = conn.execute("SELECT status FROM art_artifacts WHERE id = ?", (artifact_id,)).fetchone()
        if row is None:
            raise LookupError(artifact_id)
        conn.execute("UPDATE art_artifacts SET status = ? WHERE id = ?", (to_status.value, artifact_id))
        conn.execute("INSERT INTO art_status_events(artifact_id, from_status, to_status, cause, at) VALUES (?, ?, ?, ?, ?)",
                     (artifact_id, row["status"], to_status.value, cause, time.time()))

    def _relate(self, conn, from_id: str, to_id: str, kind: RelationKind) -> None:
        conn.execute("INSERT OR IGNORE INTO art_relations VALUES (?, ?, ?, ?)", (from_id, to_id, kind.value, time.time()))

    def transaction(self):
        return self._db.transaction()
