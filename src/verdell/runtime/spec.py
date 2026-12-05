"""What Verdell asks a runtime to execute. Runtime-neutral: no runtime types appear here."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ..collective import ToolPolicy
from ..routing import ResolvedRoute


@dataclass(frozen=True, slots=True)
class ExecutionSpec:
    execution_id: str
    session_id: str
    segment_seq: int
    project_id: str
    member_id: str
    route: ResolvedRoute
    system_prompt: str
    #: The user-side message that starts this segment: the objective on a fresh start, the human's
    #: resume direction when continuing.
    message: str
    tool_policy: ToolPolicy
    workspace: Path
    resume: bool = False
    max_iterations: int = 24
    #: Data-plane steers recorded while the execution was not running; queued before the segment starts.
    queued_steers: tuple[str, ...] = field(default_factory=tuple)
    #: Execution environment overrides chosen in Settings (e.g. a container backend). Empty = local.
    environment: dict = field(default_factory=dict)
    #: Local image files attached to the message (the model must accept images; Verdell checks before asking).
    images: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class RunResult:
    completed: bool
    interrupted: bool
    final_text: str
    error: str = ""
    #: Optional provider usage/cost if the runtime exposes it. Never required for provenance.
    usage: dict = field(default_factory=dict)
    #: The runtime's own verdict on a failed call when it has one (``failure_reason``, ``failure_retryable``). Verdell
    #: classifies from it and the error text (see verdell.resilience).
    failure: dict = field(default_factory=dict)


class ExecutionObserver(Protocol):
    def tool_started(self, tool_call_id: str, executed_tool: str, args: dict) -> None: ...

    def tool_completed(self, tool_call_id: str, executed_tool: str, args: dict) -> None: ...

    # Optional: ``activity(text)`` receives a plain-language description of what is happening now.


class RunHandle(Protocol):
    def steer(self, text: str) -> bool: ...

    def interrupt(self, reason: str) -> bool: ...

    def wait(self, timeout: float | None = None) -> RunResult | None: ...
