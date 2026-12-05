"""Project materials: the project's meaning for each artifact, and who has had it.

The bytes and their provenance stay where every artifact's already live (the ledger and the content store). A
material row adds what the project needs to exchange it: a safe name, what it is for, where it stands, who may have
it, what was detected about it, and where it came from in the project's own terms (the turn, the message). Links
record every hand-over — attached to a message, given to an execution, produced by a turn, reviewed, placed in a
workspace — so "who has seen this" and "what was this for" are answered from records, never from a transcript.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from ..history import events as history
from ..storage import Database

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS art_materials (
          artifact_id TEXT PRIMARY KEY REFERENCES art_artifacts(id),
          project_id TEXT NOT NULL,
          name TEXT NOT NULL,
          original_name TEXT NOT NULL,
          role TEXT NOT NULL,
          state TEXT NOT NULL,
          origin TEXT NOT NULL,
          system TEXT NOT NULL,
          note TEXT NOT NULL,
          access_json TEXT NOT NULL,
          detected_json TEXT NOT NULL,
          source_json TEXT NOT NULL,
          replaces TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS art_materials_project_idx ON art_materials(project_id, created_at);
        CREATE TABLE IF NOT EXISTS art_material_links (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          artifact_id TEXT NOT NULL REFERENCES art_artifacts(id),
          project_id TEXT NOT NULL,
          subject_kind TEXT NOT NULL,
          subject_id TEXT NOT NULL,
          relation TEXT NOT NULL,
          actor TEXT NOT NULL,
          note TEXT NOT NULL,
          pending INTEGER NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS art_material_links_subject_idx ON art_material_links(subject_kind, subject_id);
        CREATE INDEX IF NOT EXISTS art_material_links_artifact_idx ON art_material_links(artifact_id)
    """),
)

#: What a link says happened.
ATTACHED = "attached"      # Chris (or a client) attached it to a message or a turn
GIVEN = "given"            # Verdell handed it to an execution (an agent, a member, a room participant)
PRODUCED = "produced"      # a turn or an execution made it
REVIEWED = "reviewed"      # someone looked at it and judged it
PLACED = "placed"          # its bytes were put into a workspace, at a path
REMEMBERED = "remembered"  # a memory in the Brain is about it
REFUSED = "refused"        # someone asked for it and was not allowed


@dataclass(frozen=True, slots=True)
class MaterialRow:
    artifact_id: str
    project_id: str
    name: str
    original_name: str
    role: str
    state: str
    origin: str
    system: str
    note: str
    access: dict
    detected: dict
    source: dict
    replaces: str
    created_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class Link:
    seq: int
    artifact_id: str
    project_id: str
    subject_kind: str
    subject_id: str
    relation: str
    actor: str
    note: str
    pending: bool
    created_at: float
    extra: dict = field(default_factory=dict)

    def as_product(self) -> dict:
        return {"artifact_id": self.artifact_id, "subject_kind": self.subject_kind, "subject_id": self.subject_id,
                "relation": self.relation, "actor": self.actor, "note": self.note, "at": self.created_at}


class MaterialStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("materials", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    def add(self, *, artifact_id: str, project_id: str, name: str, original_name: str, role: str, state: str,
            origin: str, system: str, note: str = "", access: dict | None = None, detected: dict | None = None,
            source: dict | None = None, replaces: str = "") -> MaterialRow:
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO art_materials VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (artifact_id, project_id, name, original_name, role, state, origin, system, note[:2000],
                          json.dumps(access or {"scope": "project"}), json.dumps(detected or {}),
                          json.dumps(source or {}), replaces, now, now))
            _material_added(conn, artifact_id, project_id, name, role, system, source or {}, replaces)
        return self.get(artifact_id)

    def get(self, artifact_id: str) -> MaterialRow | None:
        row = self._db.read_one("SELECT * FROM art_materials WHERE artifact_id = ?", (artifact_id,))
        return _row(row) if row is not None else None

    def update(self, artifact_id: str, **fields) -> MaterialRow:
        allowed = {"name", "role", "state", "note", "access", "source", "system", "replaces"}
        sets, values = [], []
        for key, value in fields.items():
            if key not in allowed or value is None:
                continue
            column = f"{key}_json" if key in ("access", "source") else key
            sets.append(f"{column} = ?")
            values.append(json.dumps(value) if key in ("access", "source") else value)
        if sets:
            with self._db.transaction() as conn:
                now = time.time()
                before = conn.execute("SELECT * FROM art_materials WHERE artifact_id = ?", (artifact_id,)).fetchone()
                conn.execute(f"UPDATE art_materials SET {', '.join(sets)}, updated_at = ? WHERE artifact_id = ?",
                             (*values, now, artifact_id))
                if before is not None:
                    _material_changed(conn, _row(before), fields, now)
        return self.get(artifact_id)

    def for_project(self, project_id: str) -> list[MaterialRow]:
        return [_row(r) for r in self._db.read("SELECT * FROM art_materials WHERE project_id = ? ORDER BY created_at",
                                               (project_id,))]

    def rebind_project(self, from_project_id: str, to_project_id: str, *, exclude=frozenset()) -> None:
        skip = sorted(exclude)
        marks = ",".join("?" for _ in skip)
        extra = f" AND artifact_id NOT IN ({marks})" if skip else ""
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE art_materials SET project_id = ? WHERE project_id = ?{extra}",
                         (to_project_id, from_project_id, *skip))
            conn.execute(f"UPDATE art_material_links SET project_id = ? WHERE project_id = ?{extra}",
                         (to_project_id, from_project_id, *skip))

    # ── links ────────────────────────────────────────────────────────────────
    def link(self, *, artifact_id: str, project_id: str, subject_kind: str, subject_id: str, relation: str,
             actor: str = "", note: str = "", pending: bool = False) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO art_material_links(artifact_id, project_id, subject_kind, subject_id, relation,"
                         " actor, note, pending, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (artifact_id, project_id, subject_kind, subject_id, relation, actor, note[:500], int(pending),
                          time.time()))

    def links_of(self, artifact_id: str) -> list[Link]:
        return [_link(r) for r in self._db.read("SELECT * FROM art_material_links WHERE artifact_id = ? ORDER BY seq",
                                                (artifact_id,))]

    def links_for(self, subject_kind: str, subject_id: str, relation: str | None = None) -> list[Link]:
        sql = "SELECT * FROM art_material_links WHERE subject_kind = ? AND subject_id = ?"
        args: tuple = (subject_kind, subject_id)
        if relation:
            sql += " AND relation = ?"
            args += (relation,)
        return [_link(r) for r in self._db.read(sql + " ORDER BY seq", args)]

    def links_since(self, project_id: str, since: float) -> list[Link]:
        return [_link(r) for r in self._db.read(
            "SELECT * FROM art_material_links WHERE project_id = ? AND created_at >= ? ORDER BY seq", (project_id, since))]

    def take_pending(self, subject_kind: str, subject_id: str) -> list[Link]:
        """Links waiting for the next execution in a conversation; taking them clears them."""
        with self._db.transaction() as conn:
            rows = conn.execute("SELECT * FROM art_material_links WHERE subject_kind = ? AND subject_id = ? AND pending = 1"
                                " ORDER BY seq", (subject_kind, subject_id)).fetchall()
            conn.execute("UPDATE art_material_links SET pending = 0 WHERE subject_kind = ? AND subject_id = ?"
                         " AND pending = 1", (subject_kind, subject_id))
        return [_link(r) for r in rows]


def _material_added(conn, artifact_id, project_id, name, role, system, source, replaces) -> None:
    """A material enters the project's history when the artifact behind it was made (an immutable ledger time),
    even when its material row is created later."""
    made = conn.execute("SELECT created_at, execution_id, created_by_member_id FROM art_artifacts WHERE id = ?",
                        (artifact_id,)).fetchone()
    at = made["created_at"] if made is not None else None
    evidence = role == "evidence"
    history.append(conn, project_id=project_id, kind="material.versioned" if replaces else
                   "evidence.filed" if evidence else "material.added", ref_kind="material", ref_id=artifact_id, at=at,
                   weight=history.ORDINARY, actor=(made["created_by_member_id"] if made is not None else "") or
                   str(source.get("by") or ""), system=system, supersedes=replaces,
                   summary=f"{'New version of' if replaces else 'Evidence filed:' if evidence else 'Material added:'} "
                           f"{name}", search=f"{name} {role}",
                   refs={"execution_id": made["execution_id"] if made is not None else "",
                         "turn_id": source.get("turn_id"), "message_id": source.get("message_id"), "role": role},
                   once=not replaces)


def _material_changed(conn, before: "MaterialRow", fields: dict, at: float) -> None:
    if fields.get("state") and fields["state"] != before.state:
        history.append(conn, project_id=before.project_id, kind=f"material.{fields['state']}", ref_kind="material",
                       ref_id=before.artifact_id, at=at,
                       weight=history.DETAIL if fields["state"] == "superseded" else history.ORDINARY,
                       summary=f"{before.name}: {fields['state']}", search=before.name,
                       refs={"from": before.state, "to": fields["state"]})
    if fields.get("role") == "evidence" and before.role != "evidence":
        history.append(conn, project_id=before.project_id, kind="evidence.filed", ref_kind="material",
                       ref_id=before.artifact_id, at=conn.execute(
                           "SELECT created_at FROM art_artifacts WHERE id = ?", (before.artifact_id,)).fetchone()[0],
                       summary=f"Evidence filed: {before.name}", search=before.name,
                       refs={"turn_id": (fields.get("source") or before.source).get("turn_id")}, once=True)
    if fields.get("access") is not None and fields["access"] != before.access:
        history.append(conn, project_id=before.project_id, kind="material.access", ref_kind="material",
                       ref_id=before.artifact_id, at=at, weight=history.DETAIL, actor="human:chris",
                       summary=f"Who may have {before.name} changed", search=before.name)


def _row(row) -> MaterialRow:
    return MaterialRow(artifact_id=row["artifact_id"], project_id=row["project_id"], name=row["name"],
                       original_name=row["original_name"], role=row["role"], state=row["state"], origin=row["origin"],
                       system=row["system"], note=row["note"], access=json.loads(row["access_json"]),
                       detected=json.loads(row["detected_json"]), source=json.loads(row["source_json"]),
                       replaces=row["replaces"], created_at=row["created_at"], updated_at=row["updated_at"])


def _link(row) -> Link:
    return Link(seq=row["seq"], artifact_id=row["artifact_id"], project_id=row["project_id"],
                subject_kind=row["subject_kind"], subject_id=row["subject_id"], relation=row["relation"],
                actor=row["actor"], note=row["note"], pending=bool(row["pending"]), created_at=row["created_at"])
