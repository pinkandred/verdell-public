"""Projects and objectives.

A project owns its brief, aesthetic direction, workspace, and objectives. It may own any number of
runtime sessions, but only indirectly: executions belong to projects, and runtime session ids
belong to executions (see :mod:`verdell.executions`). A runtime session is never a project.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .artifacts import ArtifactContract
from .ids import new_id
from .storage import Database


@dataclass(frozen=True, slots=True)
class AestheticDirection:
    statement: str
    palette: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {"statement": self.statement, "palette": list(self.palette), "avoid": list(self.avoid)}

    @classmethod
    def from_dict(cls, payload: dict) -> "AestheticDirection":
        return cls(statement=payload["statement"], palette=tuple(payload.get("palette", ())),
                   avoid=tuple(payload.get("avoid", ())))


@dataclass(frozen=True, slots=True)
class Project:
    id: str
    title: str
    brief: str
    direction: AestheticDirection
    workspace: Path
    created_at: float = field(default_factory=time.time)


@dataclass(frozen=True, slots=True)
class Objective:
    id: str
    project_id: str
    title: str
    description: str
    assigned_member_id: str
    contract: ArtifactContract
    #: Artifacts deliberately selected as references for this objective. Selection is explicit:
    #: feeding every artifact into every execution is how a background inherits a protagonist.
    reference_artifact_ids: tuple[str, ...] = ()
    created_at: float = field(default_factory=time.time)


_SCHEMA_VERSION = 3
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_projects (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          brief TEXT NOT NULL,
          direction_json TEXT NOT NULL,
          workspace TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS proj_objectives (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL REFERENCES proj_projects(id),
          title TEXT NOT NULL,
          description TEXT NOT NULL,
          assigned_member_id TEXT NOT NULL,
          contract_json TEXT NOT NULL,
          reference_artifact_ids_json TEXT NOT NULL,
          created_at REAL NOT NULL
        )
    """),
    (2, """
        CREATE TABLE IF NOT EXISTS proj_creative (
          project_id TEXT PRIMARY KEY REFERENCES proj_projects(id),
          proposal_id TEXT NOT NULL,
          brief TEXT NOT NULL,
          creative_json TEXT NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
    (3, """
        CREATE TABLE IF NOT EXISTS proj_systems (
          project_id TEXT NOT NULL REFERENCES proj_projects(id),
          system TEXT NOT NULL,
          since REAL NOT NULL,
          PRIMARY KEY (project_id, system)
        )
    """),
)

#: The working systems a project can be worked in. A project is one thing; a system is a way of working on it.
COLLECTIVE, LAB = "collective", "lab"


class ProjectStore:
    def __init__(self, db: Database, workspaces_root: Path) -> None:
        self._db = db
        self._workspaces_root = Path(workspaces_root)
        db.migrate("projects", _SCHEMA_VERSION, _MIGRATIONS)

    def create(self, *, title: str, brief: str, direction: AestheticDirection,
               workspace: Path | None = None) -> Project:
        """A new project. Its workspace is a managed folder under Verdell's data, unless the project lives in a folder
        Chris already works in (a LAB project's repository)."""
        project_id = new_id("project")
        if workspace is None:
            workspace = self._workspaces_root / project_id
            workspace.mkdir(parents=True, exist_ok=True)
        project = Project(id=project_id, title=title, brief=brief, direction=direction, workspace=workspace)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_projects VALUES (?, ?, ?, ?, ?, ?)",
                         (project.id, project.title, project.brief, json.dumps(direction.as_dict()),
                          str(workspace), project.created_at))
        return project

    def get(self, project_id: str) -> Project:
        row = self._db.read_one("SELECT * FROM proj_projects WHERE id = ?", (project_id,))
        if row is None:
            raise LookupError(project_id)
        return Project(id=row["id"], title=row["title"], brief=row["brief"],
                       direction=AestheticDirection.from_dict(json.loads(row["direction_json"])),
                       workspace=Path(row["workspace"]), created_at=row["created_at"])

    def list(self) -> list[Project]:
        return [self.get(row["id"]) for row in self._db.read("SELECT id FROM proj_projects ORDER BY created_at")]

    # ── working systems ──────────────────────────────────────────────────────
    def systems(self, project_id: str) -> set[str]:
        """The systems this project is worked in. A project with no record is a Collective project (every project
        made before systems were recorded came from the Collective)."""
        rows = self._db.read("SELECT system FROM proj_systems WHERE project_id = ?", (project_id,))
        if rows:
            return {r["system"] for r in rows}
        try:
            # A LAB folder opened before systems were recorded made a LAB-only project.
            if self._db.read_one("SELECT 1 FROM proj_lab WHERE project_id = ?", (project_id,)) is not None:
                return {LAB}
        except Exception:
            pass
        return {COLLECTIVE}

    def add_system(self, project_id: str, system: str) -> set[str]:
        self.get(project_id)
        now = time.time()
        with self._db.transaction() as conn:
            if not conn.execute("SELECT 1 FROM proj_systems WHERE project_id = ?", (project_id,)).fetchone() \
                    and system != COLLECTIVE:
                # The first explicit record keeps what the project already was.
                conn.execute("INSERT OR IGNORE INTO proj_systems VALUES (?, ?, ?)", (project_id, COLLECTIVE, now))
            conn.execute("INSERT OR IGNORE INTO proj_systems VALUES (?, ?, ?)", (project_id, system, now))
        return self.systems(project_id)

    def set_only_system(self, project_id: str, system: str) -> None:
        """A project born in one system (a LAB folder) starts in that system alone."""
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM proj_systems WHERE project_id = ?", (project_id,))
            conn.execute("INSERT INTO proj_systems VALUES (?, ?, ?)", (project_id, system, time.time()))

    def in_system(self, system: str) -> list[Project]:
        return [p for p in self.list() if system in self.systems(p.id)]

    # ── the approved creative direction ──────────────────────────────────────
    def set_creative(self, project_id: str, *, proposal_id: str, brief: str, creative: dict) -> None:
        """What crystallization found and Chris approved: proposition, references and Prime Artifacts (by artifact
        id, with Verdell's reading), aesthetic direction and palette, constraints, research, first objective."""
        self.get(project_id)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_creative VALUES (?, ?, ?, ?, ?) ON CONFLICT(project_id) DO UPDATE SET "
                         "proposal_id = excluded.proposal_id, brief = excluded.brief, "
                         "creative_json = excluded.creative_json, updated_at = excluded.updated_at",
                         (project_id, proposal_id, brief, json.dumps(creative), time.time()))

    def creative(self, project_id: str) -> dict:
        row = self._db.read_one("SELECT * FROM proj_creative WHERE project_id = ?", (project_id,))
        if row is None:
            return {}
        return {**json.loads(row["creative_json"] or "{}"), "brief": row["brief"], "proposal_id": row["proposal_id"]}

    def add_objective(self, *, project_id: str, title: str, description: str, assigned_member_id: str,
                      contract: ArtifactContract, reference_artifact_ids: tuple[str, ...] = ()) -> Objective:
        objective = Objective(id=new_id("objective"), project_id=project_id, title=title, description=description,
                              assigned_member_id=assigned_member_id, contract=contract,
                              reference_artifact_ids=tuple(reference_artifact_ids))
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_objectives VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (objective.id, project_id, title, description, assigned_member_id,
                          json.dumps(contract.as_dict()), json.dumps(list(objective.reference_artifact_ids)),
                          objective.created_at))
        return objective

    def get_objective(self, objective_id: str) -> Objective:
        row = self._db.read_one("SELECT * FROM proj_objectives WHERE id = ?", (objective_id,))
        if row is None:
            raise LookupError(objective_id)
        return Objective(id=row["id"], project_id=row["project_id"], title=row["title"],
                         description=row["description"], assigned_member_id=row["assigned_member_id"],
                         contract=ArtifactContract.from_dict(json.loads(row["contract_json"])),
                         reference_artifact_ids=tuple(json.loads(row["reference_artifact_ids_json"])),
                         created_at=row["created_at"])

    def list_objectives(self, project_id: str) -> list[Objective]:
        return [self.get_objective(r["id"]) for r in
                self._db.read("SELECT id FROM proj_objectives WHERE project_id = ? ORDER BY created_at", (project_id,))]
