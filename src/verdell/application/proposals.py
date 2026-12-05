"""Verdell-native project proposals. Meaning lives here, not in Hermes state.db."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from ..ids import new_id
from ..storage import Database

AWAITING = "awaiting_user"
DEFERRED = "deferred"
APPROVED = "approved"
REROLLED = "rerolled"
REJECTED = "rejected"
DRAFT = "draft"
VISIBLE = frozenset({DRAFT, AWAITING})

#: Crystallization runs: the background research and synthesis that turns a seed into a proposal.
RUNNING = "running"
READY = "ready"
FAILED = "failed"
CANCELLED = "cancelled"
INTERRUPTED = "interrupted"

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_proposals (
          id TEXT PRIMARY KEY,
          conversation_id TEXT NOT NULL,
          session_id TEXT NOT NULL,
          title TEXT NOT NULL,
          summary TEXT NOT NULL,
          direction TEXT NOT NULL,
          members_json TEXT NOT NULL,
          approach_json TEXT NOT NULL,
          status TEXT NOT NULL,
          parent_id TEXT NOT NULL DEFAULT '',
          project_id TEXT NOT NULL DEFAULT '',
          route_snapshot_json TEXT NOT NULL DEFAULT '{}',
          quiet_until_turn INTEGER NOT NULL DEFAULT 0,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_proposals_conv_idx
          ON app_proposals(conversation_id, updated_at);
        CREATE INDEX IF NOT EXISTS app_proposals_status_idx
          ON app_proposals(status, updated_at);
    """),
    (2, """
        ALTER TABLE app_proposals ADD COLUMN brief TEXT NOT NULL DEFAULT '';
        ALTER TABLE app_proposals ADD COLUMN creative_json TEXT NOT NULL DEFAULT '{}';
        CREATE TABLE IF NOT EXISTS app_crystallizations (
          id TEXT PRIMARY KEY,
          conversation_id TEXT NOT NULL,
          session_id TEXT NOT NULL,
          mode TEXT NOT NULL,
          direction TEXT NOT NULL DEFAULT '',
          parent_proposal_id TEXT NOT NULL DEFAULT '',
          proposal_id TEXT NOT NULL DEFAULT '',
          status TEXT NOT NULL,
          stage TEXT NOT NULL DEFAULT '',
          detail TEXT NOT NULL DEFAULT '',
          error TEXT NOT NULL DEFAULT '',
          progress_json TEXT NOT NULL DEFAULT '{}',
          started_at REAL NOT NULL,
          updated_at REAL NOT NULL,
          finished_at REAL NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS app_crystallizations_conv_idx
          ON app_crystallizations(conversation_id, started_at)
    """),
)


class ProposalInvalid(ValueError):
    """Structured model output could not become a proposal."""


@dataclass(frozen=True, slots=True)
class ProposedMember:
    name: str
    role: str
    personality: str
    rationale: str
    specialty: str = ""
    philosophy: str = ""
    voice: str = ""
    tension: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "role": self.role, "personality": self.personality, "rationale": self.rationale,
                "specialty": self.specialty, "philosophy": self.philosophy, "voice": self.voice,
                "tension": self.tension}


@dataclass(frozen=True, slots=True)
class ProjectProposal:
    id: str
    conversation_id: str
    session_id: str
    title: str
    summary: str
    direction: str
    members: tuple[ProposedMember, ...]
    approach: tuple[str, ...]
    status: str
    parent_id: str = ""
    project_id: str = ""
    route_snapshot: dict = field(default_factory=dict)
    quiet_until_turn: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    #: Chris's idea in his own words, kept verbatim for the life of the idea (the summary is Verdell's prose).
    brief: str = ""
    #: The crystallization record: proposition, references with Verdell's reading, primes, aesthetic, constraints,
    #: research, first objective, production approach, strangeness, queries. See ``creative/genesis.py``.
    creative: dict = field(default_factory=dict)

    def as_product(self, session_id: str = "") -> dict:
        """Product card payload. No route or runtime ids."""
        creative = self.creative or {}
        first = creative.get("first_objective") or {}
        return {
            "id": self.id,
            "project_id": self.project_id,
            "name": self.title,
            "objective": self.summary,
            "status": self.status,
            "direction": self.direction,
            "proposition": creative.get("proposition", ""),
            "collective": [
                {"id": "", "name": m.name, "role": m.role, "specialty": m.specialty,
                 "personality": m.personality, "reason": m.rationale, "philosophy": m.philosophy,
                 "voice": m.voice, "tension": m.tension}
                for m in self.members
            ],
            "phases": [{"title": f"First move {i}", "outcome": step}
                       for i, step in enumerate(self.approach, 1)],
            "approach": " ".join(self.approach),
            "approach_steps": list(self.approach),
            "first_objective": first if first.get("title") else None,
            "production": list(creative.get("production") or []),
            "aesthetic": creative.get("aesthetic") or {},
            "relationship": creative.get("relationship", ""),
            "constraints": list(creative.get("constraints") or []),
            "constraint_conflict": creative.get("constraint_conflict", ""),
            "synthesis_stale": bool(creative.get("synthesis_stale")),
            "strangeness": int(creative.get("strangeness", 1) or 0),
            "research": _research_card(creative),
            "brief": self.brief,
            "session": session_id or self.session_id,
        }

    def attention(self) -> dict:
        return {
            "id": self.id,
            "kind": "proposal",
            "title": f"Approve {self.title}",
            "detail": self.summary,
            "needs_user": True,
            "category": "decision_required",
        }


class ProposalStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("proposals", _SCHEMA_VERSION, _MIGRATIONS)

    def get(self, proposal_id: str) -> ProjectProposal:
        row = self._db.read_one("SELECT * FROM app_proposals WHERE id = ?", (proposal_id,))
        if row is None:
            raise LookupError(proposal_id)
        return _proposal(row)

    def awaiting_for(self, conversation_id: str) -> ProjectProposal | None:
        row = self._db.read_one(
            "SELECT * FROM app_proposals WHERE conversation_id = ? AND status IN (?, ?) "
            "ORDER BY updated_at DESC LIMIT 1",
            (conversation_id, AWAITING, DRAFT),
        )
        return _proposal(row) if row else None

    def latest_for(self, conversation_id: str) -> ProjectProposal | None:
        row = self._db.read_one(
            "SELECT * FROM app_proposals WHERE conversation_id = ? ORDER BY updated_at DESC LIMIT 1",
            (conversation_id,),
        )
        return _proposal(row) if row else None

    def list_awaiting(self) -> list[ProjectProposal]:
        return [_proposal(row) for row in self._db.read(
            "SELECT * FROM app_proposals WHERE status IN (?, ?) ORDER BY updated_at DESC",
            (AWAITING, DRAFT))]

    def latest_for_project(self, project_id: str) -> ProjectProposal | None:
        if not project_id:
            return None
        row = self._db.read_one(
            "SELECT * FROM app_proposals WHERE project_id = ? ORDER BY updated_at DESC LIMIT 1",
            (project_id,),
        )
        return _proposal(row) if row else None

    def record(self, *, conversation_id: str, session_id: str, title: str, summary: str,
               direction: str, members: tuple[ProposedMember, ...], approach: tuple[str, ...],
               status: str = AWAITING, parent_id: str = "", route_snapshot: dict | None = None,
               quiet_until_turn: int = 0, brief: str = "", creative: dict | None = None) -> ProjectProposal:
        now = time.time()
        record = ProjectProposal(
            id=new_id("proposal"), conversation_id=conversation_id, session_id=session_id,
            title=title, summary=summary, direction=direction, members=members, approach=approach,
            status=status, parent_id=parent_id, route_snapshot=dict(route_snapshot or {}),
            quiet_until_turn=quiet_until_turn, created_at=now, updated_at=now,
            brief=brief, creative=dict(creative or {}),
        )
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_proposals (id, conversation_id, session_id, title, summary, direction, members_json, "
                "approach_json, status, parent_id, project_id, route_snapshot_json, quiet_until_turn, created_at, "
                "updated_at, brief, creative_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record.id, conversation_id, session_id, title, summary, direction,
                 json.dumps([m.as_dict() for m in members]), json.dumps(list(approach)),
                 status, parent_id, "", json.dumps(record.route_snapshot),
                 quiet_until_turn, now, now, brief, json.dumps(record.creative)),
            )
        return record

    def update_creative(self, proposal_id: str, creative: dict) -> ProjectProposal:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_proposals SET creative_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(creative), time.time(), proposal_id))
        return self.get(proposal_id)

    def history(self, conversation_id: str) -> list[ProjectProposal]:
        return [_proposal(row) for row in self._db.read(
            "SELECT * FROM app_proposals WHERE conversation_id = ? ORDER BY created_at", (conversation_id,))]

    # ── crystallization runs ─────────────────────────────────────────────────
    def start_run(self, *, conversation_id: str, session_id: str, mode: str, direction: str = "",
                  parent_proposal_id: str = "") -> dict:
        now = time.time()
        run_id = new_id("crystallization")
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_crystallizations (id, conversation_id, session_id, mode, direction, "
                "parent_proposal_id, status, stage, started_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, conversation_id, session_id, mode, direction, parent_proposal_id, RUNNING, "reading",
                 now, now))
        return self.run(run_id)

    def update_run(self, run_id: str, **fields) -> dict:
        allowed = {"status", "stage", "detail", "error", "proposal_id", "finished_at"}
        sets, values = [], []
        for key, value in fields.items():
            if key == "progress":
                sets.append("progress_json = ?")
                values.append(json.dumps(value))
            elif key in allowed:
                sets.append(f"{key} = ?")
                values.append(value)
        sets.append("updated_at = ?")
        values.append(time.time())
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE app_crystallizations SET {', '.join(sets)} WHERE id = ?", (*values, run_id))
        return self.run(run_id)

    def run(self, run_id: str) -> dict:
        row = self._db.read_one("SELECT * FROM app_crystallizations WHERE id = ?", (run_id,))
        if row is None:
            raise LookupError(run_id)
        return _run(row)

    def latest_run(self, conversation_id: str) -> dict | None:
        row = self._db.read_one("SELECT * FROM app_crystallizations WHERE conversation_id = ? "
                                "ORDER BY started_at DESC LIMIT 1", (conversation_id,))
        return _run(row) if row else None

    def running_runs(self) -> list[dict]:
        return [_run(row) for row in self._db.read("SELECT * FROM app_crystallizations WHERE status = ?", (RUNNING,))]

    def update_content(self, proposal_id: str, *, title: str, summary: str, direction: str,
                       members: tuple[ProposedMember, ...], approach: tuple[str, ...],
                       route_snapshot: dict | None = None) -> ProjectProposal:
        with self._db.transaction() as conn:
            snapshot = json.dumps(route_snapshot) if route_snapshot else None
            if snapshot is None:
                conn.execute(
                    "UPDATE app_proposals SET title = ?, summary = ?, direction = ?, members_json = ?, "
                    "approach_json = ?, updated_at = ? WHERE id = ?",
                    (title, summary, direction, json.dumps([m.as_dict() for m in members]),
                     json.dumps(list(approach)), time.time(), proposal_id),
                )
            else:
                conn.execute(
                    "UPDATE app_proposals SET title = ?, summary = ?, direction = ?, members_json = ?, "
                    "approach_json = ?, route_snapshot_json = ?, updated_at = ? WHERE id = ?",
                    (title, summary, direction, json.dumps([m.as_dict() for m in members]),
                     json.dumps(list(approach)), snapshot, time.time(), proposal_id),
                )
        return self.get(proposal_id)

    def set_status(self, proposal_id: str, status: str, *, project_id: str = "",
                   quiet_until_turn: int | None = None) -> ProjectProposal:
        with self._db.transaction() as conn:
            if quiet_until_turn is None:
                conn.execute(
                    "UPDATE app_proposals SET status = ?, project_id = CASE WHEN ? = '' THEN project_id ELSE ? END, "
                    "updated_at = ? WHERE id = ?",
                    (status, project_id, project_id, time.time(), proposal_id),
                )
            else:
                conn.execute(
                    "UPDATE app_proposals SET status = ?, project_id = CASE WHEN ? = '' THEN project_id ELSE ? END, "
                    "quiet_until_turn = ?, updated_at = ? WHERE id = ?",
                    (status, project_id, project_id, quiet_until_turn, time.time(), proposal_id),
                )
        return self.get(proposal_id)


def extract_json_object(text: str) -> dict | None:
    """Pull a JSON object out of model text. Prose around it is ignored. Never raises."""
    if not text or not str(text).strip():
        return None
    stripped = str(text).strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[-1]
        if stripped.endswith("```"):
            stripped = stripped[: stripped.rfind("```")]
        stripped = stripped.strip()
        if stripped.lower().startswith("json"):
            stripped = stripped[4:].strip()
    start = stripped.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    escape = False
    for index, char in enumerate(stripped[start:], start):
        if in_str:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_str = False
            continue
        if char == '"':
            in_str = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(stripped[start:index + 1])
                except ValueError:
                    return None
                return parsed if isinstance(parsed, dict) else None
    return None


def parse_readiness(text: str) -> tuple[bool, dict | None]:
    """Return (ready, payload). Malformed output is not ready, never a crash."""
    data = extract_json_object(text)
    if not data:
        raise ProposalInvalid("structured output was not a JSON object")
    ready = _as_bool(data.get("ready"))
    if not ready:
        return False, None
    proposal = data.get("proposal")
    if not isinstance(proposal, dict):
        raise ProposalInvalid("ready without a proposal object")
    return True, validate_proposal_payload(proposal)


def parse_proposal_update(text: str) -> dict | None:
    data = extract_json_object(text)
    if not data:
        raise ProposalInvalid("structured output was not a JSON object")
    if _as_bool(data.get("changed")) is False and "proposal" not in data:
        return None
    proposal = data.get("proposal") if isinstance(data.get("proposal"), dict) else data
    if not isinstance(proposal, dict) or not proposal.get("title"):
        return None
    return validate_proposal_payload(proposal)


def _research_card(creative: dict) -> dict:
    """What the card says about how the proposal was researched. Never a route, model or tool name."""
    references = creative.get("references") or []
    research = creative.get("research") or {}
    return {
        "queries": list(creative.get("queries") or []),
        "looked_at": int(creative.get("looked_at", 0) or 0),
        "references": len(references),
        "primes": sum(1 for r in references if r.get("prime")),
        "web_notes": research.get("notes", ""),
        "web_sources": list(research.get("sources") or []),
        "note": creative.get("research_note", ""),
    }


def _run(row) -> dict:
    return {"id": row["id"], "conversation_id": row["conversation_id"], "session_id": row["session_id"],
            "mode": row["mode"], "direction": row["direction"], "parent_proposal_id": row["parent_proposal_id"],
            "proposal_id": row["proposal_id"], "status": row["status"], "stage": row["stage"],
            "detail": row["detail"], "error": row["error"], "progress": json.loads(row["progress_json"] or "{}"),
            "started_at": row["started_at"], "updated_at": row["updated_at"], "finished_at": row["finished_at"]}


def validate_proposal_payload(payload: dict) -> dict:
    title = _clean(payload.get("title"), 80)
    summary = _clean(payload.get("summary") or payload.get("objective"), 400)
    direction = _clean(payload.get("direction") or payload.get("intent") or summary, 400)
    if not title or not summary:
        raise ProposalInvalid("proposal is missing a title or summary")
    raw_members = payload.get("members") or payload.get("collective") or []
    if not isinstance(raw_members, list):
        raise ProposalInvalid("members must be a list")
    members = []
    seen = set()
    for item in raw_members:
        if not isinstance(item, dict):
            continue
        member = ProposedMember(
            name=_clean(item.get("name"), 40),
            role=_clean(item.get("role"), 60),
            personality=_clean(item.get("personality") or item.get("working_style"), 240),
            rationale=_clean(item.get("rationale") or item.get("reason") or item.get("why"), 400),
            specialty=_clean(item.get("specialty"), 300), philosophy=_clean(item.get("philosophy"), 400),
            voice=_clean(item.get("voice"), 240), tension=_clean(item.get("tension"), 600),
        )
        if not member.name or not member.role:
            continue
        key = member.name.casefold()
        if key in seen:
            continue
        seen.add(key)
        members.append(member)
        if len(members) == 4:
            break
    if len(members) < 2:
        raise ProposalInvalid("a Collective needs at least two members")
    raw_approach = payload.get("approach") or payload.get("first_move") or payload.get("steps") or []
    if isinstance(raw_approach, str):
        raw_approach = [part.strip() for part in raw_approach.split("\n") if part.strip()]
    if not isinstance(raw_approach, list):
        raise ProposalInvalid("approach must be a list")
    approach = tuple(_clean(step, 240) for step in raw_approach if _clean(step, 240))[:6]
    if not approach:
        raise ProposalInvalid("proposal is missing a first approach")
    return {
        "title": title,
        "summary": summary,
        "direction": direction,
        "members": tuple(members),
        "approach": approach,
    }


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "ready", "1"}
    return bool(value)


def _clean(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit].strip()


def _proposal(row) -> ProjectProposal:
    members = tuple(ProposedMember(
        name=str(item.get("name") or ""), role=str(item.get("role") or ""),
        personality=str(item.get("personality") or ""), rationale=str(item.get("rationale") or ""),
        specialty=str(item.get("specialty") or ""), philosophy=str(item.get("philosophy") or ""),
        voice=str(item.get("voice") or ""), tension=str(item.get("tension") or ""),
    ) for item in json.loads(row["members_json"]))
    keys = row.keys()
    return ProjectProposal(
        id=row["id"], conversation_id=row["conversation_id"], session_id=row["session_id"],
        title=row["title"], summary=row["summary"], direction=row["direction"],
        members=members, approach=tuple(json.loads(row["approach_json"])),
        status=row["status"], parent_id=row["parent_id"], project_id=row["project_id"],
        route_snapshot=json.loads(row["route_snapshot_json"] or "{}"),
        quiet_until_turn=int(row["quiet_until_turn"] or 0),
        created_at=row["created_at"], updated_at=row["updated_at"],
        brief=row["brief"] if "brief" in keys else "",
        creative=json.loads(row["creative_json"] or "{}") if "creative_json" in keys else {},
    )
