"""Verdell identifiers. Prefixes make an id's kind visible wherever it appears (logs, provenance, UI)."""

from __future__ import annotations

import uuid

PREFIXES = {
    "member": "mem",
    "project": "prj",
    "objective": "obj",
    "route": "rte",
    "execution": "exe",
    "segment": "seg",
    "direction": "dir",
    "artifact": "art",
    "handoff": "hof",
    "review": "rev",
    "note": "nte",
    "session": "vss",  # Hermes session ids are minted by Verdell so they are known before execution starts
    "conversation": "cnv",
    "message": "msg",
    "proposal": "prp",
    "piece": "wpc",
    "attention": "att",
    "outcome": "out",
    "schedule": "sch",
    "canon": "cnn",
    "council": "cnc",
    "integration": "int",
    "crystallization": "cry",
    "concept": "cph",
    "candidate": "cnd",
    "import": "imp",
    "gameplay": "gpw",
    "playrun": "gpr",
    "envart": "eaw",
    "lab_turn": "ltn",
    "lab_agent": "lag",
    "project_session": "pss",
    "brain_memory": "bmm",
    "practice": "prc",
    "evidence": "evd",
    "project_event": "pev",
    "restore_plan": "rpl",
    "provider_failure": "pfl",
    "library_practice": "lib",
    "unattended": "una",
}


def new_id(kind: str) -> str:
    return f"{PREFIXES[kind]}_{uuid.uuid4().hex[:16]}"
