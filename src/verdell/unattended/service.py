"""Unattended and scheduled project work: Chris says what he wants and leaves; Verdell acts at the right moment.

A scheduled intent is the smallest durable record of *what was asked*: the project, Chris's words, when (a time, a
repeat, a condition, a dependency), what may be done (the authorization scope), what it is about (a turn, the
experiment, a provider), when to stop, and what happened last. No prompt is stored: when it fires, Verdell rebuilds
the context from the project as it is then (Brain, Canon, practices, reusable techniques, materials, proof), through
the same paths as interactive work.

Scopes (what the words authorized, nothing more):

* ``read``     — check or summarize: run the project's proof, report what changed. Never changes files.
* ``continue`` — resume work Chris already approved (a turn waiting on a provider, a stopped piece of work).
* ``repair``   — "run the tests and fix simple failures": check first; only if it fails, one LAB change to fix what
  failed (checkpointed, proven, repaired at most as LAB always does).
* ``change``   — implementation Chris explicitly scheduled ("work on this overnight"). Plans that need approval,
  approvals, access and destructive steps still stop for him.

Firing is deterministic: a ticker (the served app's, every 30 seconds; tests call :meth:`tick` with their own clock)
claims due intents with an atomic state change, so an intent runs at most once at a time. Conditions are cheap facts
(provider health, git status, a file, a turn's state, a proof run on its own cadence); no model is asked whether it
is time. Missed runs: a one-time intent runs once on return; a repeating one runs once and continues from now; a
summary covers the whole gap. Every intent knows when to stop, and repeated failure pauses it and asks Chris.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .. import attention as att
from ..history import events as history
from ..ids import new_id
from . import timing

log = logging.getLogger("verdell.unattended")

READ, CONTINUE, REPAIR, CHANGE = "read", "continue", "repair", "change"
CHECK, SUMMARY, RESUME, WORK = "check", "summary", "resume", "work"
ACTIVE, RUNNING, WAITING_YOU, PAUSED, DONE, CANCELLED, EXPIRED = (
    "active", "running", "waiting_you", "paused", "done", "cancelled", "expired")
LIVE = (ACTIVE, RUNNING, WAITING_YOU, PAUSED)
#: Consecutive run failures (not "the tests failed", which is a result) before an intent pauses and asks.
FAILURE_CAP = 3
#: How often cheap conditions are looked at (a provider's own reset time, when known, is used instead).
CONDITION_EVERY = 10 * 60
#: A watch that never comes true stops asking after this long.
WATCH_EXPIRES = 14 * 86400
#: A mutating run waits this long for a busy project before trying again.
BUSY_RETRY = 5 * 60

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_unattended (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          system TEXT NOT NULL,
          words TEXT NOT NULL,
          action TEXT NOT NULL,
          scope TEXT NOT NULL,
          work_text TEXT NOT NULL,
          trigger_json TEXT NOT NULL,
          until_json TEXT NOT NULL,
          target_json TEXT NOT NULL,
          when_label TEXT NOT NULL,
          notify TEXT NOT NULL,
          state TEXT NOT NULL,
          next_at REAL NOT NULL,
          expires_at REAL NOT NULL,
          runs INTEGER NOT NULL,
          failures INTEGER NOT NULL,
          lock TEXT NOT NULL,
          last_run_at REAL NOT NULL,
          last_result TEXT NOT NULL,
          waiting_on TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_unattended_due_idx ON app_unattended(state, next_at);
        CREATE TABLE IF NOT EXISTS app_unattended_runs (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          intent_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          started_at REAL NOT NULL,
          finished_at REAL NOT NULL,
          outcome TEXT NOT NULL,
          summary TEXT NOT NULL,
          turn_id TEXT NOT NULL,
          meaningful INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_unattended_runs_idx ON app_unattended_runs(project_id, finished_at)
    """),
)


@dataclass(frozen=True)
class Intent:
    id: str
    project_id: str
    system: str
    words: str
    action: str
    scope: str
    work_text: str
    trigger: dict
    until: dict
    target: dict
    when_label: str
    notify: str
    state: str
    next_at: float
    expires_at: float
    runs: int
    failures: int
    lock: str
    last_run_at: float
    last_result: str
    waiting_on: str
    created_at: float
    updated_at: float


class IntentStore:
    def __init__(self, db) -> None:
        self._db = db
        db.migrate("unattended", _SCHEMA_VERSION, _MIGRATIONS)

    def add(self, **f) -> Intent:
        intent_id = new_id("unattended")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_unattended VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (intent_id, f["project_id"], f["system"], f["words"][:600], f["action"], f["scope"],
                          f["work_text"][:1200], json.dumps(f["trigger"]), json.dumps(f["until"]),
                          json.dumps(f["target"]), f["when_label"][:120], f["notify"], ACTIVE, f["next_at"],
                          f["expires_at"], 0, 0, "", 0.0, "", "", now, now))
        return self.get(intent_id)

    def get(self, intent_id: str) -> Intent:
        row = self._db.read_one("SELECT * FROM app_unattended WHERE id = ?", (intent_id,))
        if row is None:
            raise LookupError(intent_id)
        return _intent(row)

    def list(self, *, project_id: str | None = None, states=LIVE) -> list[Intent]:
        sql, args = "SELECT * FROM app_unattended WHERE 1 = 1", []
        if project_id is not None:
            sql += " AND project_id = ?"
            args.append(project_id)
        if states:
            sql += f" AND state IN ({','.join('?' for _ in states)})"
            args.extend(states)
        return [_intent(r) for r in self._db.read(sql + " ORDER BY created_at", tuple(args))]

    def update(self, intent_id: str, **fields) -> Intent:
        columns = {"state", "next_at", "runs", "failures", "lock", "last_run_at", "last_result", "waiting_on",
                   "target", "expires_at"}
        items = [(k, json.dumps(v) if k == "target" else v) for k, v in fields.items() if k in columns]
        if items:
            sets = ", ".join(f"{'target_json' if k == 'target' else k} = ?" for k, _ in items)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE app_unattended SET {sets}, updated_at = ? WHERE id = ?",
                             (*[v for _, v in items], time.time(), intent_id))
        return self.get(intent_id)

    def claim(self, intent_id: str, token: str) -> bool:
        """At most one run at a time: only the caller whose update changes the state holds it."""
        with self._db.transaction() as conn:
            cur = conn.execute("UPDATE app_unattended SET state = ?, lock = ?, updated_at = ? WHERE id = ? AND "
                               "state = ?", (RUNNING, token, time.time(), intent_id, ACTIVE))
            return cur.rowcount == 1

    def due(self, now: float) -> list[Intent]:
        return [_intent(r) for r in self._db.read(
            "SELECT * FROM app_unattended WHERE (state = ? AND next_at <= ?) OR state IN (?, ?) ORDER BY next_at",
            (ACTIVE, now, RUNNING, WAITING_YOU))]

    def add_run(self, intent: Intent, *, started: float, outcome: str, summary: str, turn_id: str = "",
                meaningful: bool = True, finished: float | None = None) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_unattended_runs(intent_id, project_id, started_at, finished_at, outcome, "
                         "summary, turn_id, meaningful) VALUES (?,?,?,?,?,?,?,?)",
                         (intent.id, intent.project_id, started, finished if finished is not None else time.time(),
                          outcome, summary[:1200], turn_id,
                          int(meaningful)))

    def runs(self, *, intent_id: str = "", since: float = 0.0, meaningful: bool | None = None) -> list[dict]:
        sql, args = "SELECT * FROM app_unattended_runs WHERE finished_at >= ?", [since]
        if intent_id:
            sql += " AND intent_id = ?"
            args.append(intent_id)
        if meaningful is not None:
            sql += " AND meaningful = ?"
            args.append(int(meaningful))
        return [dict(r) for r in self._db.read(sql + " ORDER BY finished_at", tuple(args))]


def _intent(row) -> Intent:
    return Intent(row["id"], row["project_id"], row["system"], row["words"], row["action"], row["scope"],
                  row["work_text"], json.loads(row["trigger_json"]), json.loads(row["until_json"]),
                  json.loads(row["target_json"]), row["when_label"], row["notify"], row["state"], row["next_at"],
                  row["expires_at"], row["runs"], row["failures"], row["lock"], row["last_run_at"], row["last_result"],
                  row["waiting_on"], row["created_at"], row["updated_at"])


class Unattended:
    def __init__(self, app) -> None:
        self.app = app
        self.store = IntentStore(app.db)
        #: The clock. Tests replace it; everything time-dependent reads it.
        self.clock = time.time
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ── settings ─────────────────────────────────────────────────────────────
    def settings(self) -> dict:
        value = self.app.settings.get("unattended:settings") or {}
        return {"enabled": bool(value.get("enabled", True)),
                "continue_approved": bool(value.get("continue_approved", True))}

    def set_settings(self, patch: dict) -> dict:
        current = self.settings()
        current.update({k: bool(v) for k, v in patch.items() if k in current and v is not None})
        self.app.settings.put("unattended:settings", current)
        return current

    # ── creating ─────────────────────────────────────────────────────────────
    def create(self, project_id: str, request, *, words: str) -> Intent:
        from ..projects import COLLECTIVE, LAB
        systems = self.app.projects.systems(project_id)
        system = LAB if LAB in systems and self.app.lab.store.is_lab(project_id) else COLLECTIVE
        now = self.clock()
        if request.action in (CHECK,) and system != LAB:
            raise ValueError("Checks run a project's proof commands, which only a LAB project has.")
        next_at = request.when.at if request.when else now
        expires = 0.0
        if request.condition and not request.when:
            next_at = now  # look now, then on the condition's own cadence
            expires = now + WATCH_EXPIRES
        if request.until and not request.until.get("count"):
            expires = now + WATCH_EXPIRES
        intent = self.store.add(project_id=project_id, system=system, words=words, action=request.action,
                                scope=request.scope, work_text=request.work_text,
                                trigger={"when": request.when.as_dict() if request.when else {},
                                         "condition": request.condition or {}},
                                until=request.until or {}, target=self._target(project_id, request),
                                when_label=request.label, notify=request.notify, next_at=next_at, expires_at=expires)
        self._event(intent, "scheduled.created", f"Scheduled: {self.describe(intent)}", weight=history.ORDINARY)
        return intent

    def _target(self, project_id: str, request) -> dict:
        """What "this" is: the latest top-level turn in the project, the open experiment, the provider it waits on."""
        target: dict = {}
        lab = self.app.lab
        if not lab.store.is_lab(project_id):
            return target
        turns = [t for t in lab.store.turns(project_id, limit=30) if not t.parent_id]
        if request.action == RESUME and turns:
            waiting = next((t for t in reversed(turns) if t.state in (
                "waiting_provider", "waiting_fallback", "failed", "stopped")), turns[-1])
            target["turn_id"] = waiting.id
            offer = waiting.context.get("fallback_offer") or {}
            fallback = waiting.context.get("fallback") or {}
            source = offer.get("from") or fallback.get("from") or {}
            if source.get("account"):
                target["account"] = source["account"]
        if request.target_experiment:
            experiment = lab._open_experiment(project_id)
            if experiment is not None:
                target["experiment_turn"] = experiment.id
        if request.condition and request.condition.get("kind") == "provider":
            target.setdefault("account", request.condition.get("account", ""))
        return target

    # ── the clock ────────────────────────────────────────────────────────────
    def start(self, interval: float = 30.0) -> None:
        """The served app's ticker. One per process; it only claims due intents and runs them."""
        if self._thread is not None:
            return
        self.recover()

        def loop() -> None:
            while not self._stop.wait(interval):
                try:
                    self.tick()
                except Exception:
                    log.exception("unattended tick failed")
                try:
                    self.app.usage.tick()
                except Exception:
                    log.exception("usage tick failed")

        self._thread = threading.Thread(target=loop, name="verdell-unattended", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def recover(self) -> None:
        """After a restart: a read-only run that was interrupted simply runs again; a run that was changing the project
        is never repeated blind — it waits for Chris (unless its turn finished, which the next tick reads)."""
        for intent in self.store.list(states=(RUNNING,)):
            if intent.scope == READ and not intent.target.get("running_turn"):
                self.store.update(intent.id, state=ACTIVE, lock="")
            elif not intent.target.get("running_turn"):
                self._needs_you(intent, "Unattended work was interrupted by a restart before it finished. Run it "
                                        "again?", state=WAITING_YOU)

    def tick(self, now: float | None = None) -> list[str]:
        """Claim and run what is due. Returns the ids that ran (or advanced). Never asks a model whether it is time."""
        if not self.settings()["enabled"]:
            return []
        now = self.clock() if now is None else now
        ran = []
        with self._lock:
            for intent in self.store.due(now):
                try:
                    if intent.state == RUNNING:
                        if intent.target.get("running_turn") and self._follow(intent, now):
                            ran.append(intent.id)
                        continue
                    if intent.state == WAITING_YOU:
                        # Waiting on Chris's decision about its own turn: once he decides, follow the turn again.
                        blocked = intent.target.get("blocked_turn", "")
                        if blocked and self.app.lab.store.turn(blocked).state not in (
                                "proposed", "waiting_fallback", "waiting_provider") and not self._asked_you(
                                    self.app.lab.store.turn(blocked)):
                            self.store.update(intent.id, state=RUNNING, waiting_on="",
                                              target={**intent.target, "running_turn": blocked})
                            if self._follow(self.store.get(intent.id), now):
                                ran.append(intent.id)
                        continue
                    if intent.expires_at and now >= intent.expires_at:
                        self._finish(intent, EXPIRED, "Stopped checking: it never came true within two weeks.",
                                     meaningful=True)
                        continue
                    if not self._project_ok(intent):
                        self._finish(intent, EXPIRED, "The project is no longer available.", meaningful=True)
                        continue
                    token = new_id("unattended")
                    if not self.store.claim(intent.id, token):
                        continue
                    self._run(self.store.get(intent.id), now)
                    ran.append(intent.id)
                except Exception:
                    log.exception("unattended intent %s failed", intent.id)
                    self._failed(self.store.get(intent.id), now, "an internal error")
        return ran

    def _project_ok(self, intent: Intent) -> bool:
        try:
            self.app.projects.get(intent.project_id)
        except LookupError:
            return False
        if self.app.lab.store.is_lab(intent.project_id):
            return Path(self.app.lab.store.project(intent.project_id).folder).is_dir()
        return True

    # ── running ──────────────────────────────────────────────────────────────
    def _run(self, intent: Intent, now: float) -> None:
        condition = intent.trigger.get("condition") or {}
        if intent.target.get("resume_turn"):
            # Its own work stopped on a provider: continue that turn once the provider is back.
            condition = {"kind": "provider", "accounts": [intent.target.get("account", "")]}
            if self._condition_met(intent, condition, now):
                self._run_resume(intent, now)
            return
        if condition and not self._condition_met(intent, condition, now):
            return
        if intent.action == CHECK:
            self._run_check(intent, now)
        elif intent.action == SUMMARY:
            self._run_summary(intent, now)
        elif intent.action == RESUME:
            self._run_resume(intent, now)
        elif intent.action == WORK:
            self._run_work(intent, now, text=intent.work_text)

    def _condition_met(self, intent: Intent, condition: dict, now: float) -> bool:
        """Cheap, deterministic facts only. Not met: back to waiting, quietly (no history for a poll)."""
        kind = condition.get("kind")
        met, next_look = True, now + CONDITION_EVERY
        if kind == "provider":
            # The account the work actually waits on, when known; otherwise every account the name covers.
            accounts = [intent.target["account"]] if intent.target.get("account") else condition.get("accounts") or []
            states = [self.app.resilience.health.state(a) for a in accounts if a]
            blocked = [s for s in states if s.blocking]
            met = bool(states) and len(blocked) < len(states)
            if blocked:
                # The provider's own recovery time, when known, is when to look again (never a model poll).
                next_look = max(now + 60, min(s.until for s in blocked))
        elif kind == "clean":
            from ..lab import repo
            met = not repo.status(Path(self.app.lab.store.project(intent.project_id).folder)).get("dirty")
        elif kind == "file":
            folder = Path(self.app.lab.store.project(intent.project_id).folder)
            rel = str(condition.get("path") or "").lstrip("/")
            met = bool(rel) and (folder / rel).resolve().is_relative_to(folder.resolve()) and (folder / rel).exists()
        elif kind == "work_done":
            turn_id = condition.get("turn_id") or intent.target.get("after_turn", "")
            if turn_id:
                met = self.app.lab.store.turn(turn_id).state not in ("working", "planning", "proving", "repairing",
                                                                     "reviewing")
            else:
                met = self.app.lab._running(intent.project_id) is None
        if not met:
            self.store.update(intent.id, state=ACTIVE, lock="", next_at=next_look, waiting_on=self._waiting_word(
                intent, condition))
        return met

    def _waiting_word(self, intent: Intent, condition: dict) -> str:
        from ..resilience.failures import spoken
        kind = condition.get("kind")
        if kind == "provider":
            account = (condition.get("accounts") or [intent.target.get("account", "")])[0]
            return f"waiting for {spoken(account)} to recover"
        return {"clean": "waiting for the branch to be clean", "file": "waiting for the file to exist",
                "work_done": "waiting for the current work to finish"}.get(kind, "waiting")

    def _folder(self, intent: Intent) -> Path:
        lab = self.app.lab
        if intent.target.get("experiment_turn"):
            try:
                turn = lab.store.turn(intent.target["experiment_turn"])
                if turn.copy_path and Path(turn.copy_path).is_dir():
                    return Path(turn.copy_path)
            except LookupError:
                pass
        return Path(lab.store.project(intent.project_id).folder)

    def _run_check(self, intent: Intent, now: float) -> None:
        """Run the project's proof where it stands. Read-only: nothing is written, nothing is fixed (unless the words
        authorized a repair, which is then an ordinary LAB change)."""
        from ..lab import repo
        from ..evidence import PROOF
        lab_project = self.app.lab.store.project(intent.project_id)
        if not lab_project.proof:
            self._needs_you(intent, "There are no proof commands for this project yet, so there's nothing to run. "
                                    "Add them in LAB, then say “run it again”.", state=WAITING_YOU)
            return
        folder = self._folder(intent)
        results = [repo.run_proof(folder, repo.ProofCommand.from_dict(p)) for p in lab_project.proof]
        failing = [r.label for r in results if not r.passed]
        passed = not failing
        label = self._run_label(intent, now)
        summary = (f"{label} passed." if passed else
                   f"{label} found {len(failing)} failing: {', '.join(failing)}.")
        self.app.evidence.record(project_id=intent.project_id, system="lab", kind=PROOF, title=label,
                                 verdict=summary, passed=passed, source=intent.id)
        until = intent.until or {}
        if until.get("condition") == "passes" and passed:
            self._record(intent, now, "passed", summary, meaningful=True)
            self._finish(intent, DONE, summary)
            return
        if not passed and intent.scope in (REPAIR, CHANGE):
            fix = (f"Fix what is making {', '.join(failing)} fail, as small a change as possible. Do not change what "
                   f"the checks test for.")
            self._record(intent, now, "failed", summary, meaningful=True)
            self._run_work(intent, now, text=fix, mode="act")
            return
        same = intent.last_result == summary
        meaningful = (not passed and not same) or intent.notify == "always" or (passed and intent.notify != "never"
                                                                                 and not intent.trigger.get("when", {})
                                                                                 .get("every"))
        self._record(intent, now, "passed" if passed else "failed", summary, meaningful=meaningful)
        if not passed and not same and intent.notify != "never":
            # "Tell me if anything broke": once per distinct failure, never on every morning's repeat of it.
            self._attention(intent, summary, choices=["fix it", "dismiss"])
        self._advance(intent, now, summary)

    def _run_label(self, intent: Intent, now: float) -> str:
        hour = time.localtime(now).tm_hour
        what = "Tests" if re.search(r"\btests?\b|\bsuite\b", intent.words, re.I) else "The check"
        when = "Overnight" if (hour >= 22 or hour < 6) else ""
        return f"{when} {what.lower()}".strip().capitalize() if when else what

    def _run_summary(self, intent: Intent, now: float) -> None:
        """What changed since the last summary, from the project's own history: a few lines, no model."""
        from ..home.service import worth_showing
        since = intent.last_run_at or (intent.created_at - 7 * 86400)
        timeline = self.app.history.timeline(intent.project_id, since=since, min_weight=history.ORDINARY, limit=60)
        lines = [e["summary"] for e in timeline["events"] if worth_showing(e) and not e["kind"].startswith(
            "scheduled.")]
        project = self.app.projects.get(intent.project_id).title
        if not lines:
            # Nothing new: no identical summary is written again.
            self._record(intent, now, "nothing", f"Nothing changed in {project}.", meaningful=False)
            self._advance(intent, now, "")
            return
        adhd = self._adhd(intent.project_id)
        shown = lines[-3:] if adhd else lines[-6:]
        more = len(lines) - len(shown)
        text = f"**{intent.when_label or 'Summary'} — {project}**\n" + "\n".join(f"- {l}" for l in shown) + (
            f"\n- and {more} more" if more else "")
        conversation = self.app.conversations.open(project_id=intent.project_id, member_id="verdell")
        self.app.conversations.add_message(conversation.id, "assistant", text)
        self._record(intent, now, "summary", f"Summarized {len(lines)} change{'s' if len(lines) != 1 else ''} in "
                                             f"{project}.", meaningful=True)
        self._advance(intent, now, text)

    def _run_resume(self, intent: Intent, now: float) -> None:
        """Continue the work this was about, if it is still unfinished; a fallback that already finished it wins."""
        lab = self.app.lab
        turn_id = intent.target.get("turn_id", "")
        if not turn_id:
            self._finish(intent, DONE, "There was nothing left to continue.", meaningful=False)
            return
        turn = lab.store.turn(turn_id)
        if turn.state in ("proven", "answered", "changed", "no_changes", "shown", "unproven", "discarded", "undone",
                          "set_aside") or (turn.context.get("fallback") and turn.state not in (
                              "waiting_provider", "waiting_fallback", "failed", "stopped")):
            self._record(intent, now, "skipped", "Already finished; nothing to continue.", meaningful=False)
            self._finish(intent, DONE, "Already finished another way.", meaningful=False)
            return
        if not self.settings()["continue_approved"]:
            self._needs_you(intent, "Ready to continue the approved work, but automatic continuation is off. "
                                    "Continue now?", state=WAITING_YOU)
            return
        if not self._free(intent):
            self.store.update(intent.id, state=ACTIVE, lock="", next_at=now + BUSY_RETRY,
                              waiting_on="waiting for the project to be free")
            return
        self._event(intent, "scheduled.resumed", f"Resumed: {self.describe(intent)}", weight=history.ORDINARY)
        if turn.state in ("waiting_provider", "waiting_fallback"):
            lab.fallback.retry_preferred(turn.id, author="system:schedule")
        else:
            lab._start(turn.id, turn.text, author="system:schedule", record_user=False)
        self._track(intent, turn.id, now)

    def _run_work(self, intent: Intent, now: float, *, text: str, mode: str = "") -> None:
        """Implementation Chris scheduled (or a repair his words allowed): an ordinary LAB turn, so it is checkpointed,
        proven and reversible exactly as if he had asked in person. A plan that needs approval stops for him."""
        if intent.scope not in (REPAIR, CHANGE):
            self._needs_you(intent, "That would change the project, which this schedule was not asked to do.",
                            state=WAITING_YOU)
            return
        if not self._free(intent):
            self.store.update(intent.id, state=ACTIVE, lock="", next_at=now + BUSY_RETRY,
                              waiting_on="waiting for the project to be free")
            return
        result = self.app.lab.send(intent.project_id, text, mode=mode, author="system:schedule", client="unattended")
        turn_id = (result.get("turn") or {}).get("id", "")
        if turn_id:
            turn = self.app.lab.store.turn(turn_id)
            self.app.lab.store.update_turn(turn_id, context={**turn.context, "scheduled": intent.id})
        if not turn_id:
            self._record(intent, now, "said", result.get("said", "")[:400], meaningful=False)
            self._advance(intent, now, result.get("said", ""))
            return
        self._event(intent, "scheduled.ran", f"Started scheduled work: {text[:120]}", weight=history.DETAIL)
        self._track(intent, turn_id, now)

    def _track(self, intent: Intent, turn_id: str, now: float) -> None:
        self.store.update(intent.id, state=RUNNING, target={**intent.target, "running_turn": turn_id},
                          waiting_on="")
        self._follow(self.store.get(intent.id), now)

    def _follow(self, intent: Intent, now: float) -> bool:
        """Where the turn this intent started now stands. Returns True when something changed."""
        turn_id = intent.target.get("running_turn", "")
        try:
            turn = self.app.lab.store.turn(turn_id)
        except LookupError:
            self._finish(intent, DONE, "The work it started is gone.", meaningful=False)
            return True
        target = {k: v for k, v in intent.target.items() if k != "running_turn"}
        if turn.state in ("working", "planning", "proving", "repairing", "reviewing"):
            return False
        if turn.state == "waiting_provider" and not self._asked_you(turn):
            # The provider is down and Chris is not needed: wait for it (provider health), then continue this turn.
            offer = turn.context.get("fallback_offer") or {}
            account = (offer.get("from") or {}).get("account", "")
            self.store.update(intent.id, state=ACTIVE, lock="", next_at=now + 60,
                              target={**target, "turn_id": turn.id, "account": account, "resume_turn": True},
                              waiting_on=self._waiting_word(intent, {"kind": "provider", "accounts": [account]}))
            return True
        if turn.state in ("proposed", "waiting_fallback", "waiting_provider") or self._asked_you(turn):
            question = {"proposed": "It needs your decision on the plan before building anything.",
                        "waiting_fallback": "Its model is unavailable; it needs your OK to use another one."}.get(
                turn.state, "It is waiting for you.")
            self.store.update(intent.id, target={**target, "turn_id": turn.id, "blocked_turn": turn.id})
            self._needs_you(self.store.get(intent.id), f"Scheduled work stopped for a decision: "
                                                       f"{(turn.proposal or {}).get('title') or turn.text[:80]}. "
                                                       f"{question}", state=WAITING_YOU, ask=turn.state != "proposed")
            return True
        passed = turn.state in ("proven", "answered", "changed", "no_changes", "shown")
        summary = (f"Scheduled work {'finished' if passed else 'ended ' + turn.state.replace('_', ' ')}: "
                   f"{(turn.proposal or {}).get('title') or turn.text[:100]}.")
        self._record(intent, now, "passed" if passed else "failed", summary, turn_id=turn.id, meaningful=True)
        self.store.update(intent.id, target=target)
        if passed:
            self._advance(self.store.get(intent.id), now, summary, done_when_once=True)
        else:
            self._failed(self.store.get(intent.id), now, summary)
        return True

    def _asked_you(self, turn) -> bool:
        return any(i.needs_user for i in self.app.attention.open_items(turn.project_id)
                   if i.execution_id and i.execution_id == turn.execution_id)

    def _free(self, intent: Intent) -> bool:
        """No race on one working copy: interactive LAB work, or another unattended change, holds the project."""
        if intent.scope == READ:
            return True
        if self.app.lab._running(intent.project_id) is not None:
            return False
        for other in self.store.list(project_id=intent.project_id, states=(RUNNING,)):
            if other.id != intent.id and other.scope != READ and other.target.get("running_turn"):
                return False
        return True

    # ── outcomes ─────────────────────────────────────────────────────────────
    def _record(self, intent: Intent, now: float, outcome: str, summary: str, *, turn_id: str = "",
                meaningful: bool = True) -> None:
        self.store.add_run(intent, started=now, outcome=outcome, summary=summary, turn_id=turn_id,
                           meaningful=meaningful, finished=now)
        if meaningful:
            self._event(intent, "scheduled.ran", summary, weight=history.ORDINARY,
                        refs={"outcome": outcome, "turn_id": turn_id})

    def _advance(self, intent: Intent, now: float, summary: str, *, done_when_once: bool = True) -> None:
        """After a run: the next time (repeats continue from now, never replaying missed ones), or done."""
        intent = self.store.get(intent.id)
        runs = intent.runs + 1
        every = (intent.trigger.get("when") or {}).get("every")
        count = int((intent.until or {}).get("count") or 0)
        if every and not (count and runs >= count):
            nxt = timing.next_after(intent.trigger["when"], max(intent.next_at, now - 1), now)
            self.store.update(intent.id, state=ACTIVE, lock="", runs=runs, failures=0, last_run_at=now,
                              last_result=summary[:600], next_at=nxt or now + 86400, waiting_on="")
            return
        if (intent.until or {}).get("condition") and not every:
            self.store.update(intent.id, state=ACTIVE, lock="", runs=runs, failures=0, last_run_at=now,
                              last_result=summary[:600], next_at=now + 86400, waiting_on="")
            return
        self.store.update(intent.id, runs=runs, failures=0, last_run_at=now, last_result=summary[:600])
        self._finish(self.store.get(intent.id), DONE, summary, meaningful=False)

    def _failed(self, intent: Intent, now: float, why: str) -> None:
        """A run that could not do its job (not a check that found failures). Retried on the trigger's cadence;
        after FAILURE_CAP in a row it pauses and asks, so nothing burns usage all night."""
        failures = intent.failures + 1
        if failures >= FAILURE_CAP:
            self.store.update(intent.id, failures=failures, last_run_at=now, last_result=why[:600])
            self._needs_you(self.store.get(intent.id), f"This keeps failing ({failures} times: {why[:160]}). It is "
                                                       "paused. Try again?", state=PAUSED)
            return
        every = (intent.trigger.get("when") or {}).get("every")
        nxt = timing.next_after(intent.trigger["when"], now, now) if every else now + 3600
        self.store.update(intent.id, state=ACTIVE, lock="", failures=failures, last_run_at=now,
                          last_result=why[:600], next_at=nxt or now + 3600)

    def _finish(self, intent: Intent, state: str, summary: str, *, meaningful: bool = True) -> None:
        self.store.update(intent.id, state=state, lock="", last_result=summary[:600] or intent.last_result,
                          waiting_on="")
        if state in (CANCELLED, EXPIRED):
            # A report it made (a failure to look at) stays until Chris sees it; a question it asked does not.
            self.app.attention.resolve_key(f"unattended:{intent.id}", state)
        if meaningful and state in (DONE, EXPIRED):
            self._event(intent, "scheduled.completed" if state == DONE else "scheduled.expired",
                        f"{'Done' if state == DONE else 'Stopped'}: {self.describe(intent)} — {summary[:120]}",
                        weight=history.ORDINARY)

    def _needs_you(self, intent: Intent, question: str, *, state: str, ask: bool = True) -> None:
        self.store.update(intent.id, state=state, lock="", waiting_on="waiting for you")
        self._event(intent, "scheduled.blocked", f"Waiting for you: {self.describe(intent)}", weight=history.ORDINARY)
        if ask:
            self._attention(intent, question, choices=["run it again", "cancel"])

    def _attention(self, intent: Intent, detail: str, *, choices: list[str]) -> None:
        self.app.attention.raise_item(
            kind=att.DECISION, needs_user=True, project_id=intent.project_id,
            title=f"Scheduled: {self.describe(intent)}", detail=detail, dedupe_key=f"unattended:{intent.id}",
            payload={"unattended": intent.id, "options": choices})

    def answered(self, intent_id: str, response: str) -> str:
        """Chris answered the Needs You item: run again / fix it, or cancel / dismiss."""
        intent = self.store.get(intent_id)
        choice = (response or "").lower()
        if choice.startswith(("cancel", "reject", "stop")):
            self.cancel(intent.id)
            return "cancelled"
        if choice.startswith(("dismiss",)):
            return "dismissed"
        if choice.startswith("fix"):
            self._fix(intent, intent.last_result)
            return "fixing"
        blocked = intent.target.get("blocked_turn")
        if blocked and self.app.lab.store.turn(blocked).state in ("working", "proving", "repairing"):
            self.store.update(intent.id, state=RUNNING, lock="answered",
                              target={**intent.target, "running_turn": blocked})
            return "following"
        self.store.update(intent.id, state=ACTIVE, lock="", failures=0, next_at=self.clock(), waiting_on="")
        return "resumed"

    def _fix(self, intent: Intent, failing: str) -> None:
        """Chris said "fix it" to a check's failure: his word authorizes one ordinary LAB change, proven as usual."""
        result = self.app.lab.send(intent.project_id, f"Fix the failures the scheduled check found: {failing}",
                                   mode="act", author="human:chris")
        turn_id = (result.get("turn") or {}).get("id", "")
        self.store.update(intent.id, state=RUNNING if turn_id else ACTIVE, lock="",
                          target={**intent.target, **({"running_turn": turn_id} if turn_id else {})})

    # ── controls ─────────────────────────────────────────────────────────────
    def pause(self, intent_id: str) -> Intent:
        intent = self.store.update(intent_id, state=PAUSED, lock="")
        self._event(intent, "scheduled.paused", f"Paused: {self.describe(intent)}", weight=history.DETAIL)
        return intent

    def resume(self, intent_id: str) -> Intent:
        intent = self.store.get(intent_id)
        now = self.clock()
        nxt = intent.next_at if intent.next_at > now else now
        return self.store.update(intent_id, state=ACTIVE, lock="", failures=0, next_at=nxt)

    def cancel(self, intent_id: str) -> Intent:
        intent = self.store.update(intent_id, state=CANCELLED, lock="", waiting_on="")
        self.app.attention.resolve_key(f"unattended:{intent.id}", "cancelled")
        self._event(intent, "scheduled.cancelled", f"Cancelled: {self.describe(intent)}", weight=history.ORDINARY)
        return intent

    # ── reading ──────────────────────────────────────────────────────────────
    def describe(self, intent: Intent) -> str:
        what = {CHECK: "check", SUMMARY: "summary", RESUME: "continue", WORK: "work"}.get(intent.action, intent.action)
        words = " ".join(intent.words.split())
        return words[:90] if words else what

    def view(self, intent: Intent) -> dict:
        now = self.clock()
        condition = intent.trigger.get("condition") or {}
        scope_words = {READ: "Check and report only; nothing is changed",
                       CONTINUE: "Continue the work you already approved",
                       REPAIR: "Check, and fix what fails with a proven change",
                       CHANGE: "Do the work you asked for; plans and approvals still come to you"}
        try:
            project = self.app.projects.get(intent.project_id).title
        except LookupError:
            project = ""
        return {"id": intent.id, "project": {"id": intent.project_id, "name": project}, "system": intent.system,
                "words": intent.words, "when": intent.when_label, "state": intent.state,
                "next": ("" if intent.state not in (ACTIVE,) else intent.waiting_on or (
                    intent.when_label[:1].lower() + intent.when_label[1:] if condition and not
                    (intent.trigger.get("when") or {}).get("label") else timing.human(intent.next_at, now))),
                "next_at": intent.next_at if intent.state == ACTIVE else 0,
                "waiting_on": intent.waiting_on, "action": intent.action, "scope": scope_words.get(intent.scope, ""),
                "repeats": (intent.trigger.get("when") or {}).get("every") or ("until it comes true" if condition or
                                                                              intent.until else ""),
                "if_it_fails": "Tell you" if intent.notify != "never" else "Stay quiet",
                "last_result": intent.last_result, "last_run_at": intent.last_run_at, "runs": intent.runs}

    def find(self, project_id: str, what: str) -> Intent | None:
        """The scheduled item Chris means: words it shares with his, else the latest one in this project."""
        from ..brain.practice_control import terms
        rows = self.store.list(project_id=project_id or None)
        if not rows:
            return None
        wanted = terms(what or "") - {"check", "checking", "schedule", "scheduled", "job", "watch", "thing"}
        if wanted:
            scored = sorted(((len(wanted & terms(r.words)), r.created_at, r) for r in rows), key=lambda x: x[:2])
            if scored[-1][0] > 0:
                return scored[-1][2]
        return max(rows, key=lambda r: r.created_at)

    def list(self, project_id: str | None = None) -> list[dict]:
        return [self.view(i) for i in self.store.list(project_id=project_id)]

    def everything(self, project_id: str | None = None) -> list[dict]:
        """One truthful read of what is scheduled: these project intents and the Hermes-cron schedules (made through
        the ``verdell_schedule`` tool), each exactly once, each with only the controls its own scheduler supports.
        Nothing is copied between the two; this only reads both."""
        items = []
        for view in self.list(project_id):
            controls = ["resume", "cancel"] if view["state"] == PAUSED else ["pause", "cancel"]
            items.append({**view, "kind": "unattended", "controls": controls})
        try:
            cron = self.app.schedules.list(project_id)
        except Exception:
            log.debug("Hermes schedules unavailable", exc_info=True)
            cron = []
        for row in cron:
            if row.get("status") not in ("active", "paused"):
                continue  # finished or deleted: not something scheduled
            paused = row["status"] == "paused"
            items.append({
                "id": row["id"], "kind": "cron", "project": {"id": row.get("project_id", ""),
                                                             "name": row.get("project", "")},
                "words": row.get("title", ""), "when": row.get("when", ""), "state": row["status"],
                "next": "" if paused else row.get("next_run", ""), "next_at": 0, "waiting_on": "",
                "action": "task", "scope": f"{row.get('member') or 'Verdell'} does its scheduled task",
                "repeats": row.get("when", ""), "if_it_fails": "", "last_result": row.get("last_result", ""),
                "last_run_at": 0, "runs": 0,
                # Hermes cron can pause, resume and delete a schedule; that is all offered here.
                "controls": ["resume", "cancel"] if paused else ["pause", "cancel"]})
        return items

    def away(self, since: float, *, adhd: bool = False) -> dict:
        """ "What did you do while I was away?": meaningful unattended results since then, and what needs Chris."""
        runs = self.store.runs(since=since, meaningful=True)
        names: dict[str, str] = {}
        lines = []
        for run in runs:
            project = names.setdefault(run["project_id"], self._title(run["project_id"]))
            lines.append(f"{project}: {run['summary']}")
        needs = [i for i in self.app.attention.open_items() if i.needs_user]
        if needs:
            lines.append(f"{len(needs)} thing{'s' if len(needs) != 1 else ''} need{'s' if len(needs) == 1 else ''} "
                         f"you — first: {needs[0].title}.")
        limit = 3 if adhd else 8
        if not runs:
            head = "Nothing ran while you were away."
        else:
            head = "While you were away:"
        return {"reply": head + ("\n" + "\n".join(f"- {l}" for l in lines[-limit:]) if lines else ""),
                "runs": runs[-limit:], "needs_you": len(needs)}

    def _title(self, project_id: str) -> str:
        try:
            return self.app.projects.get(project_id).title
        except LookupError:
            return "A project"

    def _adhd(self, project_id: str = "") -> bool:
        try:
            return bool(self.app.interaction.effective(project_id).adhd_mode)
        except Exception:
            return False

    def _event(self, intent: Intent, kind: str, summary: str, *, weight: int, refs: dict | None = None) -> None:
        if not intent.project_id.startswith("prj_"):
            return
        try:
            self.app.history.events.append(project_id=intent.project_id, kind=kind, ref_kind="unattended",
                                           ref_id=intent.id, weight=weight, actor="verdell", system="unattended",
                                           summary=summary, search=f"{intent.words} {summary}",
                                           refs={"intent_id": intent.id, "action": intent.action, **(refs or {})})
        except Exception:
            log.exception("recording unattended history failed")


# ── words ────────────────────────────────────────────────────────────────────
def words(app, project_id: str, text: str) -> dict | None:
    """Chris's words about later in a project (or, with no project, the controls that make sense globally).
    Returns {"reply", ...} or None when the words are not about scheduled work."""
    from . import language
    service = app.unattended
    raw = " ".join((text or "").split())
    control = language.control(raw)
    if control is not None:
        kind, what = control
        if kind == "away":
            state = app.settings.get("home:state") or {}
            since = float(state.get("visit_since") or 0) or service.clock() - 86400
            return service.away(since, adhd=service._adhd(project_id))
        if kind == "list":
            rows = service.everything(project_id if project_id else None)
            if not rows:
                return {"reply": "Nothing is scheduled.", "scheduled": []}
            lines = [f"- {r['words']} — {r['next'] or r['state'].replace('_', ' ')}" +
                     (f" ({r['project']['name']})" if not project_id else "") for r in rows]
            return {"reply": "Scheduled:\n" + "\n".join(lines), "scheduled": rows}
        intent = service.find(project_id, what)
        if intent is None:
            return {"reply": "I couldn't find that in what's scheduled."}
        if kind == "cancel":
            service.cancel(intent.id)
            return {"reply": f"Cancelled: {service.describe(intent)}."}
        if kind == "pause":
            service.pause(intent.id)
            return {"reply": f"Paused: {service.describe(intent)}."}
        if kind == "resume":
            service.resume(intent.id)
            return {"reply": f"Resumed: {service.describe(intent)}."}
        view = service.view(service.store.get(intent.id))
        if kind == "why":
            return {"reply": f"{service.describe(intent)}: {view['waiting_on'] or view['state'].replace('_', ' ')}."}
        return {"reply": f"{service.describe(intent)}: next {view['next'] or view['state'].replace('_', ' ')}."}
    if not (project_id or "").startswith("prj_"):
        return None
    request = language.read(raw, service.clock())
    if request is None:
        if language.ambiguous_timing(raw):
            _shadow(app, project_id, raw)
        return None
    if isinstance(request, language.Clarify):
        return {"reply": request.question, "clarify": True}
    try:
        intent = service.create(project_id, request, words=raw)
    except ValueError as exc:
        return {"reply": str(exc)}
    view = service.view(intent)
    tail = {READ: " I'll only tell you if something breaks." if request.notify == "failures" and request.action == CHECK
            else "", CONTINUE: "", REPAIR: " If it fails, I'll fix only what fails, with a proven change.",
            CHANGE: " If it needs a decision from you, it stops and asks."}.get(request.scope, "")
    label = request.label[:1].lower() + request.label[1:] if request.label else "when it's ready"
    when = view["next"] if request.when else label
    return {"reply": f"Scheduled — {when}: {request.work_text or raw}.{tail}", "scheduled": view}


def _shadow(app, project_id: str, text: str) -> None:
    """Whether a decision provider reads these words as scheduling, recorded beside the rule's "not scheduled". Never acted on."""
    try:
        from ..steering.engine import safely
        safely(getattr(app, "decisions", None), "schedule_intent", {"message": text[:600]},
               origin="unattended.words", project_id=project_id, subject=text[:120], authority={"_kind": "now"})
    except Exception:
        pass
