"""Executions: Verdell's record of a member working on an objective.

    Project ──< ExecutionRecord ──< Segment ── runtime session id

An execution is durable work (who, what, under which policy). A *segment* is one continuous
runtime run inside it, with the route that voiced it. Resuming after an interrupt opens a new
segment on the same runtime session, possibly on a different route: the member and the work
continue, the model may change.

Directions are human (or system) input to a running or paused execution. They are split by plane,
as the frozen Verdell learned (invariant I5): *control* directions (interrupt) are actions the
runtime undergoes; *data* directions (steer, resume message) are text the member reads. Authorship
is recorded here, by Verdell, for every direction.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from enum import StrEnum

from .ids import new_id
from .storage import Database


class ExecutionState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"


class DirectionKind(StrEnum):
    STEER = "steer"  # data plane: delivered at the next tool boundary without stopping the run
    INTERRUPT = "interrupt"  # control plane: stop the run
    RESUME = "resume"  # data plane: the message that restarts a paused execution


class DirectionStatus(StrEnum):
    PENDING = "pending"  # recorded, not yet handed to the runtime
    APPLIED = "applied"  # accepted by the runtime
    DELIVERED = "delivered"  # observed taking effect (in the transcript, or the run stopped)
    FAILED = "failed"


PLANE = {DirectionKind.STEER: "data", DirectionKind.RESUME: "data", DirectionKind.INTERRUPT: "control"}


@dataclass(frozen=True, slots=True)
class Author:
    kind: str  # "human" | "member" | "system"
    id: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.id}"

    @classmethod
    def parse(cls, text: str) -> "Author":
        kind, _, ident = text.partition(":")
        if kind not in ("human", "member", "system") or not ident:
            raise ValueError(f"author must look like human:<id>, member:<id> or system:<id>, got {text!r}")
        return cls(kind, ident)


class WorkKind(StrEnum):
    """What an execution is *for*. Verdell meaning; the runtime never sees it."""

    OBJECTIVE = "objective"        # legacy contract objective (proof, member collaboration)
    CONVERSATION = "conversation"  # Verdell front-door turn(s)
    MEMBER_CHAT = "member_chat"    # Chris talking directly to a Collective member
    PIECE = "piece"                # a Workshop work piece
    TASK = "task"                  # background work Chris (or Verdell) started
    SCHEDULED = "scheduled"        # a run fired by a schedule
    STRUCTURED = "structured"      # one-shot structured completion (proposal, planning)
    COUNCIL = "council"            # one voice in a Council Chris convened


@dataclass(frozen=True, slots=True)
class ExecutionRecord:
    id: str
    project_id: str
    member_id: str
    objective_id: str
    handoff_id: str
    tool_policy: dict
    workspace: str
    hermes_session_id: str
    state: ExecutionState
    created_at: float
    updated_at: float
    summary: str
    kind: str = WorkKind.OBJECTIVE.value
    title: str = ""
    piece_id: str = ""
    schedule_id: str = ""
    conversation_id: str = ""
    attempts: int = 0
    owner: str = ""
    instructions: str = ""
    activity: str = ""


@dataclass(frozen=True, slots=True)
class Direction:
    id: str
    execution_id: str
    plane: str
    kind: DirectionKind
    author: Author
    text: str
    status: DirectionStatus
    segment_seq: int
    created_at: float
    applied_at: float
    delivered_at: float
    evidence: str


_SCHEMA_VERSION = 3
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS exec_executions (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          objective_id TEXT NOT NULL,
          handoff_id TEXT NOT NULL,
          tool_policy_json TEXT NOT NULL,
          workspace TEXT NOT NULL,
          hermes_session_id TEXT NOT NULL UNIQUE,
          state TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL,
          summary TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS exec_executions_project_idx ON exec_executions(project_id, created_at);
        CREATE TABLE IF NOT EXISTS exec_segments (
          execution_id TEXT NOT NULL REFERENCES exec_executions(id),
          seq INTEGER NOT NULL,
          hermes_session_id TEXT NOT NULL,
          route_json TEXT NOT NULL,
          started_at REAL NOT NULL,
          ended_at REAL NOT NULL,
          end_reason TEXT NOT NULL,
          PRIMARY KEY (execution_id, seq)
        );
        CREATE TABLE IF NOT EXISTS exec_directions (
          id TEXT PRIMARY KEY,
          execution_id TEXT NOT NULL REFERENCES exec_executions(id),
          plane TEXT NOT NULL,
          kind TEXT NOT NULL,
          author_kind TEXT NOT NULL,
          author_id TEXT NOT NULL,
          text TEXT NOT NULL,
          status TEXT NOT NULL,
          segment_seq INTEGER NOT NULL,
          created_at REAL NOT NULL,
          applied_at REAL NOT NULL,
          delivered_at REAL NOT NULL,
          evidence TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS exec_tool_events (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          execution_id TEXT NOT NULL REFERENCES exec_executions(id),
          segment_seq INTEGER NOT NULL,
          phase TEXT NOT NULL,
          tool_call_id TEXT NOT NULL,
          executed_tool TEXT NOT NULL,
          args_json TEXT NOT NULL,
          at REAL NOT NULL
        )
    """),
    (2, """
        ALTER TABLE exec_segments ADD COLUMN actual_provider TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_segments ADD COLUMN actual_model TEXT NOT NULL DEFAULT ''
    """),
    (3, """
        ALTER TABLE exec_executions ADD COLUMN kind TEXT NOT NULL DEFAULT 'objective';
        ALTER TABLE exec_executions ADD COLUMN title TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN piece_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN schedule_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN conversation_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE exec_executions ADD COLUMN owner TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN instructions TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_executions ADD COLUMN activity TEXT NOT NULL DEFAULT '';
        ALTER TABLE exec_segments ADD COLUMN usage_json TEXT NOT NULL DEFAULT '{}';
        CREATE INDEX IF NOT EXISTS exec_executions_state_idx ON exec_executions(state, updated_at);
        CREATE INDEX IF NOT EXISTS exec_executions_piece_idx ON exec_executions(piece_id, created_at)
    """),
)


class ExecutionStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("executions", _SCHEMA_VERSION, _MIGRATIONS)

    # ── executions ───────────────────────────────────────────────────────────
    def create(self, *, project_id: str, member_id: str, objective_id: str, handoff_id: str, tool_policy: dict,
               workspace: str, kind: str = WorkKind.OBJECTIVE.value, title: str = "", piece_id: str = "",
               schedule_id: str = "", conversation_id: str = "", instructions: str = "") -> ExecutionRecord:
        now = time.time()
        record_id, session_id = new_id("execution"), new_id("session")
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO exec_executions(id, project_id, member_id, objective_id, handoff_id, tool_policy_json,"
                " workspace, hermes_session_id, state, created_at, updated_at, summary, kind, title, piece_id,"
                " schedule_id, conversation_id, instructions) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record_id, project_id, member_id, objective_id, handoff_id, json.dumps(tool_policy),
                 workspace, session_id, ExecutionState.PENDING.value, now, now, "", str(kind), title[:200],
                 piece_id, schedule_id, conversation_id, instructions))
        return self.get(record_id)

    def get(self, execution_id: str) -> ExecutionRecord:
        row = self._db.read_one("SELECT * FROM exec_executions WHERE id = ?", (execution_id,))
        if row is None:
            raise LookupError(execution_id)
        return _record(row)

    def list_project(self, project_id: str, state: ExecutionState | None = None) -> list[ExecutionRecord]:
        sql, params = "SELECT * FROM exec_executions WHERE project_id = ?", [project_id]
        if state is not None:
            sql, params = sql + " AND state = ?", params + [state.value]
        return [_record(r) for r in self._db.read(sql + " ORDER BY created_at", params)]

    def list_state(self, state: ExecutionState) -> list[ExecutionRecord]:
        return [_record(r) for r in self._db.read(
            "SELECT * FROM exec_executions WHERE state = ? ORDER BY created_at", (state.value,))]

    def list_recent(self, *, kinds: tuple[str, ...], limit: int = 50) -> list[ExecutionRecord]:
        marks = ",".join("?" for _ in kinds)
        return [_record(r) for r in self._db.read(
            f"SELECT * FROM exec_executions WHERE kind IN ({marks}) ORDER BY updated_at DESC LIMIT ?",
            (*kinds, limit))]

    def for_piece(self, piece_id: str) -> list[ExecutionRecord]:
        return [_record(r) for r in self._db.read(
            "SELECT * FROM exec_executions WHERE piece_id = ? ORDER BY created_at", (piece_id,))]

    def for_schedule(self, schedule_id: str, limit: int = 20) -> list[ExecutionRecord]:
        return [_record(r) for r in self._db.read(
            "SELECT * FROM exec_executions WHERE schedule_id = ? ORDER BY created_at DESC LIMIT ?",
            (schedule_id, limit))]

    def by_session(self, hermes_session_id: str) -> ExecutionRecord | None:
        row = self._db.read_one("SELECT * FROM exec_executions WHERE hermes_session_id = ?", (hermes_session_id,))
        return _record(row) if row else None

    def update_fields(self, execution_id: str, **fields) -> None:
        allowed = {"title", "attempts", "owner", "activity", "instructions", "conversation_id", "piece_id",
                   "schedule_id", "kind", "project_id"}
        items = [(key, value) for key, value in fields.items() if key in allowed]
        if not items:
            return
        sets = ", ".join(f"{key} = ?" for key, _ in items)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE exec_executions SET {sets}, updated_at = ? WHERE id = ?",
                         (*[value for _, value in items], time.time(), execution_id))

    def set_activity(self, execution_id: str, activity: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_executions SET activity = ? WHERE id = ?", (activity[:240], execution_id))

    def set_segment_usage(self, execution_id: str, seq: int, usage: dict) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_segments SET usage_json = ? WHERE execution_id = ? AND seq = ?",
                         (json.dumps(usage or {}, default=str), execution_id, seq))

    def spend_since(self, since: float) -> float:
        """Known-priced spend of every segment started after *since*. Unpriced usage counts as 0."""
        total = 0.0
        for row in self._db.read("SELECT usage_json FROM exec_segments WHERE started_at >= ?", (since,)):
            try:
                cost = json.loads(row["usage_json"] or "{}").get("estimated_cost_usd")
                total += float(cost or 0)
            except (TypeError, ValueError):
                continue
        return total

    def structured_usage(self, scope_prefix: str, limit: int = 200) -> list[dict]:
        """Tokens, cost and duration of recent one-shot structured calls whose scope key starts ``scope_prefix``.

        Usage budgets compare against these measurements instead of a guess.
        """
        rows = self._db.read(
            "SELECT s.usage_json AS usage_json, s.started_at AS started, s.ended_at AS ended FROM exec_segments s "
            "JOIN exec_executions e ON e.id = s.execution_id WHERE e.project_id LIKE ? AND e.kind = ? "
            "AND s.ended_at > 0 ORDER BY s.started_at DESC LIMIT ?",
            (f"eval:{scope_prefix}%", WorkKind.STRUCTURED.value, limit))
        out = []
        for row in rows:
            try:
                usage = json.loads(row["usage_json"] or "{}")
            except ValueError:
                usage = {}
            tokens = int(usage.get("total_tokens") or (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0))
            out.append({"tokens": tokens, "cost_usd": float(usage.get("estimated_cost_usd") or 0.0),
                        "latency_ms": int(max(0.0, row["ended"] - row["started"]) * 1000)})
        return out

    def bind_project(self, execution_id: str, project_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_executions SET project_id = ?, updated_at = ? WHERE id = ?",
                         (project_id, time.time(), execution_id))

    def set_state(self, execution_id: str, state: ExecutionState, summary: str | None = None) -> None:
        with self._db.transaction() as conn:
            if summary is None:
                conn.execute("UPDATE exec_executions SET state = ?, updated_at = ? WHERE id = ?",
                             (state.value, time.time(), execution_id))
            else:
                conn.execute("UPDATE exec_executions SET state = ?, summary = ?, updated_at = ? WHERE id = ?",
                             (state.value, summary, time.time(), execution_id))

    # ── segments ─────────────────────────────────────────────────────────────
    def open_segment(self, execution_id: str, route_snapshot: dict) -> int:
        record = self.get(execution_id)
        with self._db.transaction() as conn:
            row = conn.execute("SELECT COALESCE(MAX(seq), 0) AS n FROM exec_segments WHERE execution_id = ?",
                               (execution_id,)).fetchone()
            seq = row["n"] + 1
            conn.execute(
                "INSERT INTO exec_segments(execution_id, seq, hermes_session_id, route_json, started_at, ended_at,"
                " end_reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (execution_id, seq, record.hermes_session_id, json.dumps(route_snapshot), time.time(), 0.0, ""))
        return seq

    def set_segment_actual(self, execution_id: str, seq: int, *, provider: str = "", model: str = "") -> None:
        """Record what the runtime actually ran. Empty values mean unknown; they do not copy the request."""
        if not provider and not model:
            return
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_segments SET actual_provider = CASE WHEN ? = '' THEN actual_provider ELSE ? END,"
                         " actual_model = CASE WHEN ? = '' THEN actual_model ELSE ? END"
                         " WHERE execution_id = ? AND seq = ?",
                         (provider, provider, model, model, execution_id, seq))

    def close_segment(self, execution_id: str, seq: int, end_reason: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_segments SET ended_at = ?, end_reason = ? WHERE execution_id = ? AND seq = ?",
                         (time.time(), end_reason, execution_id, seq))

    def segments(self, execution_id: str) -> list[dict]:
        rows = self._db.read("SELECT * FROM exec_segments WHERE execution_id = ? ORDER BY seq", (execution_id,))
        return [{**dict(r), "route": json.loads(r["route_json"])} for r in rows]

    def last_actual(self, *, member_id: str = "", project_id: str = "",
                    requested_provider: str = "", requested_model: str = "") -> dict | None:
        """Latest observed runtime identity for this member/project. Empty actuals are skipped.

        When *requested_provider*/*requested_model* are given, only a segment that asked for that
        route counts — a previous backend's actual must not be shown after the user switched.
        """
        sql = ("SELECT s.actual_provider, s.actual_model, s.route_json FROM exec_segments s "
               "JOIN exec_executions e ON e.id = s.execution_id WHERE s.actual_model != ''")
        params: list = []
        if member_id:
            sql += " AND e.member_id = ?"
            params.append(member_id)
        if project_id:
            sql += " AND e.project_id = ?"
            params.append(project_id)
        sql += " ORDER BY s.started_at DESC LIMIT 20"
        for row in self._db.read(sql, params):
            route = json.loads(row["route_json"] or "{}")
            if requested_model and route.get("model") != requested_model:
                continue
            return {"actual_provider": row["actual_provider"], "actual_model": row["actual_model"]}
        return None

    # ── directions ───────────────────────────────────────────────────────────
    def add_direction(self, execution_id: str, kind: DirectionKind, author: Author, text: str) -> Direction:
        direction_id = new_id("direction")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO exec_directions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (direction_id, execution_id, PLANE[kind], kind.value, author.kind, author.id, text,
                          DirectionStatus.PENDING.value, 0, time.time(), 0.0, 0.0, ""))
        return self.direction(direction_id)

    def direction(self, direction_id: str) -> Direction:
        row = self._db.read_one("SELECT * FROM exec_directions WHERE id = ?", (direction_id,))
        if row is None:
            raise LookupError(direction_id)
        return _direction(row)

    def directions(self, execution_id: str, *, status: DirectionStatus | None = None,
                   kind: DirectionKind | None = None) -> list[Direction]:
        sql, params = "SELECT * FROM exec_directions WHERE execution_id = ?", [execution_id]
        if status is not None:
            sql, params = sql + " AND status = ?", params + [status.value]
        if kind is not None:
            sql, params = sql + " AND kind = ?", params + [kind.value]
        return [_direction(r) for r in self._db.read(sql + " ORDER BY created_at", params)]

    def mark_direction(self, direction_id: str, status: DirectionStatus, *, segment_seq: int | None = None,
                       evidence: str = "") -> None:
        column = {DirectionStatus.APPLIED: "applied_at", DirectionStatus.DELIVERED: "delivered_at"}.get(status)
        with self._db.transaction() as conn:
            conn.execute("UPDATE exec_directions SET status = ?, evidence = CASE WHEN ? = '' THEN evidence ELSE ? END"
                         " WHERE id = ?", (status.value, evidence, evidence, direction_id))
            if column:
                conn.execute(f"UPDATE exec_directions SET {column} = ? WHERE id = ?", (time.time(), direction_id))
            if segment_seq is not None:
                conn.execute("UPDATE exec_directions SET segment_seq = ? WHERE id = ?", (segment_seq, direction_id))

    # ── executed tools ───────────────────────────────────────────────────────
    def record_tool_event(self, execution_id: str, segment_seq: int, phase: str, tool_call_id: str,
                          executed_tool: str, args: dict | None) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO exec_tool_events(execution_id, segment_seq, phase, tool_call_id, executed_tool,"
                         " args_json, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (execution_id, segment_seq, phase, tool_call_id or "", executed_tool,
                          _args_json(args), time.time()))

    def last_tool_use(self, prefix: str) -> float:
        """When any execution last used a tool whose name starts with ``prefix``; 0 when none has."""
        row = self._db.read_one("SELECT MAX(at) AS at FROM exec_tool_events WHERE executed_tool LIKE ? ESCAPE '!'",
                                (prefix.replace("!", "!!").replace("_", "!_").replace("%", "!%") + "%",))
        return float((row and row["at"]) or 0.0)

    def tool_events(self, execution_id: str) -> list[dict]:
        rows = self._db.read("SELECT * FROM exec_tool_events WHERE execution_id = ? ORDER BY seq", (execution_id,))
        return [{**dict(r), "args": _parse_args(r["args_json"])} for r in rows]


def _args_json(args: dict | None) -> str:
    clipped = {}
    for key, value in (args or {}).items():
        if isinstance(value, str) and len(value) > 400:
            clipped[key] = value[:200] + f"... <{len(value)} chars>"
        else:
            clipped[key] = value
    return json.dumps(clipped, default=str)[:4000]


def _parse_args(raw: str) -> dict:
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"raw": parsed}
    except ValueError:
        return {}


def _record(row) -> ExecutionRecord:
    keys = row.keys()

    def opt(name, default=""):
        return row[name] if name in keys and row[name] is not None else default

    return ExecutionRecord(id=row["id"], project_id=row["project_id"], member_id=row["member_id"],
                           objective_id=row["objective_id"], handoff_id=row["handoff_id"],
                           tool_policy=json.loads(row["tool_policy_json"]), workspace=row["workspace"],
                           hermes_session_id=row["hermes_session_id"], state=ExecutionState(row["state"]),
                           created_at=row["created_at"], updated_at=row["updated_at"], summary=row["summary"],
                           kind=opt("kind", WorkKind.OBJECTIVE.value), title=opt("title"), piece_id=opt("piece_id"),
                           schedule_id=opt("schedule_id"), conversation_id=opt("conversation_id"),
                           attempts=int(opt("attempts", 0) or 0), owner=opt("owner"),
                           instructions=opt("instructions"), activity=opt("activity"))


def _direction(row) -> Direction:
    return Direction(id=row["id"], execution_id=row["execution_id"], plane=row["plane"], kind=DirectionKind(row["kind"]),
                     author=Author(row["author_kind"], row["author_id"]), text=row["text"],
                     status=DirectionStatus(row["status"]), segment_seq=row["segment_seq"],
                     created_at=row["created_at"], applied_at=row["applied_at"], delivered_at=row["delivered_at"],
                     evidence=row["evidence"])
