from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ArtifactStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"
    SUPERSEDED = "superseded"


class RelationKind(StrEnum):
    DERIVED_FROM = "derived_from"  # child was made from parent
    SUPERSEDES = "supersedes"  # recorded only when review accepts a derived artifact in the parent's place
    COMPANION_OF = "companion_of"  # e.g. a design note that describes a concept
    VARIANT_OF = "variant_of"  # another take on the same brief ("try another")


@dataclass(frozen=True, slots=True)
class ArtifactContract:
    """What an expected artifact is *for*, and what that makes it need.

    Carried from the frozen Verdell lesson: technically valid, on-direction artifacts can still be
    unusable downstream, so purpose and requirements are stated per artifact. ``checks`` are the
    subset of requirements a machine can decide; everything else is judgement for review.
    """

    purpose: str
    requirements: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    media_type: str = ""

    def as_dict(self) -> dict:
        return {"purpose": self.purpose, "requirements": list(self.requirements), "checks": list(self.checks),
                "media_type": self.media_type}

    @classmethod
    def from_dict(cls, payload: dict) -> "ArtifactContract":
        return cls(purpose=payload.get("purpose", ""), requirements=tuple(payload.get("requirements", ())),
                   checks=tuple(payload.get("checks", ())), media_type=payload.get("media_type", ""))


@dataclass(frozen=True, slots=True)
class Artifact:
    id: str
    project_id: str
    kind: str
    title: str
    media_type: str
    content_hash: str
    size_bytes: int
    status: ArtifactStatus
    created_by_member_id: str
    execution_id: str
    created_at: float


@dataclass(frozen=True, slots=True)
class Provenance:
    artifact_id: str
    project_id: str
    member_id: str
    execution_id: str
    hermes_session_id: str
    segment_seq: int
    route: dict
    #: The tool the runtime actually executed to register the artifact (post name-repair).
    executed_tool: str
    tool_call_id: str
    #: When the bytes came from a workspace file: the executed tool that last wrote that file.
    source_tool: str
    source_tool_call_id: str
    source_path: str
    input_artifact_ids: tuple[str, ...]
    reference_artifact_ids: tuple[str, ...]
    handoff_id: str
    contract: ArtifactContract
    content_hash: str
    recorded_at: float
    extra: dict = field(default_factory=dict)
