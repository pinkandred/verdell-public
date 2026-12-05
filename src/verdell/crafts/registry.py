"""Which crafts exist, and which Collective members they back.

A craft specialist is a persistent professional package — role, handbook, recipes, checks, tool, handoff standard —
that a member works through. The member keeps their own identity; the craft is what they know how to do well, and it
stays the same whichever model voices them.

A member is backed **by assignment**: Chris (or a project's setup) backs a member with a craft, for one project or everywhere
  (``coll_member_crafts``). The Godot 2D Gameplay Engineer works this way: "Ivo Mercer, backed by the Godot 2D Gameplay
  Engineer".
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from ..storage import Database
from .handbook import section as _section, sections as _sections

CAPABILITY, ASSIGNMENT = "capability", "assignment"


@dataclass(frozen=True, slots=True)
class Specialist:
    """A craft, by its stable id. ``built`` is False for a craft Verdell can already route work to and back a member
    with, but whose package (handbook, tool, checks) does not exist yet."""

    id: str
    name: str
    version: str
    role: str
    identity: dict
    working_card: str
    tool: str
    handbook_path: Path | None
    backing: str
    built: bool = True

    def handbook(self) -> str:
        if self.handbook_path is None:
            raise LookupError(f"{self.name} has no handbook yet: the craft is declared, not built")
        return self.handbook_path.read_text(encoding="utf-8")

    def sections(self) -> dict[str, str]:
        return _sections(self.handbook())

    def section(self, query: str) -> tuple[str, str] | None:
        return _section(self.handbook(), query)

    @property
    def label(self) -> str:
        return f"{self.id}@{self.version}"

    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "version": self.version, "role": self.role, "tool": self.tool,
                "backing": self.backing, "built": self.built}


def specialists() -> dict[str, Specialist]:
    from . import animation, asset_3d, concept_art, godot_gameplay, unreal_level
    game = {c.ID: Specialist(c.ID, c.NAME, c.VERSION, c.IDENTITY["role"], c.IDENTITY, c.WORKING_CARD,
                             "verdell_studio_craft", Path(c.__file__).with_name("handbook.md"), ASSIGNMENT)
            for c in (unreal_level, asset_3d, animation, concept_art)}
    return {
        **game,
        godot_gameplay.ID: Specialist(godot_gameplay.ID, godot_gameplay.NAME, godot_gameplay.VERSION,
                                      godot_gameplay.IDENTITY["role"], godot_gameplay.IDENTITY,
                                      godot_gameplay.WORKING_CARD, "verdell_gameplay",
                                      Path(godot_gameplay.__file__).with_name("handbook.md"), ASSIGNMENT),
    }


#: Crafts Verdell knows by id and can route work to before their package exists. A member can be backed by one — it
#: names what they are responsible for — but it carries no handbook and no tool until the craft is built.
DECLARED: dict[str, Specialist] = {
    "environment_gameplay_artist": Specialist(
        "environment_gameplay_artist", "Environment Gameplay Artist", "0",
        "Environment art in the game's scenes that agrees with the collision the player moves through",
        {"role": "Environment art in the game's scenes that agrees with the collision the player moves through"},
        "", "", None, ASSIGNMENT, built=False),
}


def crafts() -> dict[str, Specialist]:
    """Every craft by stable id: the built packages and the ones only declared so far."""
    return {**specialists(), **DECLARED}


def craft(craft_id: str) -> Specialist:
    found = crafts().get(craft_id)
    if found is None:
        raise LookupError(f"no craft {craft_id!r}; known: {', '.join(crafts())}")
    return found


def specialist(specialist_id: str) -> Specialist:
    found = specialists().get(specialist_id)
    if found is None:
        raise LookupError(f"no craft specialist {specialist_id!r}; known: {', '.join(specialists())}")
    return found


_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS coll_member_crafts (
          member_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          specialist_id TEXT NOT NULL,
          assigned_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          PRIMARY KEY (member_id, project_id)
        )
    """),
)


class CraftBackings:
    """Member ← craft assignments. ``project_id`` "" means the member is backed in every project."""

    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("crafts", _SCHEMA_VERSION, _MIGRATIONS)

    def back(self, member_id: str, specialist_id: str, *, project_id: str = "", by: str = "human:chris") -> Specialist:
        found = craft(specialist_id)
        if found.backing != ASSIGNMENT:
            raise ValueError(f"the {found.name} is not assigned to members")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO coll_member_crafts VALUES (?, ?, ?, ?, ?) ON CONFLICT(member_id, project_id) DO UPDATE "
                         "SET specialist_id = excluded.specialist_id, assigned_by = excluded.assigned_by, "
                         "created_at = excluded.created_at", (member_id, project_id, specialist_id, by, time.time()))
        return found

    def release(self, member_id: str, *, project_id: str = "") -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM coll_member_crafts WHERE member_id = ? AND project_id = ?",
                                (member_id, project_id)).rowcount > 0

    def backing(self, member_id: str, project_id: str = "") -> Specialist | None:
        """The assigned craft for a member in a project: the project's own assignment, else the member's everywhere."""
        if not member_id:
            return None
        row = self._db.read_one("SELECT specialist_id FROM coll_member_crafts WHERE member_id = ? AND project_id IN (?, '') "
                                "ORDER BY project_id = '' LIMIT 1", (member_id, project_id or ""))
        if row is None:
            return None
        return crafts().get(row["specialist_id"])

    def members(self, specialist_id: str, project_id: str = "") -> list[str]:
        rows = self._db.read("SELECT member_id FROM coll_member_crafts WHERE specialist_id = ? AND project_id IN (?, '')",
                             (specialist_id, project_id or ""))
        return list(dict.fromkeys(r["member_id"] for r in rows))

    def crafts_for(self, member_id: str, project_id: str = "") -> list[dict]:
        """Every craft backing a member here, for display and provenance."""
        out = []
        assigned = self.backing(member_id, project_id)
        if assigned is not None:
            out.append({**assigned.summary(), "how": ASSIGNMENT})
        return out
