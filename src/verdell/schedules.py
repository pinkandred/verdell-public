"""Schedules: Verdell meaning over Hermes cron.

Hermes cron is the scheduler. It parses the schedule, stores the job, decides when it is due, keeps run
history, and survives restarts. Verdell does not tick, compute next runs, or keep its own timer.

A Verdell schedule records what the schedule *means*: its purpose in Chris's words, the self-contained
instructions, who does the work (Verdell or a Collective member), and the project it belongs to, if any.
Each Hermes job runs a small Verdell-managed script; when Hermes fires it, the script asks this Verdell
process to run the work, so a scheduled run keeps its member identity, route, grants, workspace
confinement and artifact capture exactly like any other Verdell work.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime

from .executions import Author, ExecutionState, WorkKind
from .ids import new_id
from .storage import Database

ACTIVE = "active"
PAUSED = "paused"
COMPLETED = "completed"
DELETED = "deleted"

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_schedules (
          id TEXT PRIMARY KEY,
          hermes_job_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          title TEXT NOT NULL,
          instructions TEXT NOT NULL,
          when_text TEXT NOT NULL,
          schedule_expr TEXT NOT NULL,
          status TEXT NOT NULL,
          created_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
    (2, """
        ALTER TABLE app_schedules ADD COLUMN conversation_id TEXT NOT NULL DEFAULT ''
    """),
)


class ScheduleInvalid(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Schedule:
    id: str
    hermes_job_id: str
    project_id: str
    member_id: str
    title: str
    instructions: str
    when_text: str
    schedule_expr: str
    status: str
    created_by: str
    created_at: float
    updated_at: float
    #: The conversation it was asked for in; each run reports back there.
    conversation_id: str = ""


class ScheduleStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("schedules", _SCHEMA_VERSION, _MIGRATIONS)

    def add(self, record: Schedule) -> Schedule:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_schedules VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (record.id, record.hermes_job_id, record.project_id, record.member_id, record.title,
                          record.instructions, record.when_text, record.schedule_expr, record.status,
                          record.created_by, record.created_at, record.updated_at, record.conversation_id))
        return self.get(record.id)

    def get(self, schedule_id: str) -> Schedule:
        row = self._db.read_one("SELECT * FROM app_schedules WHERE id = ?", (schedule_id,))
        if row is None:
            raise LookupError(schedule_id)
        return Schedule(**dict(row))

    def list(self, *, include_deleted: bool = False) -> list[Schedule]:
        sql = "SELECT * FROM app_schedules" + ("" if include_deleted else " WHERE status != 'deleted'")
        return [Schedule(**dict(r)) for r in self._db.read(sql + " ORDER BY created_at")]

    def update(self, schedule_id: str, **fields) -> Schedule:
        allowed = {"title", "instructions", "when_text", "schedule_expr", "status", "hermes_job_id", "member_id"}
        items = [(k, v) for k, v in fields.items() if k in allowed and v is not None]
        if items:
            sets = ", ".join(f"{k} = ?" for k, _ in items)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE app_schedules SET {sets}, updated_at = ? WHERE id = ?",
                             (*[v for _, v in items], time.time(), schedule_id))
        return self.get(schedule_id)


class ScheduleService:
    def __init__(self, app) -> None:
        self.app = app
        self.store = ScheduleStore(app.db)

    # ── lifecycle ────────────────────────────────────────────────────────────
    def create(self, *, title: str, instructions: str, when: str, when_text: str = "", member_id: str = "",
               project_id: str = "", repeat=None, created_by: str = "human:chris", conversation_id: str = "",
               once: bool = False) -> dict:
        title = " ".join((title or "").split())[:120] or "Scheduled work"
        instructions = (instructions or "").strip()
        when = one_time(when, when_text) if (once or _sounds_once(when_text)) else (when or "").strip()
        if not instructions:
            raise ScheduleInvalid("a schedule needs instructions for what to do")
        if not when:
            raise ScheduleInvalid("a schedule needs a time")
        autonomy = self.app.work.autonomy(project_id)
        if not autonomy.schedule:
            raise PermissionError("autonomy settings do not allow Verdell to create schedules")
        try:
            parsed = self.app.backend.cron_parse(when)
        except Exception as exc:
            raise ScheduleInvalid(f"Hermes could not read the schedule {when!r}: {exc}") from None
        schedule_id = new_id("schedule")
        repeat_n = int(repeat) if isinstance(repeat, (int, float)) and int(repeat) > 0 else None
        job = self.app.backend.cron_create(schedule_id=schedule_id, name=f"Verdell: {title}", schedule=when,
                                           repeat=repeat_n)
        now = time.time()
        record = self.store.add(Schedule(
            id=schedule_id, hermes_job_id=str(job["id"]), project_id=project_id or "",
            member_id=member_id or "verdell", title=title, instructions=instructions,
            when_text=(when_text or "").strip() or describe(parsed), schedule_expr=when, status=ACTIVE,
            created_by=created_by, created_at=now, updated_at=now, conversation_id=conversation_id))
        self.app.attention.record_outcome(kind="schedule", title=f"Scheduled: {record.title}",
                                          summary=f"{record.when_text}. {record.instructions[:300]}",
                                          project_id=record.project_id, member_id=record.member_id)
        return self.view(record)

    def update(self, schedule_id: str, *, title=None, instructions=None, when=None, when_text=None) -> dict:
        record = self.store.get(schedule_id)
        if when:
            try:
                parsed = self.app.backend.cron_parse(str(when))
            except Exception as exc:
                raise ScheduleInvalid(f"Hermes could not read the schedule {when!r}: {exc}") from None
            self.app.backend.cron_update(record.hermes_job_id, {"schedule": str(when)})
            when_text = when_text or describe(parsed)
        if title:
            self.app.backend.cron_update(record.hermes_job_id, {"name": f"Verdell: {title}"})
        record = self.store.update(schedule_id, title=(" ".join(str(title).split())[:120] if title else None),
                                   instructions=(str(instructions).strip() if instructions else None),
                                   schedule_expr=(str(when) if when else None),
                                   when_text=(str(when_text).strip() if when_text else None))
        return self.view(record)

    def pause(self, schedule_id: str) -> dict:
        record = self.store.get(schedule_id)
        self.app.backend.cron_pause(record.hermes_job_id)
        return self.view(self.store.update(schedule_id, status=PAUSED))

    def resume(self, schedule_id: str) -> dict:
        record = self.store.get(schedule_id)
        self.app.backend.cron_resume(record.hermes_job_id)
        return self.view(self.store.update(schedule_id, status=ACTIVE))

    def delete(self, schedule_id: str) -> None:
        record = self.store.get(schedule_id)
        self.app.backend.cron_remove(record.hermes_job_id, schedule_id)
        self.store.update(schedule_id, status=DELETED)

    def run_now(self, schedule_id: str) -> dict:
        """Ask Hermes to fire the job on its next tick (Hermes still decides; Verdell does not run it here)."""
        record = self.store.get(schedule_id)
        self.app.backend.cron_trigger(record.hermes_job_id)
        return self.view(record)

    # ── the fired run ────────────────────────────────────────────────────────
    def fire(self, schedule_id: str, *, timeout: float = 3000.0) -> dict:
        """Called by the Hermes-fired script. Runs the work through Verdell and reports a summary."""
        record = self.store.get(schedule_id)
        if record.status == DELETED:
            return {"ok": False, "summary": "This schedule was deleted in Verdell."}
        execution = self.app.work.start_task(
            title=record.title, instructions=record.instructions, member_id=record.member_id,
            project_id=record.project_id, kind=WorkKind.SCHEDULED.value, schedule_id=record.id,
            conversation_id=record.conversation_id, author=Author("system", "schedule").__str__(), autonomous=True)
        running = self.app.runner.live.get(execution.id)
        outcome = running.wait(timeout) if running is not None else None
        final = self.app.executions.get(execution.id)
        ok = final.state is ExecutionState.COMPLETED
        summary = final.summary or ("still running" if outcome is None else "")
        return {"ok": ok, "summary": summary[:4000], "state": final.state.value}

    # ── reading ──────────────────────────────────────────────────────────────
    def list(self, project_id: str | None = None) -> list[dict]:
        rows = self.store.list()
        if project_id is not None:
            rows = [r for r in rows if r.project_id == project_id]
        return [self.view(r) for r in rows]

    def find(self, name: str) -> Schedule:
        wanted = " ".join((name or "").split()).casefold()
        rows = self.store.list()
        for row in rows:
            if row.id == name or row.title.casefold() == wanted:
                return row
        partial = [r for r in rows if wanted and wanted in r.title.casefold()]
        if len(partial) == 1:
            return partial[0]
        raise LookupError(f"no schedule called {name!r}" if not partial else f"{name!r} matches several schedules")

    def view(self, record: Schedule) -> dict:
        job = {}
        try:
            job = self.app.backend.cron_get(record.hermes_job_id) or {}
        except Exception:
            job = {}
        status = record.status
        if status != DELETED and job:
            state = str(job.get("state") or "")
            if state == "completed":
                status = COMPLETED
            elif state == "paused":
                status = PAUSED
        elif status != DELETED and not job:
            status = COMPLETED if record.status != PAUSED else PAUSED
        runs = self.app.executions.for_schedule(record.id, limit=5)
        last = runs[0] if runs else None
        return {
            "id": record.id, "title": record.title, "when": record.when_text, "instructions": record.instructions,
            "status": status, "next_run": _human_time(job.get("next_run_at")) if status == ACTIVE else "",
            "next_run_at": job.get("next_run_at") or "", "last_run": _human_time(job.get("last_run_at")),
            "last_status": _last_status(job.get("last_status"), last),
            "last_result": (last.summary[:600] if last and last.summary else ""),
            "running": bool(last and last.state is ExecutionState.RUNNING),
            "member": self.app.work.name_of(record.member_id), "project_id": record.project_id,
            "project": self.app.work.project_title(record.project_id),
        }


_ONCE_WORDS = re.compile(r"^\s*(in\s+\d|in\s+(an?|one|a few|half)\b|tomorrow|tonight|later|this (morning|afternoon|"
                         r"evening)|next (monday|tuesday|wednesday|thursday|friday|saturday|sunday|week)|on \w+day\b|"
                         r"at \d)", re.I)


def _sounds_once(when_text: str) -> bool:
    """Chris's words describe one moment ('in 2 minutes', 'tomorrow morning'), not a repeat."""
    text = (when_text or "").strip()
    return bool(text) and not re.search(r"\b(every|each|daily|weekly|hourly|weekdays|until)\b", text, re.I) \
        and bool(_ONCE_WORDS.search(text))


def one_time(when: str, when_text: str = "") -> str:
    """A one-time schedule string. 'every 2m' asked for as a one-off becomes the delay '2m'."""
    value = (when or "").strip()
    match = re.fullmatch(r"every\s+(\d+\s*[smhd])", value, re.I)
    if match:
        return match.group(1).replace(" ", "")
    return value


def describe(parsed: dict) -> str:
    """Plain words for a Hermes schedule record, for when Chris's own words are not available."""
    kind = str(parsed.get("kind") or "")
    if kind == "interval":
        minutes = int(parsed.get("minutes") or 0)
        if minutes and minutes % 1440 == 0:
            days = minutes // 1440
            return "Every day" if days == 1 else f"Every {days} days"
        if minutes and minutes % 60 == 0:
            hours = minutes // 60
            return "Every hour" if hours == 1 else f"Every {hours} hours"
        return f"Every {minutes} minutes"
    if kind == "cron":
        return _describe_cron(str(parsed.get("expr") or ""))
    if kind == "once":
        return f"Once, {_human_time(parsed.get('run_at'))}"
    return str(parsed.get("display") or "On a schedule")


_DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


def _describe_cron(expr: str) -> str:
    parts = expr.split()
    if len(parts) != 5:
        return f"On schedule {expr}"
    minute, hour, dom, month, dow = parts
    if re.fullmatch(r"\d+", minute) and re.fullmatch(r"\d+", hour):
        clock = datetime(2000, 1, 1, int(hour), int(minute)).strftime("%-I:%M %p").replace(":00 ", " ")
        if dom == "*" and month == "*" and dow == "*":
            return f"Every day at {clock}"
        if dom == "*" and month == "*" and re.fullmatch(r"\d", dow):
            return f"Every {_DAYS[int(dow) % 7]} at {clock}"
        if dom == "*" and month == "*" and dow in ("1-5", "MON-FRI", "mon-fri"):
            return f"Every weekday at {clock}"
    return f"On schedule {expr}"


def _human_time(value) -> str:
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return str(value)
    now = datetime.now(moment.tzinfo)
    day = moment.date()
    if day == now.date():
        label = "today"
    elif (day - now.date()).days == 1:
        label = "tomorrow"
    elif (now.date() - day).days == 1:
        label = "yesterday"
    else:
        label = moment.strftime("%a %b %-d")
    return f"{label} at {moment.strftime('%-I:%M %p')}"


def _last_status(hermes_status, last) -> str:
    if last is not None and last.state is ExecutionState.RUNNING:
        return "running"
    if last is not None:
        return {"completed": "finished", "failed": "did not finish", "interrupted": "stopped"}.get(last.state.value,
                                                                                               last.state.value)
    return "" if not hermes_status else ("finished" if hermes_status == "ok" else "did not finish")
