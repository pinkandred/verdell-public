"""What asks for Chris (NEEDS YOU), what stopped (STOPPED), and what meaningfully finished (RECENT).

Attention items are Verdell decisions, not runtime logs. An item exists only when a person is genuinely
needed (``needs_user``) or when work stopped for a reason nobody is waiting on and it must stay visible.
Transient model errors, retries and ordinary tool failures never become items; the work ladder handles them.

Outcomes are the RECENT feed: finished work, captured artifacts, schedule runs. Not raw events.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from .history import events as history
from .ids import new_id
from .storage import Database

OPEN = "open"
RESOLVED = "resolved"
DISMISSED = "dismissed"

# Kinds a person answers.
APPROVAL = "approval"          # a consequential action an agent wants to take
ACCESS = "access"              # a folder outside the approved workspaces
CREDENTIAL = "credential"      # a provider/integration needs a key or sign-in
DECISION = "decision"          # a creative or product choice
COMPLETION = "completion"      # the objective's work is done; Chris confirms
CANON = "canon"                # a member proposes project truth
START = "start"                # autonomy asks before starting work
BUDGET = "budget"              # daily spend cap reached
# Visible, but not a request.
BLOCKED = "blocked"

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_attention (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL,
          detail TEXT NOT NULL,
          needs_user INTEGER NOT NULL,
          status TEXT NOT NULL,
          dedupe_key TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          piece_id TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          response TEXT NOT NULL,
          created_at REAL NOT NULL,
          resolved_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_attention_open_idx ON app_attention(status, project_id, created_at);
        CREATE TABLE IF NOT EXISTS app_outcomes (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          title TEXT NOT NULL,
          summary TEXT NOT NULL,
          member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          artifact_ids_json TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_outcomes_project_idx ON app_outcomes(project_id, created_at)
    """),
)


@dataclass(frozen=True, slots=True)
class AttentionItem:
    id: str
    project_id: str
    kind: str
    title: str
    detail: str
    needs_user: bool
    status: str
    dedupe_key: str
    execution_id: str
    piece_id: str
    payload: dict
    response: str
    created_at: float
    resolved_at: float

    def as_product(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "detail": self.detail,
            "needs_user": self.needs_user, "category": "decision_required" if self.needs_user else "stopped",
            "options": list(self.payload.get("options") or _default_options(self.kind)),
            "project_id": self.project_id,
        }


@dataclass(frozen=True, slots=True)
class Outcome:
    id: str
    project_id: str
    kind: str
    title: str
    summary: str
    member_id: str
    execution_id: str
    artifact_ids: tuple[str, ...] = field(default_factory=tuple)
    created_at: float = 0.0

    def as_product(self, member_name: str = "") -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.title, "summary": self.summary,
                "member": member_name, "artifact_ids": list(self.artifact_ids), "at": self.created_at}


def _default_options(kind: str) -> list[str]:
    return {
        APPROVAL: ["approve", "reject"], ACCESS: ["approve", "reject"], START: ["approve", "reject"],
        CANON: ["approve", "reject"], COMPLETION: ["confirm"], BLOCKED: ["retry", "dismiss"],
        CREDENTIAL: ["retry", "dismiss"], BUDGET: ["approve", "reject"],
    }.get(kind, [])


def _resolved_event(conn, row, response: str, status: str, at: float) -> None:
    if not row["needs_user"]:
        return
    answer = " ".join(str(response or "").split())
    history.append(conn, project_id=row["project_id"], kind="needs_you.resolved", ref_kind="attention",
                   ref_id=row["id"], at=at, actor="human:chris" if answer != "superseded" else "verdell",
                   weight=history.ORDINARY if answer != "superseded" else history.DETAIL,
                   summary=f"{row['title']} — {'answered: ' + answer if answer else status}",
                   search=f"{row['title']} {answer}", refs={"attention_kind": row["kind"], "response": answer[:200],
                                                           "status": status})


class AttentionStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("attention", _SCHEMA_VERSION, _MIGRATIONS)
        history.ensure(db)

    # ── items ────────────────────────────────────────────────────────────────
    def has_open(self, dedupe_key: str) -> bool:
        return bool(dedupe_key) and self._db.read_one(
            "SELECT 1 FROM app_attention WHERE dedupe_key = ? AND status = ?", (dedupe_key, OPEN)) is not None

    def raise_item(self, *, kind: str, title: str, detail: str, needs_user: bool, project_id: str = "",
                   dedupe_key: str = "", execution_id: str = "", piece_id: str = "",
                   payload: dict | None = None) -> AttentionItem:
        """Open an item, or return the open item with the same dedupe key (one question is asked once)."""
        if dedupe_key:
            existing = self._db.read_one(
                "SELECT * FROM app_attention WHERE dedupe_key = ? AND status = ?", (dedupe_key, OPEN))
            if existing is not None:
                return _item(existing)
        payload = dict(payload or {})
        now = time.time()
        item_id = new_id("attention")
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_attention VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (item_id, project_id, kind, title[:200], detail[:20000 if kind == CANON else 2000], int(needs_user), OPEN,
                          dedupe_key, execution_id, piece_id, json.dumps(payload), "", now, 0.0))
            if needs_user:
                history.append(conn, project_id=project_id, kind="needs_you.raised", ref_kind="attention",
                               ref_id=item_id, at=now, actor="verdell", summary=f"Needs you: {title}",
                               search=f"{title} {detail[:300]}", refs={"attention_kind": kind,
                                                                       "execution_id": execution_id})
        return self.get(item_id)

    def get(self, item_id: str) -> AttentionItem:
        row = self._db.read_one("SELECT * FROM app_attention WHERE id = ?", (item_id,))
        if row is None:
            raise LookupError(item_id)
        return _item(row)

    def open_items(self, project_id: str | None = None) -> list[AttentionItem]:
        if project_id is None:
            rows = self._db.read("SELECT * FROM app_attention WHERE status = ? ORDER BY created_at", (OPEN,))
        else:
            rows = self._db.read("SELECT * FROM app_attention WHERE status = ? AND project_id = ? ORDER BY created_at",
                                 (OPEN, project_id))
        return [_item(r) for r in rows]

    def open_for_execution(self, execution_id: str) -> list[AttentionItem]:
        return [_item(r) for r in self._db.read(
            "SELECT * FROM app_attention WHERE status = ? AND execution_id = ? ORDER BY created_at",
            (OPEN, execution_id))]

    def resolve(self, item_id: str, response: str, *, status: str = RESOLVED) -> AttentionItem:
        with self._db.transaction() as conn:
            now = time.time()
            before = conn.execute("SELECT * FROM app_attention WHERE id = ?", (item_id,)).fetchone()
            conn.execute("UPDATE app_attention SET status = ?, response = ?, resolved_at = ? WHERE id = ?",
                         (status, response[:2000], now, item_id))
            if before is not None and before["status"] == OPEN:
                _resolved_event(conn, before, response, status, now)
        return self.get(item_id)

    def resolve_key(self, dedupe_key: str, response: str = "superseded") -> None:
        with self._db.transaction() as conn:
            now = time.time()
            rows = conn.execute("SELECT * FROM app_attention WHERE dedupe_key = ? AND status = ?",
                                (dedupe_key, OPEN)).fetchall()
            conn.execute("UPDATE app_attention SET status = ?, response = ?, resolved_at = ? "
                         "WHERE dedupe_key = ? AND status = ?", (RESOLVED, response, now, dedupe_key, OPEN))
            for row in rows:
                _resolved_event(conn, row, response, RESOLVED, now)

    def decided(self, project_id: str, *, since: float = 0.0, limit: int = 12) -> list[AttentionItem]:
        """Items a person answered (not ones Verdell closed itself), newest first: the project's human interventions."""
        rows = self._db.read(
            "SELECT * FROM app_attention WHERE project_id = ? AND status = ? AND resolved_at >= ? AND response NOT IN "
            "('superseded', 'finished', 'dismissed', 'expired', '') ORDER BY resolved_at DESC LIMIT ?",
            (project_id, RESOLVED, since, limit))
        return [_item(r) for r in rows]

    def resolved_with(self, dedupe_key: str) -> AttentionItem | None:
        row = self._db.read_one("SELECT * FROM app_attention WHERE dedupe_key = ? AND status = ? "
                                "ORDER BY resolved_at DESC LIMIT 1", (dedupe_key, RESOLVED))
        return _item(row) if row else None

    # ── outcomes ─────────────────────────────────────────────────────────────
    def record_outcome(self, *, kind: str, title: str, summary: str, project_id: str = "", member_id: str = "",
                       execution_id: str = "", artifact_ids: tuple[str, ...] = ()) -> Outcome:
        now = time.time()
        if execution_id and kind == "work":
            # One outcome per piece of work: a resumed run updates what it finished rather than repeating it.
            existing = self._db.read_one("SELECT id FROM app_outcomes WHERE execution_id = ? AND kind = ? AND title = ?",
                                         (execution_id, kind, title[:200]))
            if existing is not None:
                with self._db.transaction() as conn:
                    conn.execute("UPDATE app_outcomes SET summary = ?, artifact_ids_json = ?, created_at = ? WHERE id = ?",
                                 (summary[:4000], json.dumps(list(artifact_ids)), now, existing["id"]))
                return next(o for o in self.outcomes(project_id or None, limit=200) if o.id == existing["id"]) \
                    if project_id else Outcome(existing["id"], project_id, kind, title[:200], summary[:4000], member_id,
                                               execution_id, tuple(artifact_ids), now)
        outcome = Outcome(id=new_id("outcome"), project_id=project_id, kind=kind, title=title[:200],
                          summary=summary[:4000], member_id=member_id, execution_id=execution_id,
                          artifact_ids=tuple(artifact_ids), created_at=now)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_outcomes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (outcome.id, project_id, kind, outcome.title, outcome.summary, member_id, execution_id,
                          json.dumps(list(artifact_ids)), now))
        return outcome

    def outcomes(self, project_id: str | None = None, limit: int = 30) -> list[Outcome]:
        if project_id is None:
            rows = self._db.read("SELECT * FROM app_outcomes ORDER BY created_at DESC LIMIT ?", (limit,))
        else:
            rows = self._db.read("SELECT * FROM app_outcomes WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                                 (project_id, limit))
        return [Outcome(id=r["id"], project_id=r["project_id"], kind=r["kind"], title=r["title"],
                        summary=r["summary"], member_id=r["member_id"], execution_id=r["execution_id"],
                        artifact_ids=tuple(json.loads(r["artifact_ids_json"])), created_at=r["created_at"])
                for r in rows]


def _item(row) -> AttentionItem:
    return AttentionItem(
        id=row["id"], project_id=row["project_id"], kind=row["kind"], title=row["title"], detail=row["detail"],
        needs_user=bool(row["needs_user"]), status=row["status"], dedupe_key=row["dedupe_key"],
        execution_id=row["execution_id"], piece_id=row["piece_id"], payload=json.loads(row["payload_json"] or "{}"),
        response=row["response"], created_at=row["created_at"], resolved_at=row["resolved_at"],
    )
