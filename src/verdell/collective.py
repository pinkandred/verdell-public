"""The Collective: persistent creative identities.

A :class:`CollectiveMember` is who does the work. It is not an execution worker and holds no
runtime object. It never owns a provider client, a session, or a database connection (frozen
invariant I12: members are tenants, never instances). When a member works, Verdell resolves an
execution from the member plus a project and objective and hands that to the runtime.

A member's identity is independent of the model that happens to voice it: the default route is
a preference that projects may override, and changing it changes nothing about who the member is.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from enum import StrEnum

from .ids import new_id
from .storage import Database


class IdentityKind(StrEnum):
    """The standing text a member carries (vocabulary from the frozen identity architecture)."""

    PHILOSOPHY = "philosophy"
    DIRECTIVES = "directives"
    AESTHETIC = "aesthetic"
    TEMPERAMENT = "temperament"
    VOICE = "voice"


class Capability(StrEnum):
    """What a member may do during an execution, in Verdell terms.

    The runtime adapter maps capabilities to concrete runtime tools. Verdell code never names
    runtime tools, so a runtime change cannot silently widen a grant.
    """

    WORKSPACE_READ = "workspace.read"
    WORKSPACE_WRITE = "workspace.write"
    ARTIFACT_READ = "artifact.read"
    ARTIFACT_INSPECT = "artifact.inspect"
    ARTIFACT_SUBMIT = "artifact.submit"
    # Operational capabilities the runtime provides. Verdell decides who may use them; the runtime runs them.
    TERMINAL = "commands"
    WEB_RESEARCH = "web.research"
    BROWSER = "browser"
    VISION = "vision"
    IMAGE_GENERATE = "image.generate"
    CODE_EXECUTE = "code.execute"
    DELEGATE = "delegate"
    SKILLS = "skills"
    MEMORY = "memory"
    PLANNING = "planning"
    SESSION_RECALL = "session.recall"
    # Verdell semantics exposed to agents as thin tools.
    SCHEDULE = "schedule"
    WORK_DIRECT = "work.direct"
    CANON_READ = "canon.read"
    CANON_PROPOSE = "canon.propose"
    CANON_RECORD = "canon.record"
    REFERENCE_ADD = "reference.add"
    #: Open, inspect and file assets into the project's Godot project (the editor itself is reached over MCP).
    GODOT = "godot"
    #: Work as the Godot 2D Gameplay Engineer (contracts, measured playtests, handoff). Granted by craft backing only.
    GAMEPLAY_CRAFT = "craft.godot_gameplay"
    #: The four game crafts' tool (handbook, checks, the Unreal editor). Craft backing only.
    STUDIO_CRAFT = "craft.studio"


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    """A named, explicit grant. No capability is implied; an empty policy grants nothing.

    ``mcp_servers`` names configured MCP servers whose tools this grant includes. MCP servers are
    configuration (Settings → Integrations), so they are named, not enumerated in :class:`Capability`.
    """

    name: str
    capabilities: frozenset[Capability]
    mcp_servers: frozenset[str] = frozenset()

    def allows(self, capability: Capability) -> bool:
        return capability in self.capabilities

    def as_dict(self) -> dict:
        payload = {"name": self.name, "capabilities": sorted(c.value for c in self.capabilities)}
        if self.mcp_servers:
            payload["mcp_servers"] = sorted(self.mcp_servers)
        return payload

    @classmethod
    def from_dict(cls, payload: dict) -> "ToolPolicy":
        known = {c.value for c in Capability}
        return cls(name=payload["name"],
                   capabilities=frozenset(Capability(c) for c in payload["capabilities"] if c in known),
                   mcp_servers=frozenset(str(s) for s in payload.get("mcp_servers", ()) if str(s).strip()))

    @property
    def inherits(self) -> bool:
        """An empty grant written as ``collective-inherit`` means "use the Collective default"."""
        return self.name == "collective-inherit" and not self.capabilities and not self.mcp_servers


@dataclass(frozen=True, slots=True)
class CollectiveMember:
    id: str
    name: str
    role: str
    identity: dict[IdentityKind, str]
    default_route_id: str
    tool_policy: ToolPolicy
    # Private knowledge is a structural scope of its own; nothing in this slice writes to it yet.
    memory_scope: str = ""
    created_at: float = field(default_factory=time.time)

    def identity_text(self) -> str:
        order = [IdentityKind.PHILOSOPHY, IdentityKind.TEMPERAMENT, IdentityKind.AESTHETIC,
                 IdentityKind.VOICE, IdentityKind.DIRECTIVES]
        return "\n\n".join(f"{kind.value.title()}:\n{self.identity[kind]}" for kind in order if self.identity.get(kind))


@dataclass(frozen=True, slots=True)
class ProjectAssignment:
    member: CollectiveMember
    role: str
    rationale: str = ""


_SCHEMA_VERSION = 3
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS coll_members (
          id TEXT PRIMARY KEY,
          name TEXT NOT NULL UNIQUE,
          role TEXT NOT NULL,
          identity_json TEXT NOT NULL,
          default_route_id TEXT NOT NULL,
          tool_policy_json TEXT NOT NULL,
          memory_scope TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
    (2, """
        CREATE TABLE IF NOT EXISTS coll_project_members (
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          role TEXT NOT NULL,
          rationale TEXT NOT NULL,
          created_at REAL NOT NULL,
          PRIMARY KEY (project_id, member_id)
        )
    """),
    (3, """
        ALTER TABLE coll_members ADD COLUMN archived_at REAL NOT NULL DEFAULT 0
    """),
)


class MemberNotFound(LookupError):
    pass


class MemberStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("collective", _SCHEMA_VERSION, _MIGRATIONS)

    def create(self, *, name: str, role: str, identity: dict[IdentityKind, str], default_route_id: str,
               tool_policy: ToolPolicy) -> CollectiveMember:
        member_id = new_id("member")
        member = CollectiveMember(id=member_id, name=name, role=role, identity=dict(identity),
                                  default_route_id=default_route_id, tool_policy=tool_policy,
                                  memory_scope=f"member:{member_id}")
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO coll_members (id, name, role, identity_json, default_route_id, tool_policy_json, "
                "memory_scope, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (member.id, member.name, member.role, json.dumps({k.value: v for k, v in member.identity.items()}),
                 member.default_route_id, json.dumps(member.tool_policy.as_dict()), member.memory_scope,
                 member.created_at, member.created_at),
            )
        return member

    def get(self, member_id: str) -> CollectiveMember:
        row = self._db.read_one("SELECT * FROM coll_members WHERE id = ?", (member_id,))
        if row is None:
            raise MemberNotFound(member_id)
        return _member(row)

    def by_name(self, name: str) -> CollectiveMember:
        row = self._db.read_one("SELECT * FROM coll_members WHERE name = ?", (name,))
        if row is None:
            raise MemberNotFound(name)
        return _member(row)

    def list(self) -> list[CollectiveMember]:
        """The Collective as it works today. An archived member keeps its record (:meth:`get`) and is not listed."""
        return [_member(row) for row in self._db.read(
            "SELECT * FROM coll_members WHERE archived_at = 0 ORDER BY created_at")]

    def archive(self, member_id: str) -> None:
        self.get(member_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE coll_members SET archived_at = ?, updated_at = ? WHERE id = ? AND archived_at = 0",
                         (time.time(), time.time(), member_id))

    def archived(self) -> list[CollectiveMember]:
        return [_member(row) for row in self._db.read(
            "SELECT * FROM coll_members WHERE archived_at > 0 ORDER BY created_at")]

    def rewrite(self, member_id: str, *, role: str, identity: dict[IdentityKind, str]) -> None:
        self.get(member_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE coll_members SET role = ?, identity_json = ?, updated_at = ? WHERE id = ?",
                         (role, json.dumps({k.value: v for k, v in identity.items()}), time.time(), member_id))

    def associate_project(self, project_id: str, member_id: str, *, role: str = "",
                          rationale: str = "") -> None:
        self.get(member_id)
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO coll_project_members VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id, member_id) DO UPDATE SET role = excluded.role, "
                "rationale = excluded.rationale",
                (project_id, member_id, role, rationale, now),
            )

    def list_project(self, project_id: str) -> list[CollectiveMember]:
        return [_member(row) for row in self._db.read(
            "SELECT m.* FROM coll_members m JOIN coll_project_members p ON p.member_id = m.id "
            "WHERE p.project_id = ? AND m.archived_at = 0 ORDER BY p.created_at",
            (project_id,))]

    def list_assignments(self, project_id: str) -> list[ProjectAssignment]:
        members = {m.id: m for m in self.list_project(project_id)}
        rows = self._db.read(
            "SELECT member_id, role, rationale FROM coll_project_members "
            "WHERE project_id = ? ORDER BY created_at",
            (project_id,),
        )
        return [ProjectAssignment(member=members[row["member_id"]], role=row["role"],
                                  rationale=row["rationale"])
                for row in rows if row["member_id"] in members]

    def set_tool_policy(self, member_id: str, policy: ToolPolicy) -> None:
        self.get(member_id)
        with self._db.transaction() as conn:
            conn.execute("UPDATE coll_members SET tool_policy_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(policy.as_dict()), time.time(), member_id))

    def set_default_route(self, member_id: str, route_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE coll_members SET default_route_id = ?, updated_at = ? WHERE id = ?",
                         (route_id, time.time(), member_id))


def _member(row) -> CollectiveMember:
    return CollectiveMember(
        id=row["id"], name=row["name"], role=row["role"],
        identity={IdentityKind(k): v for k, v in json.loads(row["identity_json"]).items()},
        default_route_id=row["default_route_id"],
        tool_policy=ToolPolicy.from_dict(json.loads(row["tool_policy_json"])),
        memory_scope=row["memory_scope"], created_at=row["created_at"],
    )
