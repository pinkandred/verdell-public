"""What happened after a routing choice, per project, so later choices for similar work improve.

One row per planned turn: the tier and role chosen and by whom, whether Chris overrode it, whether it escalated, how
many repairs it took, whether its proof passed, whether Chris kept or undid the result, and the time, tokens and cost
the provider reported. When a provider failed during the work, the row also says which route was preferred, what kind
of failure it was, how many retries ran, which route took over, who agreed to that, and whether the fallback worked. Rows are read back only for the same project; nothing crosses projects. There is no model
leaderboard: the only question asked of this data is "how has this tier done on this kind of work here?".
"""

from __future__ import annotations

import time

from ..storage import Database

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS route_outcomes (
          subject_id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          system TEXT NOT NULL,
          kind TEXT NOT NULL,
          tier TEXT NOT NULL,
          role TEXT NOT NULL,
          decided_by TEXT NOT NULL,
          reason TEXT NOT NULL,
          model TEXT NOT NULL,
          overridden INTEGER NOT NULL,
          escalated INTEGER NOT NULL,
          repairs INTEGER NOT NULL,
          proof TEXT NOT NULL,
          accepted TEXT NOT NULL,
          tokens INTEGER NOT NULL,
          cost_usd REAL NOT NULL,
          elapsed_s REAL NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS route_outcomes_project_idx ON route_outcomes(project_id, kind, created_at)
    """),
    # Provider resilience: what failed, what was tried instead, who agreed, and whether it worked.
    (2, """
        ALTER TABLE route_outcomes ADD COLUMN preferred_route TEXT NOT NULL DEFAULT '';
        ALTER TABLE route_outcomes ADD COLUMN failure_class TEXT NOT NULL DEFAULT '';
        ALTER TABLE route_outcomes ADD COLUMN retries INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE route_outcomes ADD COLUMN fallback_route TEXT NOT NULL DEFAULT '';
        ALTER TABLE route_outcomes ADD COLUMN fallback_by TEXT NOT NULL DEFAULT '';
        ALTER TABLE route_outcomes ADD COLUMN fallback_ok INTEGER NOT NULL DEFAULT -1;
        ALTER TABLE route_outcomes ADD COLUMN approval TEXT NOT NULL DEFAULT ''
    """),
)

_FIELDS = ("model", "overridden", "escalated", "repairs", "proof", "accepted", "tokens", "cost_usd", "elapsed_s",
           "tier", "role", "decided_by", "reason", "preferred_route", "failure_class", "retries", "fallback_route",
           "fallback_by", "fallback_ok", "approval")


class RouteOutcomes:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("route_outcomes", _SCHEMA_VERSION, _MIGRATIONS)

    def planned(self, *, subject_id: str, project_id: str, system: str, kind: str, plan: dict) -> None:
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO route_outcomes(subject_id, project_id, system, kind, tier, role, decided_by, reason, model, "
                "overridden, escalated, repairs, proof, accepted, tokens, cost_usd, elapsed_s, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,'',?,0,0,'','',0,0,0,?,?) "
                "ON CONFLICT(subject_id) DO UPDATE SET tier = excluded.tier, role = excluded.role, "
                "decided_by = excluded.decided_by, reason = excluded.reason, overridden = excluded.overridden, "
                "updated_at = excluded.updated_at",
                (subject_id, project_id, system, kind, plan.get("tier", ""), plan.get("role", ""), plan.get("by", ""),
                 plan.get("reason", "")[:300], int(plan.get("by") == "you"), now, now))

    def ensure(self, *, subject_id: str, project_id: str, system: str = "", kind: str = "") -> None:
        """A row for work that had no routing plan (a background piece, a chat turn), so its fallback is recorded."""
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO route_outcomes(subject_id, project_id, system, kind, tier, role, decided_by, "
                "reason, model, overridden, escalated, repairs, proof, accepted, tokens, cost_usd, elapsed_s, "
                "created_at, updated_at) VALUES (?,?,?,?,'','','','','',0,0,0,'','',0,0,0,?,?)",
                (subject_id, project_id or "", system or "", kind or "", now, now))

    def update(self, subject_id: str, **fields) -> None:
        sets = {k: v for k, v in fields.items() if k in _FIELDS}
        if not sets:
            return
        if "reason" in sets:
            sets["reason"] = str(sets["reason"])[:300]
        assignments = ", ".join(f"{k} = ?" for k in sets)
        with self._db.transaction() as conn:
            conn.execute(f"UPDATE route_outcomes SET {assignments}, updated_at = ? WHERE subject_id = ?",
                         (*[int(v) if isinstance(v, bool) else v for v in sets.values()], time.time(), subject_id))

    def get(self, subject_id: str) -> dict | None:
        row = self._db.read_one("SELECT * FROM route_outcomes WHERE subject_id = ?", (subject_id,))
        return dict(row) if row is not None else None

    def history(self, project_id: str, kind: str = "", limit: int = 20) -> dict:
        """How the fast tier has done on this project's recent work: the one signal the planner reads."""
        query = "SELECT tier, escalated, proof FROM route_outcomes WHERE project_id = ? AND decided_by != 'you'"
        args: list = [project_id]
        if kind:
            query += " AND kind = ?"
            args.append(kind)
        rows = self._db.read(query + " ORDER BY created_at DESC LIMIT ?", (*args, limit))
        light = [r for r in rows if r["tier"] == "light"]  # an escalated row keeps the tier it started on
        escalated = sum(1 for r in light if r["escalated"])
        return {"samples": len(rows), "light": len(light),
                "light_escalation_rate": (escalated / len(light)) if light else 0.0}

    def summary(self, project_id: str, limit: int = 50) -> list[dict]:
        rows = self._db.read("SELECT * FROM route_outcomes WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                             (project_id, limit))
        return [dict(r) for r in rows]
