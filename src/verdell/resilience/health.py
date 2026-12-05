"""Lightweight, evidence-based runtime health per provider account (and per model where a failure is about one model).

A state exists only because a real call said so, and it expires: a timeout from forty minutes ago says nothing now, a
quota wall with a known reset holds until that reset. A successful call on the route clears it at once. There is no
polling, no probing and no sticky failover: the next task after expiry simply tries the preferred route again.

The raw failure text is kept (redacted) in ``route_failures`` for internal diagnostics; nothing reads it back into a
client response.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..ids import new_id
from ..storage import Database
from .failures import ProviderFailure

HEALTHY, DEGRADED, RATE_LIMITED, QUOTA_EXHAUSTED, AUTH_FAILED, UNAVAILABLE, UNKNOWN = (
    "healthy", "degraded", "rate_limited", "quota_exhausted", "auth_failed", "unavailable", "unknown")
#: States that keep a route out of new work until they expire. ``degraded`` only lowers its place in line.
BLOCKING = frozenset({RATE_LIMITED, QUOTA_EXHAUSTED, AUTH_FAILED, UNAVAILABLE})

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS route_health (
          account TEXT NOT NULL,
          model TEXT NOT NULL,
          state TEXT NOT NULL,
          failure_class TEXT NOT NULL,
          summary TEXT NOT NULL,
          since REAL NOT NULL,
          until REAL NOT NULL,
          failures INTEGER NOT NULL,
          updated_at REAL NOT NULL,
          PRIMARY KEY (account, model)
        );
        CREATE TABLE IF NOT EXISTS route_failures (
          id TEXT PRIMARY KEY,
          at REAL NOT NULL,
          account TEXT NOT NULL,
          model TEXT NOT NULL,
          route_id TEXT NOT NULL,
          failure_class TEXT NOT NULL,
          status INTEGER,
          code TEXT NOT NULL,
          raw TEXT NOT NULL,
          project_id TEXT NOT NULL,
          subject_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS route_failures_at_idx ON route_failures(account, at)
    """),
)


@dataclass(frozen=True)
class Health:
    account: str
    model: str
    state: str
    failure_class: str = ""
    summary: str = ""
    since: float = 0.0
    until: float = 0.0
    failures: int = 0

    @property
    def blocking(self) -> bool:
        return self.state in BLOCKING

    def public(self) -> dict:
        return {"account": self.account, "model": self.model, "state": self.state, "failure_class": self.failure_class,
                "summary": self.summary, "since": self.since, "until": self.until}


class ProviderHealth:
    def __init__(self, db: Database, clock=time.time) -> None:
        self._db = db
        self.clock = clock
        db.migrate("provider_health", _SCHEMA_VERSION, _MIGRATIONS)

    def record_failure(self, failure: ProviderFailure, *, project_id: str = "", subject_id: str = "") -> str:
        """Remember the evidence and, when the class says so, suppress the route until the evidence expires.
        Returns the diagnostic reference."""
        now = self.clock()
        ref = new_id("provider_failure")
        rule = failure.rule
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO route_failures VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (ref, now, failure.account, failure.model, failure.route_id, failure.failure_class,
                          failure.status, failure.code, failure.raw, project_id, subject_id))
            if not failure.account or rule.health == HEALTHY or rule.ttl <= 0:
                return ref
            model = failure.model if rule.scope == "model" else ""
            ttl = rule.ttl
            if failure.recovery_s is not None:
                ttl = max(1.0, failure.recovery_s)
            row = conn.execute("SELECT * FROM route_health WHERE account = ? AND model = ?",
                               (failure.account, model)).fetchone()
            live = row is not None and row["until"] > now and row["state"] != HEALTHY
            failures = (row["failures"] + 1) if live else 1
            since = row["since"] if live else now
            conn.execute(
                "INSERT INTO route_health VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(account, model) DO UPDATE SET "
                "state = excluded.state, failure_class = excluded.failure_class, summary = excluded.summary, "
                "since = excluded.since, until = excluded.until, failures = excluded.failures, "
                "updated_at = excluded.updated_at",
                (failure.account, model, rule.health, failure.failure_class, failure.summary[:300], since, now + ttl,
                 failures, now))
        return ref

    def record_success(self, account: str, model: str = "") -> None:
        """A call that worked is the best health check there is: the route is healthy again, now."""
        if not account:
            return
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM route_health WHERE account = ? AND (model = '' OR model = ?)", (account, model))

    def state(self, account: str, model: str = "") -> Health:
        """The current state of a route: a model-level state wins over the account's; expired evidence is healthy."""
        now = self.clock()
        rows = self._db.read("SELECT * FROM route_health WHERE account = ? AND (model = '' OR model = ?) "
                             "ORDER BY model DESC", (account, model or ""))
        for row in rows:
            if row["until"] > now:
                return Health(row["account"], row["model"], row["state"], row["failure_class"], row["summary"],
                              row["since"], row["until"], row["failures"])
        return Health(account, model, HEALTHY)

    def clear(self, account: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM route_health WHERE account = ?", (account,))

    def current(self) -> list[Health]:
        now = self.clock()
        return [Health(r["account"], r["model"], r["state"], r["failure_class"], r["summary"], r["since"], r["until"],
                       r["failures"])
                for r in self._db.read("SELECT * FROM route_health WHERE until > ? ORDER BY account, model", (now,))]

    def diagnostics(self, ref: str) -> dict | None:
        """Internal only: the redacted raw record behind a failure reference."""
        row = self._db.read_one("SELECT * FROM route_failures WHERE id = ?", (ref,))
        return dict(row) if row else None
