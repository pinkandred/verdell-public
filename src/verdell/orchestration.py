"""Running members' work on the runtime.

The runner is the one path from "this identity does this work" to a runtime execution:

    member (or Verdell) + work meaning
      → RouteResolver      (which model voices the member here)
      → context            (what the member is shown)
      → ExecutionRecord    (durable: who, what, under which grant)
      → ExecutionSpec      (runtime-neutral)
      → runtime backend    (Hermes: the agent loop, tools, sessions)
      → Verdell tools bound through the bridge

Human direction reaches a running execution through a durable inbox (``exec_directions``), so a
steer or interrupt issued from another process is recorded with its author before it is applied,
and its delivery is reconciled against the runtime transcript afterwards.

The runner does not decide what happens after work finishes. It tells its listeners (the work service)
and they decide: capture, retry, vary, hand off, or ask Chris.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .access import Root
from .artifacts.models import ArtifactContract
from .collective import ToolPolicy
from .executions import Author, DirectionKind, DirectionStatus, ExecutionRecord, ExecutionState, WorkKind
from .identity import VERDELL_ID, VERDELL_TOOL_POLICY
from .routing import ResolvedRoute
from .runtime.bridge import BRIDGE, ExecutionBinding
from .runtime.spec import ExecutionSpec, RunResult

STEER_PREFIX = "[Verdell direction from {author}]"
RESUME_PREFIX = "[Verdell resume direction from {author}]"

#: Identifies this process as the owner of executions it starts (for restart recovery).
PROCESS_OWNER = f"{os.getpid()}:{int(time.time())}"

log = logging.getLogger("verdell.orchestration")


@dataclass(frozen=True, slots=True)
class ExecutionOutcome:
    execution_id: str
    state: ExecutionState
    segment_seq: int
    final_text: str
    error: str
    usage: dict = None
    #: The runtime's verdict on a failed run, when it gave one (see verdell.resilience).
    failure: dict = None


@dataclass
class LaunchPlan:
    """Everything one runtime segment needs, decided by Verdell."""

    member_id: str
    project_id: str
    route: ResolvedRoute
    system_prompt: str
    message: str
    policy: ToolPolicy
    workspace: Path
    roots: tuple[Root, ...] = ()
    max_iterations: int | None = None
    contract: ArtifactContract = field(default_factory=lambda: ArtifactContract(purpose="work"))
    palette: tuple[str, ...] = ()
    reference_ids: tuple[str, ...] = ()
    visible_ids: tuple[str, ...] = ()
    handoff_id: str = ""
    read_outside: bool = False
    consequential: bool = False
    opaque_scripts: bool = False
    environment: dict = field(default_factory=dict)
    author: str = "human:chris"
    images: tuple[str, ...] = ()
    provenance_extra: dict = field(default_factory=dict)
    #: Where the work comes from ("desktop", "mobile"): the lineage verdell.screen reads.
    origin: str = "desktop"


class _Observer:
    def __init__(self, executions, execution_id: str, seq: int) -> None:
        self._executions, self._execution_id, self._seq = executions, execution_id, seq

    def tool_started(self, tool_call_id: str, executed_tool: str, args: dict) -> None:
        self._executions.record_tool_event(self._execution_id, self._seq, "start", tool_call_id, executed_tool, args)

    def tool_completed(self, tool_call_id: str, executed_tool: str, args: dict) -> None:
        self._executions.record_tool_event(self._execution_id, self._seq, "complete", tool_call_id, executed_tool, args)

    def activity(self, text: str) -> None:
        try:
            self._executions.set_activity(self._execution_id, text)
        except Exception:
            pass


class RunningExecution:
    POLL_SECONDS = 0.1

    def __init__(self, app, record: ExecutionRecord, seq: int, handle, binding: ExecutionBinding) -> None:
        self.app, self.record, self.segment_seq, self._handle, self._binding = app, record, seq, handle, binding
        self._outcome: ExecutionOutcome | None = None
        self._finished = threading.Event()
        app.runner.live[record.id] = self
        self._thread = threading.Thread(target=self._supervise, name=f"verdell-supervise-{record.id}", daemon=True)
        self._thread.start()

    @property
    def execution_id(self) -> str:
        return self.record.id

    @property
    def binding(self) -> ExecutionBinding:
        return self._binding

    def steer(self, text: str, author: Author):
        return self.app.executions.add_direction(self.record.id, DirectionKind.STEER, author, text)

    def interrupt(self, reason: str, author: Author):
        return self.app.executions.add_direction(self.record.id, DirectionKind.INTERRUPT, author, reason)

    def wait(self, timeout: float | None = None) -> ExecutionOutcome | None:
        self._finished.wait(timeout)
        return self._outcome

    @property
    def done(self) -> bool:
        return self._finished.is_set()

    # ── supervision ──────────────────────────────────────────────────────────
    def _supervise(self) -> None:
        executions = self.app.executions
        try:
            while not self._handle.done:
                self._apply_pending()
                time.sleep(self.POLL_SECONDS)
            result: RunResult = self._handle.wait()
            self._apply_pending()  # anything that arrived as the run ended is failed, not silently dropped
            state = (ExecutionState.INTERRUPTED if result.interrupted else
                     ExecutionState.COMPLETED if result.completed else ExecutionState.FAILED)
            executions.close_segment(self.record.id, self.segment_seq, state.value)
            if result.usage:
                executions.set_segment_usage(self.record.id, self.segment_seq, result.usage)
                try:
                    self.app.usage.record(self.record.id, result.usage)
                except Exception:  # accounting never changes how a run ended
                    log.exception("recording usage for %s failed", self.record.id)
            self._reconcile(result)
            from .resilience.failures import redact
            executions.set_state(self.record.id, state, summary=result.final_text[:4000] or redact(result.error))
            executions.set_activity(self.record.id, "")
            self._outcome = ExecutionOutcome(self.record.id, state, self.segment_seq, result.final_text, result.error,
                                            result.usage, getattr(result, "failure", None) or {})
        except Exception as exc:  # supervision must never leave a run marked running forever
            executions.set_state(self.record.id, ExecutionState.FAILED, summary=f"supervision failed: {exc}")
            self._outcome = ExecutionOutcome(self.record.id, ExecutionState.FAILED, self.segment_seq, "", str(exc), {})
        finally:
            BRIDGE.unbind(self.record.id)
            if self.app.runner.live.get(self.record.id) is self:
                self.app.runner.live.pop(self.record.id, None)
            if self._outcome is not None:
                self.app.runner.notify_finished(self, self._outcome)
            self._finished.set()

    def _apply_pending(self) -> None:
        executions = self.app.executions
        for direction in executions.directions(self.record.id, status=DirectionStatus.PENDING):
            if direction.kind is DirectionKind.RESUME:
                continue
            if self._handle.done:
                executions.mark_direction(direction.id, DirectionStatus.FAILED, segment_seq=self.segment_seq,
                                          evidence="execution was no longer running")
                continue
            if direction.kind is DirectionKind.STEER:
                ok = self._handle.steer(f"{STEER_PREFIX.format(author=direction.author)} {direction.text}")
            else:
                ok = self._handle.interrupt(direction.text or f"interrupt by {direction.author}")
            executions.mark_direction(direction.id, DirectionStatus.APPLIED if ok else DirectionStatus.FAILED,
                                      segment_seq=self.segment_seq)

    def _reconcile(self, result: RunResult) -> None:
        executions, backend = self.app.executions, self.app.backend
        transcript = backend.transcript(self.record.hermes_session_id)
        # Hermes delivers a steer as a user turn, or folds it into a tool result at a tool boundary.
        user_rows = [r for r in transcript if r["role"] in ("user", "tool")]
        for direction in executions.directions(self.record.id, status=DirectionStatus.APPLIED):
            if direction.segment_seq != self.segment_seq:
                continue
            if direction.kind is DirectionKind.INTERRUPT:
                if result.interrupted:
                    executions.mark_direction(direction.id, DirectionStatus.DELIVERED, evidence="runtime reported the run interrupted")
                continue
            row = next((r for r in user_rows if direction.text in str(r["content"])), None)
            if row is not None:
                executions.mark_direction(direction.id, DirectionStatus.DELIVERED,
                                          evidence=f"hermes session {self.record.hermes_session_id} message {row['id']}")


class ExecutionRunner:
    def __init__(self, app) -> None:
        self.app = app
        #: Executions this process is running now, by execution id.
        self.live: dict[str, RunningExecution] = {}
        self._listeners: list = []

    def on_finished(self, listener) -> None:
        """``listener(running, outcome)``; called in the supervising thread before waiters wake."""
        self._listeners.append(listener)

    def notify_finished(self, running: RunningExecution, outcome: ExecutionOutcome) -> None:
        for listener in list(self._listeners):
            try:
                listener(running, outcome)
            except Exception:
                import logging
                logging.getLogger("verdell.runner").exception("finish listener failed for %s", running.execution_id)

    # ── generic launch (every kind of work) ──────────────────────────────────
    def launch(self, record: ExecutionRecord, plan: LaunchPlan, *, resume: bool) -> RunningExecution:
        app = self.app
        if record.id in self.live:
            raise ValueError(f"{record.id} is already running")
        seq = app.executions.open_segment(record.id, plan.route.snapshot())
        binding = ExecutionBinding(
            execution_id=record.id, project_id=plan.project_id or record.project_id, member_id=plan.member_id,
            session_id=record.hermes_session_id, segment_seq=seq, route_snapshot=plan.route.snapshot(),
            workspace=Path(plan.workspace), tool_policy=plan.policy, contract=plan.contract, palette=plan.palette,
            reference_artifact_ids=tuple(plan.reference_ids), handoff_id=plan.handoff_id, services=app,
            visible_artifact_ids=set(plan.visible_ids),
            created_artifact_ids=[a.id for a in app.ledger.list_execution(record.id)],
            roots=tuple(plan.roots), read_outside_workspace=plan.read_outside,
            consequential_actions=plan.consequential, kind=record.kind, piece_id=record.piece_id,
            author=plan.author, allow_opaque_scripts=plan.opaque_scripts,
            provenance_extra=dict(plan.provenance_extra), origin=plan.origin,
        )
        binding.approved_commands.update(app.work.approved_commands(record.id))
        queued = []
        for direction in app.executions.directions(record.id, status=DirectionStatus.PENDING, kind=DirectionKind.STEER):
            queued.append(f"{STEER_PREFIX.format(author=direction.author)} {direction.text}")
            app.executions.mark_direction(direction.id, DirectionStatus.APPLIED, segment_seq=seq)
        spec_kwargs = {}
        if plan.max_iterations is not None:
            spec_kwargs["max_iterations"] = plan.max_iterations
        spec = ExecutionSpec(execution_id=record.id, session_id=record.hermes_session_id, segment_seq=seq,
                             project_id=binding.project_id, member_id=plan.member_id, route=plan.route,
                             system_prompt=plan.system_prompt, message=plan.message, tool_policy=plan.policy,
                             workspace=Path(plan.workspace), resume=resume, queued_steers=tuple(queued),
                             environment=dict(plan.environment), images=tuple(plan.images), **spec_kwargs)
        Path(plan.workspace).mkdir(parents=True, exist_ok=True)
        BRIDGE.bind(binding)
        app.executions.set_state(record.id, ExecutionState.RUNNING)
        app.executions.update_fields(record.id, owner=PROCESS_OWNER)
        try:
            handle = app.backend.start(spec, _Observer(app.executions, record.id, seq))
        except Exception:
            BRIDGE.unbind(record.id)
            app.executions.close_segment(record.id, seq, "failed-to-start")
            app.executions.set_state(record.id, ExecutionState.FAILED)
            raise
        return RunningExecution(app, app.executions.get(record.id), seq, handle, binding)

    # ── legacy contract objectives (proof, handoff) ──────────────────────────
    def start(self, *, member_id: str, objective_id: str, handoff_id: str = "",
              route_override: str | None = None, max_iterations: int | None = None,
              direction: str = "", role: str = "") -> RunningExecution:
        app = self.app
        member = app.members.get(member_id)
        objective = app.projects.get_objective(objective_id)
        project = app.projects.get(objective.project_id)
        route = app.route_resolver.resolve(member, project.id, override_route_id=route_override, role=role)
        context = app.context.resolve(member_id=member.id, objective_id=objective.id, handoff_id=handoff_id)
        record = app.executions.create(project_id=project.id, member_id=member.id, objective_id=objective.id,
                                       handoff_id=handoff_id, tool_policy=member.tool_policy.as_dict(),
                                       workspace=str(project.workspace))
        message = context.task_message()
        if direction.strip():
            message = f"{message}\n\nChris:\n{direction.strip()}"
        return self._launch_objective(record, member, project, objective, route, context, message=message,
                                      resume=False, max_iterations=max_iterations)

    def resume(self, execution_id: str, *, message: str, author: Author,
               route_override: str | None = None) -> RunningExecution:
        app = self.app
        record = app.executions.get(execution_id)
        if record.state not in (ExecutionState.INTERRUPTED, ExecutionState.COMPLETED, ExecutionState.FAILED):
            raise ValueError(f"{execution_id} is {record.state.value}; only interrupted, completed, or failed executions resume")
        if record.kind != WorkKind.OBJECTIVE.value:
            return app.work.resume(execution_id, message, str(author))
        member = app.members.get(record.member_id)
        objective = app.projects.get_objective(record.objective_id)
        project = app.projects.get(record.project_id)
        route = app.route_resolver.resolve(member, project.id, override_route_id=route_override)
        context = app.context.resolve(member_id=member.id, objective_id=objective.id, handoff_id=record.handoff_id)
        direction = app.executions.add_direction(record.id, DirectionKind.RESUME, author, message)
        text = f"{RESUME_PREFIX.format(author=author)} {message}"
        running = self._launch_objective(record, member, project, objective, route, context, message=text,
                                         resume=True, max_iterations=None)
        app.executions.mark_direction(direction.id, DirectionStatus.APPLIED, segment_seq=running.segment_seq)
        return running

    def _launch_objective(self, record, member, project, objective, route, context, *, message: str, resume: bool,
                          max_iterations: int | None = None) -> RunningExecution:
        plan = LaunchPlan(
            member_id=member.id, project_id=project.id, route=route, system_prompt=context.system_prompt(),
            message=message, policy=member.tool_policy, workspace=project.workspace, max_iterations=max_iterations,
            contract=objective.contract, palette=project.direction.palette,
            reference_ids=objective.reference_artifact_ids, visible_ids=tuple(context.visible_artifact_ids),
            handoff_id=record.handoff_id,
        )
        return self.launch(record, plan, resume=resume)

    # ── Verdell conversation and structured completions ──────────────────────
    def start_verdell(self, *, scope_key: str, text: str, project_id: str = "",
                      max_iterations: int | None = 8, role: str = "conversation") -> RunningExecution:
        """Front-door Verdell conversation. No Collective member and no project are required."""
        return self.app.work.start_conversation_turn(scope_key=scope_key, text=text, project_id=project_id,
                                                     role=role)

    def resume_verdell(self, execution_id: str, *, message: str, author: Author,
                       project_id: str = "", role: str = "conversation",
                       max_iterations: int | None = 8) -> RunningExecution:
        return self.app.work.resume(execution_id, message, str(author), raw=True)

    def complete_once(self, *, scope_key: str, system_prompt: str, message: str,
                      project_id: str = "", role: str = "conversation",
                      timeout: float = 90, max_iterations: int = 1, route: ResolvedRoute | None = None,
                      images: tuple[str, ...] = (), policy: ToolPolicy | None = None, member_id: str = "",
                      workspace: Path | None = None) -> tuple[str, dict]:
        """One-shot structured completion (the conversation route unless a route is given). Isolated from chat
        history; no tools unless ``policy`` grants some (crystallization's web research grants only web search).
        ``images`` are attached to the message for a route whose model accepts images."""
        policy = policy or VERDELL_TOOL_POLICY
        app = self.app
        route = route or app.route_resolver.resolve(None, project_id, role=role)
        workspace = workspace or app.data_dir / "conversations" / "structured" / scope_key
        member_id = member_id or VERDELL_ID
        workspace.mkdir(parents=True, exist_ok=True)
        record = app.executions.create(
            project_id=f"eval:{scope_key}", member_id=member_id, objective_id="",
            handoff_id="", tool_policy=policy.as_dict(), workspace=str(workspace),
            kind=WorkKind.STRUCTURED.value,
        )
        plan = LaunchPlan(member_id=member_id, project_id=record.project_id, route=route,
                          system_prompt=system_prompt, message=message, policy=policy,
                          workspace=workspace, max_iterations=max_iterations,
                          contract=ArtifactContract(purpose="conversation"), images=tuple(images))
        running = self.launch(record, plan, resume=False)
        outcome = running.wait(timeout)
        if outcome is None:
            running.interrupt("structured wait timeout", Author("system", "verdell-app"))
            outcome = running.wait(15)
        text = (outcome.final_text if outcome else "") or ""
        if outcome is not None and outcome.error and not text.strip():
            text = outcome.error
        failed = outcome.error if outcome is not None else "it did not finish in time"
        return text, {**route.snapshot(), "execution_id": record.id,
                      **({"error": failed} if failed and not (outcome and outcome.final_text) else {})}
