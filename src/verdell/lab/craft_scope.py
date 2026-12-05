"""What a Collective member may do in LAB, decided per task.

A member keeps their identity everywhere. What changes in LAB is permission, and it is never granted by role alone:

1. the member's established craft (the one backing them in *this* project) must explicitly include implementation, and
2. the current task must fall within that craft.

Only then does the member get build tools, and only the minimum for the craft: the files the craft owns, the tools it
works with, in an isolated copy, proven by Verdell. Everything else — a concept artist, a craft that produces media
rather than code, a technical member asked about something outside their craft — is a read-only consultation.
Nothing here is stored as a grant: it is worked out again for every turn.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass

from ..collective import Capability as C


@dataclass(frozen=True, slots=True)
class CraftScope:
    craft_id: str
    craft_name: str
    #: What the craft owns, in plain words (shown to Chris and to the member).
    covers: str
    #: Words that place a task inside the craft.
    domain: tuple[str, ...]
    #: Files the craft may change (fnmatch patterns against paths relative to the project folder).
    writes: tuple[str, ...]
    #: The tools the craft's implementation work needs, and no more.
    capabilities: frozenset

    def as_dict(self) -> dict:
        return {"craft_id": self.craft_id, "craft_name": self.craft_name, "covers": self.covers,
                "writes": list(self.writes), "capabilities": sorted(str(c) for c in self.capabilities)}


#: Read-only consultation: look, read, research, suggest Canon.
CONSULT = frozenset({C.WORKSPACE_READ, C.ARTIFACT_READ, C.ARTIFACT_INSPECT, C.VISION, C.CANON_READ, C.CANON_PROPOSE,
                     C.WEB_RESEARCH, C.SKILLS})

SCOPES: dict[str, CraftScope] = {
    "godot_2d_gameplay_engineer": CraftScope(
        "godot_2d_gameplay_engineer", "Godot 2D Gameplay Engineer",
        "gameplay in the Godot project: player movement and controls, jumping and physics, collisions, camera, "
        "enemies and hazards, and how the game feels to play",
        ("movement", "move", "moves", "player", "jump", "jumps", "jumping", "gravity", "physics", "collision",
         "collide", "controls", "control", "input", "camera", "enemy", "enemies", "hazard", "platform", "platforming",
         "speed", "acceleration", "friction", "coyote", "dash", "feel", "feels", "gameplay", "controller", "velocity",
         "wall", "ledge", "slope", "respawn", "run", "running", "land", "landing", "floaty", "responsive"),
        ("*.gd", "*/*.gd", "**/*.gd", "*.tscn", "**/*.tscn", "*.tres", "**/*.tres", "project.godot"),
        frozenset({C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.TERMINAL, C.VISION, C.GAMEPLAY_CRAFT, C.ARTIFACT_READ,
                   C.CANON_READ, C.CANON_PROPOSE})),
}


def scope_of(app, member_id: str, project_id: str) -> CraftScope | None:
    """The implementation scope of the craft backing this member *in this project*, if that craft implements."""
    backing = app.crafts.backing(member_id, project_id)
    return SCOPES.get(backing.id) if backing is not None else None


def within(scope: CraftScope, text: str) -> tuple[bool, list[str]]:
    """Whether a task falls within the craft, by the words it uses, and which words placed it there."""
    words = set(re.findall(r"[a-z][a-z\-]+", (text or "").lower()))
    phrase = " ".join((text or "").lower().split())
    hits = [w for w in scope.domain if (w in words if " " not in w else w in phrase)]
    return bool(hits), hits


def outside(scope: CraftScope, paths) -> list[str]:
    """Changed files the craft does not own."""
    return [p for p in paths if not any(fnmatch.fnmatch(p, pattern) for pattern in scope.writes)]


def craft_names(scope: CraftScope) -> tuple[str, ...]:
    """What Chris might call someone by their craft: "Godot Engineer", "Gameplay Engineer", "Environment Artist"."""
    name = scope.craft_name.lower()
    words = name.replace("2d ", "").split()
    return tuple(dict.fromkeys((name, " ".join(words), " ".join(words[-2:]), f"{words[0]} {words[-1]}")))
