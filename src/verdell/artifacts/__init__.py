"""Artifacts: Verdell-native, first-class work products.

The runtime may produce files and tool results. Verdell decides which of those are artifacts,
records what they are for and where they came from, and owns their review state. Artifacts live
in Verdell's ledger and content store and exist independently of any runtime transcript.
"""

from .models import (  # noqa: F401
    Artifact,
    ArtifactContract,
    ArtifactStatus,
    Provenance,
    RelationKind,
)
