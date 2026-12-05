"""LAB's own records: which projects have a LAB folder, and the turns worked in it.

A LAB project is an ordinary Verdell project (``proj_projects``) with a folder Chris already works in attached. What
the project knows, its sessions and their archive belong to the universal Project Brain (:mod:`verdell.brain`), not
to LAB. Conversations stay in ``app_conversations``.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from ..history import events as history
from ..ids import new_id
from ..storage import Database

#: Where a turn worked: the real folder, or an isolated copy that is still open, kept or set aside.
COPY_OPEN, COPY_KEPT, COPY_DISCARDED = "open", "kept", "discarded"

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS proj_lab (
          project_id TEXT PRIMARY KEY REFERENCES proj_projects(id),
          folder TEXT NOT NULL,
          stack_json TEXT NOT NULL,
          proof_json TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS proj_lab_turns (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          conversation_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          mode TEXT NOT NULL,
          text TEXT NOT NULL,
          shaped_by TEXT NOT NULL,
          proposal_json TEXT NOT NULL,
          checkpoint TEXT NOT NULL,
          state TEXT NOT NULL,
          changes_json TEXT NOT NULL,
          proof_json TEXT NOT NULL,
          context_json TEXT NOT NULL,
          copy_path TEXT NOT NULL,
          copy_state TEXT NOT NULL,
          parent_id TEXT NOT NULL,
          evidence_json TEXT NOT NULL,
          choice_json TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_lab_turns_project_idx ON proj_lab_turns(project_id, created_at)
    """),
    (2, """
        CREATE TABLE IF NOT EXISTS proj_lab_agents (
          id TEXT PRIMARY KEY,
          turn_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          role TEXT NOT NULL,
          label TEXT NOT NULL,
          choice_json TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          copy_path TEXT NOT NULL,
          checkpoint TEXT NOT NULL,
          state TEXT NOT NULL,
          report TEXT NOT NULL,
          outcome_json TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS proj_lab_agents_turn_idx ON proj_lab_agents(turn_id, created_at)
    """),
)

#: Agent Room roles. The lead is the turn itself; these are the agents working beside it.
REVIEWER, INVESTIGATOR, CONTENDER = "reviewer", "investigator", "contender"
#: A Collective member working a direction out (or looking at a result), and the coding agent answering them.
DESIGNER, IMPLEMENTER = "designer", "implementer"


@dataclass(frozen=True, slots=True)
class LabProject:
    project_id: str
    folder: str
    stack: dict
    proof: tuple[dict, ...]
    created_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class Turn:
    id: str
    project_id: str
    conversation_id: str
    execution_id: str
    mode: str
    text: str
    shaped_by: str
    proposal: dict
    checkpoint: str
    state: str
    changes: dict
    proof: dict
    context: dict
    #: An isolated copy this turn worked in (Try It), and whether it is still open, kept or set aside.
    copy_path: str
    copy_state: str
    #: The turn this one continues (more work in an open experiment, or evidence for earlier work).
    parent_id: str
    #: What Show Me produced: {"verdict", "artifacts": [ids], "notes"}.
    evidence: dict
    #: Who was asked to do the work when Chris chose: {"account", "model", "label", "asked_for", "note"}.
    choice: dict
    created_at: float
    updated_at: float

    def as_product(self) -> dict:
        changes = {k: v for k, v in self.changes.items() if k not in ("diff", "tree", "after_tree")}
        return {"id": self.id, "mode": self.mode, "text": self.text, "shaped_by": self.shaped_by,
                "proposal": self.proposal or None, "checkpoint": bool(self.checkpoint), "state": self.state,
                "changes": changes, "proof": self.proof, "context": self.context,
                "experiment": self.copy_state or None, "parent_id": self.parent_id, "evidence": self.evidence or None,
                "choice": self.choice or None, "created_at": self.created_at, "updated_at": self.updated_at}


class LabStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("lab", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    # ── projects ─────────────────────────────────────────────────────────────
    def add_project(self, project_id: str, *, folder: str, stack: dict, proof: list[dict]) -> LabProject:
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_lab VALUES (?, ?, ?, ?, ?, ?)",
                         (project_id, folder, json.dumps(stack), json.dumps(proof), now, now))
        return self.project(project_id)

    def project(self, project_id: str) -> LabProject:
        row = self._db.read_one("SELECT * FROM proj_lab WHERE project_id = ?", (project_id,))
        if row is None:
            raise LookupError(project_id)
        return LabProject(row["project_id"], row["folder"], json.loads(row["stack_json"]),
                          tuple(json.loads(row["proof_json"])), row["created_at"], row["updated_at"])

    def is_lab(self, project_id: str) -> bool:
        return bool(project_id) and self._db.read_one(
            "SELECT 1 FROM proj_lab WHERE project_id = ?", (project_id,)) is not None

    def lab_ids(self) -> set[str]:
        return {row["project_id"] for row in self._db.read("SELECT project_id FROM proj_lab")}

    def for_folder(self, folder: str) -> LabProject | None:
        row = self._db.read_one("SELECT project_id FROM proj_lab WHERE folder = ?", (folder,))
        return self.project(row["project_id"]) if row else None

    def set_proof(self, project_id: str, proof: list[dict]) -> LabProject:
        with self._db.transaction() as conn:
            conn.execute("UPDATE proj_lab SET proof_json = ?, updated_at = ? WHERE project_id = ?",
                         (json.dumps(proof), time.time(), project_id))
        return self.project(project_id)

    # ── turns ────────────────────────────────────────────────────────────────
    def add_turn(self, *, project_id: str, conversation_id: str, mode: str, text: str, shaped_by: str,
                 proposal: dict | None = None, context: dict | None = None, state: str = "working",
                 parent_id: str = "", choice: dict | None = None) -> Turn:
        now = time.time()
        turn_id = new_id("lab_turn")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_lab_turns VALUES (?, ?, ?, '', ?, ?, ?, ?, '', ?, '{}', '{}', ?, '', '', ?, "
                         "'{}', ?, ?, ?)",
                         (turn_id, project_id, conversation_id, mode, text, shaped_by, json.dumps(proposal or {}),
                          state, json.dumps(context or {}), parent_id, json.dumps(choice or {}), now, now))
            _requested(conn, turn_id=turn_id, project_id=project_id, conversation_id=conversation_id, mode=mode,
                       text=text, shaped_by=shaped_by, context=context or {}, parent_id=parent_id, at=now)
        return self.turn(turn_id)

    def turn(self, turn_id: str) -> Turn:
        row = self._db.read_one("SELECT * FROM proj_lab_turns WHERE id = ?", (turn_id,))
        if row is None:
            raise LookupError(turn_id)
        return _turn(row)

    def turn_for_execution(self, execution_id: str) -> Turn | None:
        """The newest turn an execution is carrying (a conversation's execution carries many turns, one at a time)."""
        row = self._db.read_one("SELECT * FROM proj_lab_turns WHERE execution_id = ? ORDER BY created_at DESC "
                                "LIMIT 1", (execution_id,))
        return _turn(row) if row else None

    def turns(self, project_id: str, *, conversation_id: str = "", limit: int = 50) -> list[Turn]:
        if conversation_id:
            rows = self._db.read("SELECT * FROM proj_lab_turns WHERE project_id = ? AND conversation_id = ? "
                                 "ORDER BY created_at DESC LIMIT ?", (project_id, conversation_id, limit))
        else:
            rows = self._db.read("SELECT * FROM proj_lab_turns WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                                 (project_id, limit))
        return [_turn(r) for r in reversed(rows)]

    def open_copies(self, project_id: str) -> list[Turn]:
        return [_turn(r) for r in self._db.read(
            "SELECT * FROM proj_lab_turns WHERE project_id = ? AND copy_state = ? ORDER BY created_at",
            (project_id, COPY_OPEN))]

    def update_turn(self, turn_id: str, **fields) -> Turn:
        columns = {"execution_id": "execution_id", "mode": "mode", "state": "state", "checkpoint": "checkpoint",
                   "proposal": "proposal_json", "changes": "changes_json", "proof": "proof_json",
                   "context": "context_json", "text": "text", "copy_path": "copy_path", "copy_state": "copy_state",
                   "evidence": "evidence_json", "choice": "choice_json"}
        sets, values = [], []
        for key, value in fields.items():
            column = columns[key]
            sets.append(f"{column} = ?")
            values.append(json.dumps(value) if column.endswith("_json") else value)
        now = time.time()
        sets.append("updated_at = ?")
        values.append(now)
        with self._db.transaction() as conn:
            before = conn.execute("SELECT * FROM proj_lab_turns WHERE id = ?", (turn_id,)).fetchone()
            conn.execute(f"UPDATE proj_lab_turns SET {', '.join(sets)} WHERE id = ?", (*values, turn_id))
            if before is not None:
                after = conn.execute("SELECT * FROM proj_lab_turns WHERE id = ?", (turn_id,)).fetchone()
                _turn_changed(conn, _turn(before), _turn(after), at=now)
        return self.turn(turn_id)


@dataclass(frozen=True, slots=True)
class Agent:
    """One agent in a turn's Agent Room: who (a model), in which role, where it worked, and what it reported."""

    id: str
    turn_id: str
    project_id: str
    role: str
    label: str
    choice: dict
    execution_id: str
    copy_path: str
    checkpoint: str
    state: str
    report: str
    outcome: dict
    created_at: float
    updated_at: float

    def as_product(self) -> dict:
        return {"id": self.id, "role": self.role, "label": self.label, "state": self.state, "report": self.report,
                "outcome": {k: v for k, v in self.outcome.items() if k != "diff"}, "created_at": self.created_at,
                "updated_at": self.updated_at, "model": self.choice.get("model", ""),
                "account": self.choice.get("account", "")}


class AgentStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, *, turn_id: str, project_id: str, role: str, label: str, choice: dict) -> Agent:
        now = time.time()
        agent_id = new_id("lab_agent")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_lab_agents VALUES (?, ?, ?, ?, ?, ?, '', '', '', 'waiting', '', '{}', ?, ?)",
                         (agent_id, turn_id, project_id, role, label, json.dumps(choice or {}), now, now))
        return self.get(agent_id)

    def get(self, agent_id: str) -> Agent:
        row = self._db.read_one("SELECT * FROM proj_lab_agents WHERE id = ?", (agent_id,))
        if row is None:
            raise LookupError(agent_id)
        return _agent(row)

    def for_turn(self, turn_id: str) -> list[Agent]:
        return [_agent(r) for r in self._db.read("SELECT * FROM proj_lab_agents WHERE turn_id = ? ORDER BY created_at",
                                                 (turn_id,))]

    def for_execution(self, execution_id: str) -> Agent | None:
        row = self._db.read_one("SELECT * FROM proj_lab_agents WHERE execution_id = ? ORDER BY created_at DESC LIMIT 1",
                                (execution_id,))
        return _agent(row) if row else None

    def update(self, agent_id: str, **fields) -> Agent:
        columns = {"execution_id": "execution_id", "copy_path": "copy_path", "checkpoint": "checkpoint",
                   "state": "state", "report": "report", "outcome": "outcome_json", "label": "label"}
        sets, values = [], []
        for key, value in fields.items():
            column = columns[key]
            sets.append(f"{column} = ?")
            values.append(json.dumps(value) if column.endswith("_json") else value)
        now = time.time()
        sets.append("updated_at = ?")
        values.append(now)
        with self._db.transaction() as conn:
            before = conn.execute("SELECT * FROM proj_lab_agents WHERE id = ?", (agent_id,)).fetchone()
            conn.execute(f"UPDATE proj_lab_agents SET {', '.join(sets)} WHERE id = ?", (*values, agent_id))
            report = str(fields.get("report") or "").strip()
            if before is not None and report and report != before["report"]:
                _contributed(conn, _agent(before), report, fields.get("state") or before["state"], at=now)
        return self.get(agent_id)


# ── history: what a turn and the agents in its room did, as events ──────────
_ASKED = {"think": "Asked", "act": "Asked for", "try": "Tried", "propose": "Asked for a plan", "show": "Asked to see"}
#: turn state -> (event kind in the real folder, in an experiment, weight in the real folder, verb)
_STATE_EVENTS = {
    "proven": ("work.proven", "experiment.proven", history.HEADLINE, "Proven"),
    "unproven": ("work.unproven", "experiment.unproven", history.HEADLINE, "Not proven"),
    "changed": ("work.changed", "experiment.changed", history.HEADLINE, "Changed (no proof commands)"),
    "failed": ("work.failed", "experiment.failed", history.ORDINARY, "Failed"),
    "stopped": ("work.stopped", "experiment.stopped", history.DETAIL, "Stopped"),
    "no_changes": ("work.no_changes", "experiment.no_changes", history.DETAIL, "Nothing changed"),
    "answered": ("work.answered", "work.answered", history.DETAIL, "Answered"),
    "changed_while_thinking": ("work.changed_while_thinking", "work.changed_while_thinking", history.ORDINARY,
                               "Files changed while only thinking"),
    "shown": ("work.shown", "work.shown", history.ORDINARY, "Shown"),
    "not_shown": ("work.not_shown", "work.not_shown", history.ORDINARY, "Not shown"),
    "captured": ("work.captured", "work.captured", history.ORDINARY, "Captured"),
    "changed_while_showing": ("work.changed_while_showing", "work.changed_while_showing", history.ORDINARY,
                              "Files changed while showing"),
    "undone": ("change.undone", "change.undone", history.HEADLINE, "Put back"),
    "set_aside": ("experiment.set_aside", "experiment.set_aside", history.HEADLINE, "Experiment set aside"),
    "discarded": ("proposal.set_aside", "proposal.set_aside", history.ORDINARY, "Plan set aside"),
    "proposed": ("proposal.ready", "proposal.ready", history.DETAIL, "Plan ready"),
    "plan_failed": ("proposal.failed", "proposal.failed", history.DETAIL, "Plan failed"),
}


def _subject(turn: "Turn") -> str:
    return (turn.proposal or {}).get("title") or turn.text


def _requested(conn, *, turn_id, project_id, conversation_id, mode, text, shaped_by, context, parent_id, at) -> None:
    quiet = context.get("time_machine")
    specialist = (context.get("specialist") or {}).get("name", "")
    history.append(conn, project_id=project_id, kind="work.requested", ref_kind="turn", ref_id=turn_id, at=at,
                   weight=history.DETAIL if quiet or context.get("in_experiment") else history.ORDINARY,
                   actor="human:chris", system="lab",
                   summary=f"{_ASKED.get(mode, 'Asked')}{' ' + specialist if specialist else ''}: {text}", search=text,
                   refs={"turn_id": turn_id, "mode": mode, "conversation_id": conversation_id,
                         "parent_id": parent_id, "shaped_by": shaped_by})


def _turn_changed(conn, before: "Turn", after: "Turn", *, at: float) -> None:
    files = [f.get("path", "") for f in (after.changes.get("files") or []) if isinstance(f, dict)]
    in_copy = bool(after.copy_path) and after.copy_state != COPY_KEPT and (
        after.copy_state == COPY_OPEN or after.context.get("in_experiment"))
    refs = {"turn_id": after.id, "mode": after.mode, "execution_id": after.execution_id,
            "checkpoint": after.checkpoint, "after_checkpoint": after.changes.get("after_checkpoint"),
            "files": files[:12], "where": "experiment" if in_copy else "folder", "parent_id": after.parent_id,
            "proof": after.proof.get("passed") if after.proof else None, "conversation_id": after.conversation_id,
            "specialist": (after.context.get("specialist") or {}).get("member_id")}
    search = " ".join([_subject(after), after.text, " ".join(files)])
    events = []
    if before.state == "proposed" and after.state in ("working", "planning") and after.mode != "propose":
        events.append(("proposal.approved", history.ORDINARY, "human:chris", f"Plan approved: {_subject(after)}"))
    if after.copy_state == COPY_KEPT and before.copy_state != COPY_KEPT:
        who = after.context.get("kept_label")
        events.append(("experiment.kept", history.HEADLINE, "human:chris",
                       f"Experiment kept{' (' + who + ')' if who else ''}: {_subject(after)}"))
    if before.state == "undone" and after.state not in ("undone",):
        events.append(("change.redone", history.HEADLINE, "human:chris", f"Brought back: {_subject(after)}"))
    elif after.state != before.state and after.state in _STATE_EVENTS:
        real, copy, weight, verb = _STATE_EVENTS[after.state]
        if in_copy and after.state in ("proven", "unproven", "changed"):
            weight = history.ORDINARY
        actor = "human:chris" if after.state in ("undone", "set_aside", "discarded") else "verdell"
        events.append((copy if in_copy else real, weight, actor, f"{verb}: {_subject(after)}"))
    for kind, weight, actor, summary in events:
        extra = {}
        if kind == "change.undone":
            # The folder now is the checkpoint before the turn; the state it replaced was checkpointed for redo.
            extra = {"target": after.checkpoint, "undo_checkpoint": after.changes.get("redo_checkpoint")}
        elif kind == "change.redone":
            extra = {"target": before.changes.get("redo_checkpoint")}
        history.append(conn, project_id=after.project_id, kind=kind, ref_kind="turn", ref_id=after.id, at=at,
                       weight=weight, actor=actor, system="lab", summary=summary, search=search,
                       refs={**refs, **extra})


def _contributed(conn, agent: "Agent", report: str, state: str, *, at: float) -> None:
    who = agent.choice.get("name") or agent.label or agent.choice.get("model", "")
    first = next((line.strip(" #*") for line in report.splitlines() if line.strip(" #*")), "")
    history.append(conn, project_id=agent.project_id, kind="member.contributed", ref_kind="agent", ref_id=agent.id,
                   at=at, actor=agent.choice.get("member_id") or f"model:{agent.choice.get('model', '')}",
                   system="lab", summary=f"{who} ({agent.role}): {first}", search=f"{who} {agent.role} {report[:600]}",
                   refs={"turn_id": agent.turn_id, "role": agent.role, "member": agent.choice.get("member_id"),
                         "name": who, "execution_id": agent.execution_id, "state": state})


def _agent(row) -> Agent:
    return Agent(row["id"], row["turn_id"], row["project_id"], row["role"], row["label"],
                 json.loads(row["choice_json"] or "{}"), row["execution_id"], row["copy_path"], row["checkpoint"],
                 row["state"], row["report"], json.loads(row["outcome_json"] or "{}"), row["created_at"],
                 row["updated_at"])


def _turn(row) -> Turn:
    return Turn(row["id"], row["project_id"], row["conversation_id"], row["execution_id"], row["mode"], row["text"],
                row["shaped_by"], json.loads(row["proposal_json"] or "{}"), row["checkpoint"], row["state"],
                json.loads(row["changes_json"] or "{}"), json.loads(row["proof_json"] or "{}"),
                json.loads(row["context_json"] or "{}"), row["copy_path"], row["copy_state"], row["parent_id"],
                json.loads(row["evidence_json"] or "{}"), json.loads(row["choice_json"] or "{}"),
                row["created_at"], row["updated_at"])
