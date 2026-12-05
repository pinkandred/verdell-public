"""Binds runtime tool calls to the Verdell execution that made them.

When the runtime invokes a Verdell tool, or asks Verdell's inline hook whether a tool call may proceed, it
passes the task id it was given (the Verdell execution id) and its session id. The bridge looks up that
execution's binding and routes the call to the Verdell services that own it. Temporary helper agents the
runtime spawns inside an execution get their own task and session ids; the runtime announces them, and the
bridge aliases the helper's session to its parent execution so helpers stay inside the same grant and roots.

Runtime-neutral: no runtime imports. The runtime adapter supplies the few runtime facts the bridge needs
(which tools take paths, which run commands, how the runtime classifies a dangerous command).
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..access import Root, check_path, folder_to_request
from ..artifacts.models import ArtifactContract
from ..collective import ToolPolicy


@dataclass
class ExecutionBinding:
    execution_id: str
    project_id: str
    member_id: str
    session_id: str
    segment_seq: int
    route_snapshot: dict
    workspace: Path
    tool_policy: ToolPolicy
    contract: ArtifactContract
    palette: tuple[str, ...]
    reference_artifact_ids: tuple[str, ...]
    handoff_id: str
    #: Services of the owning Verdell app (so several apps can share one process, e.g. in tests).
    services: Any
    visible_artifact_ids: set[str] = field(default_factory=set)
    created_artifact_ids: list[str] = field(default_factory=list)
    consumed_tool_call_ids: set[str] = field(default_factory=set)
    #: What the runtime actually ran (post-alias). Empty means unobserved, not "same as requested".
    actual_provider: str = ""
    actual_model: str = ""
    #: Folders beyond the workspace this execution may use.
    roots: tuple[Root, ...] = ()
    read_outside_workspace: bool = False
    consequential_actions: bool = False
    #: Exact commands Chris approved for this execution.
    approved_commands: set[str] = field(default_factory=set)
    #: Inline scripts the runtime flags only as uninspectable may run.
    allow_opaque_scripts: bool = False
    kind: str = ""
    piece_id: str = ""
    author: str = "human:chris"
    #: Verdell meaning every output of this execution carries (e.g. the work piece and objective it serves).
    provenance_extra: dict = field(default_factory=dict)
    #: Where this segment's work comes from ("desktop", "mobile"); see verdell.presence.
    origin: str = "desktop"


class Bridge:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bindings: dict[str, ExecutionBinding] = {}
        self._session_alias: dict[str, str] = {}  # helper session id -> parent session id
        #: runtime file tool name -> the argument holding its path; supplied by the runtime adapter.
        self.file_path_args: dict[str, str] = {}
        #: runtime file tools that write.
        self.write_tools: frozenset[str] = frozenset()
        #: runtime tools that run a shell command -> the argument holding the command.
        self.command_args: dict[str, str] = {}
        #: runtime classifier: command -> (dangerous, description).
        self.dangerous_command: Callable[[str], tuple[bool, str]] = lambda command: (False, "")

    def bind(self, binding: ExecutionBinding) -> None:
        with self._lock:
            self._bindings[binding.execution_id] = binding

    def unbind(self, execution_id: str) -> None:
        with self._lock:
            binding = self._bindings.pop(execution_id, None)
            if binding is not None:
                for child in [c for c, p in self._session_alias.items() if p == binding.session_id]:
                    self._session_alias.pop(child, None)

    def get(self, task_id: str | None) -> ExecutionBinding | None:
        with self._lock:
            return self._bindings.get(task_id or "")

    def alias_session(self, child_session_id: str | None, parent_session_id: str | None) -> None:
        if child_session_id and parent_session_id:
            with self._lock:
                self._session_alias[str(child_session_id)] = str(parent_session_id)

    def resolve(self, task_id: str | None, session_id: str | None) -> ExecutionBinding | None:
        """The binding for a call from an execution or from a helper spawned inside one."""
        with self._lock:
            binding = self._bindings.get(task_id or "")
            if binding is not None:
                return binding
            session = session_id or ""
            for _ in range(8):  # helpers may spawn helpers
                for candidate in self._bindings.values():
                    if candidate.session_id == session:
                        return candidate
                session = self._session_alias.get(session, "")
                if not session:
                    return None
        return None

    def running_bindings(self) -> list[ExecutionBinding]:
        with self._lock:
            return list(self._bindings.values())

    def dispatch(self, tool_name: str, args: dict, *, task_id: str | None, session_id: str | None) -> str | dict:
        binding = self.resolve(task_id, session_id)
        if binding is None:
            return json.dumps({"error": f"{tool_name} is only available inside a Verdell execution"})
        handler: Callable = binding.services.tool_handler(tool_name)
        from ..presence import ORIGIN
        token = ORIGIN.set(binding.origin)  # work a tool starts inherits the origin of the work that called it
        try:
            result = handler(binding, args or {}, executed_tool=tool_name, session_id=session_id or "")
            if isinstance(result, dict) and result.get("_multimodal") is True:
                return result  # the runtime's multimodal tool-result envelope (an image the member looks at)
            return json.dumps(result, default=str)
        except (PermissionError, LookupError, ValueError) as exc:
            return json.dumps({"error": f"{type(exc).__name__}: {exc}"})
        finally:
            ORIGIN.reset(token)

    def check_tool_call(self, tool_name: str, args: dict, *, task_id: str | None,
                        session_id: str | None = None) -> str | None:
        """Inline gate for runtime tools. Fast; returns a refusal message, or None to allow.

        Calls outside a Verdell execution are not Verdell's to judge.
        """
        binding = self.resolve(task_id, session_id)
        if binding is None:
            return None
        args = args or {}
        guard = getattr(binding.services, "guard_tool", None)
        if guard is not None:
            # Verdell's own rules for Chris's screen and for active uploaded content; never waived by a grant.
            refused = guard(binding, tool_name, args, command_arg=self.command_args.get(tool_name))
            if refused:
                return refused
        path_arg = self.file_path_args.get(tool_name)
        if path_arg is not None:
            raw = str(args.get(path_arg) or ".")
            write = tool_name in self.write_tools
            decision = check_path(raw, workspace=binding.workspace, roots=binding.roots, write=write,
                                  read_outside=binding.read_outside_workspace)
            if decision.allowed:
                return None
            if decision.ask:
                folder = folder_to_request(raw, binding.workspace)
                try:
                    binding.services.access_requested(binding, folder=folder, write=write, tool=tool_name)
                except Exception:
                    pass
                return (f"Not yet permitted: {decision.reason}. Verdell has asked Chris whether this work may "
                        f"{'change' if write else 'read'} {folder}. Do not try to reach it another way; continue "
                        "with what you can do inside the workspace, and say what is waiting on Chris.")
            return f"Refused: {decision.reason}."
        command_arg = self.command_args.get(tool_name)
        if command_arg is not None:
            command = str(args.get(command_arg) or "")
            if not command.strip() or binding.consequential_actions or command in binding.approved_commands:
                return None
            dangerous, description = self.dangerous_command(command)
            if not dangerous:
                return None
            if binding.allow_opaque_scripts and description.startswith("script execution via"):
                return None
            try:
                binding.services.approval_requested(binding, tool=tool_name, command=command, description=description)
            except Exception:
                pass
            return (f"Waiting on Chris: this command is flagged as high-consequence ({description}). Verdell has "
                    "asked Chris to approve it. Do not run an equivalent command another way; continue with other "
                    "parts of the work and report that this step is waiting for approval.")
        return None


BRIDGE = Bridge()
