"""Council: a bounded discussion Chris explicitly convenes.

Council is user-invoked only. Nothing in Verdell convenes one on its own, and it is never an error-handling
or escalation path. One round: each chosen Collective member answers the question once, in their own
identity and on their own route, through Hermes; then Verdell synthesizes a recommendation. A follow-up
round carries the previous recommendation forward. Members deliberate here; they do not act (no tools
beyond reading Canon and project work).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..access import COUNCIL_CAPABILITIES
from ..collective import ToolPolicy
from ..executions import ExecutionState, WorkKind
from ..identity import VERDELL_ID
from ..ids import new_id
from ..orchestration import LaunchPlan
from ..storage import Database

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_councils (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          question TEXT NOT NULL,
          member_ids_json TEXT NOT NULL,
          previous_id TEXT NOT NULL,
          status TEXT NOT NULL,
          recommendation TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS app_council_messages (
          id TEXT PRIMARY KEY,
          council_id TEXT NOT NULL,
          speaker_id TEXT NOT NULL,
          kind TEXT NOT NULL,
          body TEXT NOT NULL,
          created_at REAL NOT NULL
        )
    """),
)

COUNCIL_POLICY = ToolPolicy("council", COUNCIL_CAPABILITIES)


@dataclass
class CouncilRecord:
    id: str
    project_id: str
    question: str
    member_ids: list[str]
    previous_id: str
    status: str
    recommendation: str
    created_at: float
    messages: list[dict] = field(default_factory=list)


class CouncilService:
    def __init__(self, app) -> None:
        self.app = app
        self._db: Database = app.db
        self._db.migrate("councils", _SCHEMA_VERSION, _MIGRATIONS)

    def convene(self, *, project_id: str, question: str, member_ids: list[str], previous_id: str = "",
                wait: float = 0.0) -> dict:
        import json
        project = self.app.projects.get(project_id)
        question = (question or "").strip()
        if not question:
            raise ValueError("a Council needs a question")
        members = [self.app.members.get(mid) for mid in dict.fromkeys(member_ids)]
        if len(members) < 2:
            raise ValueError("a Council needs at least two members")
        council_id = new_id("council")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_councils VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (council_id, project.id, question, json.dumps([m.id for m in members]), previous_id or "",
                          "considering", "", now, now))
        thread = threading.Thread(target=self._run, args=(council_id,), name=f"verdell-council-{council_id}",
                                  daemon=True)
        thread.start()
        if wait:
            thread.join(wait)
        return self.view(council_id)

    def _run(self, council_id: str) -> None:
        record = self._get(council_id)
        project = self.app.projects.get(record.project_id)
        previous = self._get(record.previous_id) if record.previous_id else None
        runs = []
        for member_id in record.member_ids:
            member = self.app.members.get(member_id)
            try:
                route = self.app.route_resolver.resolve(member, project.id, role="reviewer")
            except Exception as exc:
                self._message(council_id, member.id, "absent", f"{member.name} could not join: {exc}")
                continue
            workspace = project.workspace
            execution = self.app.executions.create(
                project_id=project.id, member_id=member.id, objective_id="", handoff_id="",
                tool_policy=COUNCIL_POLICY.as_dict(), workspace=str(workspace), kind=WorkKind.COUNCIL.value,
                title=f"Council: {record.question[:80]}")
            autonomy = self.app.work.autonomy(project.id)
            prompt = self.app.work.member_prompt(member, project, autonomy, workspace=Path(workspace), roots=(),
                                                 background=False)
            message = ("Chris convened a Council of the Collective and asked:\n\n" + record.question +
                       ("\n\nThe previous round recommended:\n" + previous.recommendation if previous and
                        previous.recommendation else "") +
                       "\n\nGive your own perspective in character, in a few short paragraphs. Disagree where you "
                       "genuinely do. End with the one thing you would do.")
            plan = LaunchPlan(member_id=member.id, project_id=project.id, route=route, system_prompt=prompt,
                              message=message, policy=COUNCIL_POLICY, workspace=Path(workspace), max_iterations=6)
            try:
                runs.append((member, self.app.runner.launch(execution, plan, resume=False)))
            except Exception as exc:
                self._message(council_id, member.id, "absent", f"{member.name} could not join: {exc}")
        voices = []
        for member, running in runs:
            outcome = running.wait(600)
            body = (outcome.final_text if outcome and outcome.state is ExecutionState.COMPLETED else "") or \
                   (f"({member.name} did not finish: {outcome.error if outcome else 'timed out'})")
            self._message(council_id, member.id, "perspective", body)
            voices.append(f"{member.name} ({member.role}):\n{body}")
        recommendation = ""
        if voices:
            try:
                text, _ = self.app.runner.complete_once(
                    scope_key=f"council-{council_id}", project_id=project.id, timeout=300, max_iterations=2,
                    system_prompt="You are Verdell, chairing a Council Chris convened. Synthesize the perspectives "
                                  "honestly: where they agree, where they disagree, and a clear recommendation. "
                                  "Do not invent positions nobody took.",
                    message=f"Question: {record.question}\n\n" + "\n\n".join(voices))
                recommendation = text.strip()
            except Exception as exc:
                recommendation = f"Verdell could not synthesize this round: {exc}"
            self._message(council_id, VERDELL_ID, "recommendation", recommendation)
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_councils SET status = ?, recommendation = ?, updated_at = ? WHERE id = ?",
                         ("complete", recommendation, time.time(), council_id))
        self.app.attention.record_outcome(kind="council", title=f"Council: {record.question[:120]}",
                                          summary=recommendation[:600], project_id=project.id)

    def _message(self, council_id: str, speaker_id: str, kind: str, body: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_council_messages VALUES (?, ?, ?, ?, ?, ?)",
                         (new_id("message"), council_id, speaker_id, kind, body, time.time()))

    def _get(self, council_id: str) -> CouncilRecord:
        import json
        row = self._db.read_one("SELECT * FROM app_councils WHERE id = ?", (council_id,))
        if row is None:
            raise LookupError(council_id)
        messages = [dict(r) for r in self._db.read(
            "SELECT * FROM app_council_messages WHERE council_id = ? ORDER BY created_at", (council_id,))]
        return CouncilRecord(id=row["id"], project_id=row["project_id"], question=row["question"],
                             member_ids=json.loads(row["member_ids_json"]), previous_id=row["previous_id"],
                             status=row["status"], recommendation=row["recommendation"], created_at=row["created_at"],
                             messages=messages)

    def view(self, council_id: str) -> dict:
        record = self._get(council_id)
        name = self.app.work.name_of
        return {
            "id": record.id, "question": record.question, "status": record.status,
            "participants": [{"id": mid, "name": name(mid)} for mid in record.member_ids],
            "messages": [{"id": m["id"], "speaker": name(m["speaker_id"]), "body": m["body"], "kind": m["kind"]}
                         for m in record.messages],
            "recommendation": record.recommendation, "created_at": record.created_at,
        }

    def for_project(self, project_id: str) -> list[dict]:
        rows = self._db.read("SELECT id FROM app_councils WHERE project_id = ? ORDER BY created_at DESC", (project_id,))
        return [self.view(r["id"]) for r in rows]
