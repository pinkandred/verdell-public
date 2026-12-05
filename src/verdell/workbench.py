"""Verdell-owned first objective and workbench.

This is the product-facing plan for an approved project: what the Collective is
trying to accomplish, and the small set of creative work pieces that get there.
It is THE user-facing objective model. Execution needs a lower-level contract
(:class:`verdell.projects.Objective`); that contract is derived internally from a
piece when the piece runs (see :mod:`verdell.work`) and is never shown as a second
objective system. Runtime state for a piece (running, finished, blocked) is the
state of the runtime execution Verdell started for it.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from .ids import new_id
from .storage import Database

#: The member works from the whole description, so a longer one is refused, never cut.
DESCRIPTION_LIMIT = 6000
OBJECTIVE_ACTIVE = "active"
OBJECTIVE_COMPLETE = "complete"
OBJECTIVE_SUPERSEDED = "superseded"
OBJECTIVE_STATUSES = frozenset({OBJECTIVE_ACTIVE, OBJECTIVE_COMPLETE, OBJECTIVE_SUPERSEDED})

PIECE_QUEUED = "queued"
PIECE_ACTIVE = "active"
PIECE_COMPLETE = "complete"
PIECE_NEEDS_YOU = "needs_user"
PIECE_BLOCKED = "blocked"
PIECE_STATUSES = frozenset({PIECE_QUEUED, PIECE_ACTIVE, PIECE_COMPLETE, PIECE_NEEDS_YOU, PIECE_BLOCKED})

PLAN_READY = "ready"
PLAN_FAILED = "failed"
PLAN_NONE = "none"

_PERCENT = re.compile(r"\d+\s*%|\bpercent(?:age)?\b", re.I)
_VAGUE = re.compile(
    r"\b(sufficiently|explore the idea|enough progress|as needed|tbd|to be determined)\b",
    re.I,
)


class WorkbenchInvalid(ValueError):
    """A plan could not become durable Verdell state."""


@dataclass(frozen=True, slots=True)
class Objective:
    id: str
    project_id: str
    title: str
    intent: str
    completion_criteria: tuple[str, ...]
    status: str
    source: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    handed_over: bool = False

    def as_product(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "intent": self.intent,
            "completion_criteria": list(self.completion_criteria),
            "status": self.status,
            "handed_over": self.handed_over,
        }


@dataclass(frozen=True, slots=True)
class WorkPiece:
    id: str
    project_id: str
    objective_id: str
    title: str
    description: str
    owner_id: str
    status: str
    artifact_expectation: str = ""
    dependency_ids: tuple[str, ...] = ()
    sort_order: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    execution_id: str = ""
    result: str = ""
    attempts: int = 0
    contract_objective_id: str = ""
    autonomy_profile: str = ""


@dataclass(frozen=True, slots=True)
class WorkPieceDraft:
    key: str
    title: str
    description: str
    owner_id: str
    artifact_expectation: str = ""
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanRecord:
    project_id: str
    status: str
    error: str = ""
    objective_id: str = ""
    source: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0


_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_work_objectives (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          title TEXT NOT NULL,
          intent TEXT NOT NULL,
          criteria_json TEXT NOT NULL,
          status TEXT NOT NULL,
          source TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_work_objectives_project_idx
          ON proj_work_objectives(project_id, status, created_at);
        CREATE TABLE IF NOT EXISTS proj_work_pieces (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          objective_id TEXT NOT NULL,
          title TEXT NOT NULL,
          description TEXT NOT NULL,
          owner_id TEXT NOT NULL,
          status TEXT NOT NULL,
          artifact_expectation TEXT NOT NULL,
          dependency_ids_json TEXT NOT NULL,
          sort_order INTEGER NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_work_pieces_objective_idx
          ON proj_work_pieces(objective_id, sort_order);
        CREATE TABLE IF NOT EXISTS proj_work_plans (
          project_id TEXT PRIMARY KEY,
          status TEXT NOT NULL,
          error TEXT NOT NULL DEFAULT '',
          objective_id TEXT NOT NULL DEFAULT '',
          source TEXT NOT NULL DEFAULT '',
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
    (2, """
        ALTER TABLE proj_work_pieces ADD COLUMN execution_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_work_pieces ADD COLUMN result TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_work_pieces ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE proj_work_pieces ADD COLUMN contract_objective_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_work_pieces ADD COLUMN autonomy_profile TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_work_objectives ADD COLUMN handed_over INTEGER NOT NULL DEFAULT 0
    """),
)


class WorkbenchStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("workbench", _SCHEMA_VERSION, _MIGRATIONS)

    def current_objective(self, project_id: str) -> Objective | None:
        row = self._db.read_one(
            "SELECT * FROM proj_work_objectives WHERE project_id = ? AND status = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (project_id, OBJECTIVE_ACTIVE),
        )
        return _objective(row) if row else None

    def get_objective(self, objective_id: str) -> Objective:
        row = self._db.read_one("SELECT * FROM proj_work_objectives WHERE id = ?", (objective_id,))
        if row is None:
            raise LookupError(objective_id)
        return _objective(row)

    def list_objectives(self, project_id: str) -> list[Objective]:
        return [_objective(row) for row in self._db.read(
            "SELECT * FROM proj_work_objectives WHERE project_id = ? ORDER BY created_at",
            (project_id,))]

    def list_pieces(self, objective_id: str) -> list[WorkPiece]:
        return [_piece(row) for row in self._db.read(
            "SELECT * FROM proj_work_pieces WHERE objective_id = ? ORDER BY sort_order, created_at",
            (objective_id,))]

    def list_project_pieces(self, project_id: str) -> list[WorkPiece]:
        current = self.current_objective(project_id)
        if current is None:
            return []
        return self.list_pieces(current.id)

    def plan_record(self, project_id: str) -> PlanRecord | None:
        row = self._db.read_one("SELECT * FROM proj_work_plans WHERE project_id = ?", (project_id,))
        return _plan(row) if row else None

    def planning_status(self, project_id: str) -> str:
        record = self.plan_record(project_id)
        return record.status if record else PLAN_NONE

    def install(self, *, project_id: str, title: str, intent: str,
                criteria: tuple[str, ...], pieces: tuple[WorkPieceDraft, ...],
                member_ids: frozenset[str], source: str = "approval_plan") -> Objective:
        """Persist one objective and its work pieces atomically, or write nothing."""
        if self.current_objective(project_id) is not None:
            raise WorkbenchInvalid("this project already has an active objective")
        title = _clean(title, 120)
        intent = _clean(intent, 600)
        if not title or not intent:
            raise WorkbenchInvalid("objective is missing a title or desired outcome")
        criteria = _validate_criteria(criteria)
        drafts = _validate_drafts(pieces, member_ids)
        now = time.time()
        objective = Objective(
            id=new_id("objective"), project_id=project_id, title=title, intent=intent,
            completion_criteria=criteria, status=OBJECTIVE_ACTIVE, source=source,
            created_at=now, updated_at=now,
        )
        piece_ids = {draft.key: new_id("piece") for draft in drafts}
        records = []
        for index, draft in enumerate(drafts):
            missing = [key for key in draft.depends_on if key not in piece_ids]
            if missing:
                raise WorkbenchInvalid("a work piece depends on an unknown piece")
            if draft.key in draft.depends_on:
                raise WorkbenchInvalid("a work piece cannot depend on itself")
            records.append(WorkPiece(
                id=piece_ids[draft.key], project_id=project_id, objective_id=objective.id,
                title=draft.title, description=draft.description, owner_id=draft.owner_id,
                status=PIECE_QUEUED, artifact_expectation=draft.artifact_expectation,
                dependency_ids=tuple(piece_ids[key] for key in draft.depends_on),
                sort_order=index, created_at=now, updated_at=now,
            ))
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proj_work_objectives(id, project_id, title, intent, criteria_json, status, source,"
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (objective.id, project_id, objective.title, objective.intent,
                 json.dumps(list(objective.completion_criteria)), objective.status,
                 source, now, now),
            )
            for piece in records:
                conn.execute(
                    "INSERT INTO proj_work_pieces(id, project_id, objective_id, title, description, owner_id, status,"
                    " artifact_expectation, dependency_ids_json, sort_order, created_at, updated_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (piece.id, project_id, objective.id, piece.title, piece.description,
                     piece.owner_id, piece.status, piece.artifact_expectation,
                     json.dumps(list(piece.dependency_ids)), piece.sort_order,
                     piece.created_at, piece.updated_at),
                )
            conn.execute(
                "INSERT INTO proj_work_plans VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET status = excluded.status, error = excluded.error, "
                "objective_id = excluded.objective_id, source = excluded.source, updated_at = excluded.updated_at",
                (project_id, PLAN_READY, "", objective.id, source, now, now),
            )
        return objective

    # ── runtime-facing updates ───────────────────────────────────────────────
    def get_piece(self, piece_id: str) -> WorkPiece:
        row = self._db.read_one("SELECT * FROM proj_work_pieces WHERE id = ?", (piece_id,))
        if row is None:
            raise LookupError(piece_id)
        return _piece(row)

    def update_piece(self, piece_id: str, **fields) -> WorkPiece:
        allowed = {"status", "execution_id", "result", "attempts", "contract_objective_id", "owner_id",
                   "autonomy_profile", "description", "title"}
        items = [(k, v) for k, v in fields.items() if k in allowed]
        for key, value in items:
            if key == "status" and value not in PIECE_STATUSES:
                raise WorkbenchInvalid(f"unknown work piece status {value!r}")
        if items:
            sets = ", ".join(f"{k} = ?" for k, _ in items)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE proj_work_pieces SET {sets}, updated_at = ? WHERE id = ?",
                             (*[v for _, v in items], time.time(), piece_id))
        return self.get_piece(piece_id)

    def add_piece(self, *, objective_id: str, title: str, description: str, owner_id: str,
                  artifact_expectation: str = "", dependency_ids: tuple[str, ...] = ()) -> WorkPiece:
        objective = self.get_objective(objective_id)
        title, description = _clean(title, 120), _clean(description, DESCRIPTION_LIMIT)
        if not title or not description:
            raise WorkbenchInvalid("a work piece is missing a title or description")
        existing = self.list_pieces(objective.id)
        known = {p.id for p in existing}
        if any(dep not in known for dep in dependency_ids):
            raise WorkbenchInvalid("a work piece depends on an unknown piece")
        now = time.time()
        piece_id = new_id("piece")
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proj_work_pieces(id, project_id, objective_id, title, description, owner_id, status,"
                " artifact_expectation, dependency_ids_json, sort_order, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (piece_id, objective.project_id, objective.id, title, description, owner_id, PIECE_QUEUED,
                 _clean(artifact_expectation, 240), json.dumps(list(dependency_ids)), len(existing), now, now))
        return self.get_piece(piece_id)

    def set_handed_over(self, objective_id: str, handed_over: bool) -> Objective:
        with self._db.transaction() as conn:
            conn.execute("UPDATE proj_work_objectives SET handed_over = ?, updated_at = ? WHERE id = ?",
                         (int(handed_over), time.time(), objective_id))
        return self.get_objective(objective_id)

    def set_objective_status(self, objective_id: str, status: str) -> Objective:
        if status not in OBJECTIVE_STATUSES:
            raise WorkbenchInvalid(f"unknown objective status {status!r}")
        with self._db.transaction() as conn:
            conn.execute("UPDATE proj_work_objectives SET status = ?, updated_at = ? WHERE id = ?",
                         (status, time.time(), objective_id))
        return self.get_objective(objective_id)

    def ready_pieces(self, objective_id: str) -> list[WorkPiece]:
        """Queued pieces whose dependencies are all complete, in workbench order."""
        pieces = self.list_pieces(objective_id)
        done = {p.id for p in pieces if p.status == PIECE_COMPLETE}
        return [p for p in pieces if p.status == PIECE_QUEUED and all(d in done for d in p.dependency_ids)]

    def record_failure(self, project_id: str, error: str, *, source: str = "approval_plan") -> PlanRecord:
        now = time.time()
        error = _clean(error, 400) or "planning failed"
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proj_work_plans VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET status = excluded.status, error = excluded.error, "
                "objective_id = excluded.objective_id, source = excluded.source, updated_at = excluded.updated_at",
                (project_id, PLAN_FAILED, error, "", source, now, now),
            )
        return self.plan_record(project_id)


def _validate_criteria(criteria) -> tuple[str, ...]:
    if isinstance(criteria, str):
        criteria = [part.strip() for part in re.split(r"[\n;]", criteria) if part.strip()]
    if not isinstance(criteria, (list, tuple)):
        raise WorkbenchInvalid("completion criteria must be a list")
    cleaned = []
    for item in criteria:
        text = _clean(item, 240)
        if not text:
            continue
        if _PERCENT.search(text):
            raise WorkbenchInvalid("completion criteria cannot be a percentage")
        if _VAGUE.search(text):
            raise WorkbenchInvalid("completion criteria must be a concrete outcome")
        if len(text) < 12:
            raise WorkbenchInvalid("completion criteria must be specific")
        cleaned.append(text)
        if len(cleaned) == 8:
            break
    if len(cleaned) < 2:
        raise WorkbenchInvalid("an objective needs concrete completion criteria")
    return tuple(cleaned)


def _validate_drafts(pieces: tuple[WorkPieceDraft, ...], member_ids: frozenset[str]) -> tuple[WorkPieceDraft, ...]:
    if not isinstance(pieces, (list, tuple)):
        raise WorkbenchInvalid("work pieces must be a list")
    drafts = []
    seen = set()
    for piece in pieces:
        if not isinstance(piece, WorkPieceDraft):
            raise WorkbenchInvalid("work pieces must be drafts")
        key = _clean(piece.key, 40).casefold() or f"piece-{len(drafts)+1}"
        title = _clean(piece.title, 120)
        description = _clean(piece.description, DESCRIPTION_LIMIT)
        if len(" ".join(str(piece.description or "").split())) > DESCRIPTION_LIMIT:
            raise WorkbenchInvalid(f"a work piece description is longer than {DESCRIPTION_LIMIT} characters")
        if not title or not description:
            raise WorkbenchInvalid("a work piece is missing a title or description")
        if key in seen:
            raise WorkbenchInvalid("work piece keys must be unique")
        if piece.owner_id not in member_ids:
            raise WorkbenchInvalid("a work piece must be owned by a project Collective member")
        seen.add(key)
        drafts.append(WorkPieceDraft(
            key=key, title=title, description=description, owner_id=piece.owner_id,
            artifact_expectation=_clean(piece.artifact_expectation, 240),
            depends_on=tuple(_clean(dep, 40).casefold() for dep in piece.depends_on if _clean(dep, 40)),
        ))
        if len(drafts) == 6:
            break
    if len(drafts) < 2:
        raise WorkbenchInvalid("a workbench needs at least two work pieces")
    known = {draft.key for draft in drafts}
    for draft in drafts:
        for dep in draft.depends_on:
            if dep not in known:
                raise WorkbenchInvalid("a work piece depends on an unknown piece")
            if dep == draft.key:
                raise WorkbenchInvalid("a work piece cannot depend on itself")
    return tuple(drafts)


def _clean(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit].strip()


def _objective(row) -> Objective:
    keys = row.keys()
    return Objective(
        id=row["id"], project_id=row["project_id"], title=row["title"], intent=row["intent"],
        completion_criteria=tuple(json.loads(row["criteria_json"])), status=row["status"],
        source=row["source"], created_at=row["created_at"], updated_at=row["updated_at"],
        handed_over=bool(row["handed_over"]) if "handed_over" in keys else False,
    )


def _piece(row) -> WorkPiece:
    keys = row.keys()

    def opt(name, default=""):
        return row[name] if name in keys and row[name] is not None else default

    return WorkPiece(
        id=row["id"], project_id=row["project_id"], objective_id=row["objective_id"],
        title=row["title"], description=row["description"], owner_id=row["owner_id"],
        status=row["status"], artifact_expectation=row["artifact_expectation"],
        dependency_ids=tuple(json.loads(row["dependency_ids_json"] or "[]")),
        sort_order=int(row["sort_order"] or 0), created_at=row["created_at"],
        updated_at=row["updated_at"], execution_id=opt("execution_id"), result=opt("result"),
        attempts=int(opt("attempts", 0) or 0), contract_objective_id=opt("contract_objective_id"),
        autonomy_profile=opt("autonomy_profile"),
    )


def _plan(row) -> PlanRecord:
    return PlanRecord(
        project_id=row["project_id"], status=row["status"], error=row["error"],
        objective_id=row["objective_id"], source=row["source"],
        created_at=row["created_at"], updated_at=row["updated_at"],
    )
