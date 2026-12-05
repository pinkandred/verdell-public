"""The runtime Verdell's members work on: ``claude``, ``codex`` and ``agy``, headless, signed in as Chris.

A route whose ``api_mode`` is ``cli`` names one of these programs. Verdell starts it for one execution, hands it
Verdell's MCP server and only the tools the member's grant allows, and reads its event stream back into the same
execution record every runtime writes. Hermes is not on this path: no Hermes agent, session or credential is used.

:class:`VerdellRuntime` is the runtime the application holds. Routes with another ``api_mode`` still reach the
in-process adapter it extends; no member in the default roster has one.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from ..usage import agy_meter, codex_meter
from ..collective import Capability
from ..routing import Route
from .bridge import BRIDGE
from .cli_adapters import AGY_ALWAYS, COMMANDS, CliJob, Reader, canonical
from .gateway import GATEWAY, Grant
from .hermes_backend import COMMAND_ARGS, FILE_PATH_ARGS, READ_TOOL, WRITE_TOOLS, HermesBackend
from .spec import ExecutionObserver, ExecutionSpec, RunResult

CLI_MODE = "cli"
PROVIDERS = {"claude-cli": "claude", "codex-cli": "codex", "agy-cli": "agy"}
#: Verdell tools every command line execution is offered, whatever else its grant holds.
ALWAYS_TOOLS = ("verdell_canon", "verdell_handbook", "verdell_needs_you")
DEFAULT_TIMEOUT = 45 * 60
#: Never passed to a program: with one of these set it would bill an API key instead of Chris's sign-in.
_STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY",
                 "CODEX_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_BASE_URL", "OPENAI_BASE_URL")


def program_for(route: Route) -> str:
    return PROVIDERS.get((route.provider or "").strip().lower(), "")


def binary_for(program: str) -> str:
    override = os.environ.get(f"VERDELL_CLI_{program.upper()}", "").strip()
    if override:
        return override if Path(override).exists() else ""
    found = shutil.which(program)
    if found:
        return found
    home = Path.home()
    for candidate in (home / ".local/bin" / program, home / ".local/share/mise/command-wrappers/bin" / program):
        if candidate.exists():
            return str(candidate)
    return ""


def _environment() -> dict:
    return {k: v for k, v in os.environ.items()
            if k not in _STRIPPED_ENV and k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}


class VerdellRuntime(HermesBackend):
    # ── routes ───────────────────────────────────────────────────────────────
    @staticmethod
    def supports_route(route: Route) -> str | None:
        if route.api_mode != CLI_MODE:
            return HermesBackend.supports_route(route)
        program = program_for(route)
        if not program:
            return f"unknown command line provider {route.provider!r}"
        return None if binary_for(program) else f"the {program} program is not installed"

    @staticmethod
    def default_base_url(route: Route) -> str:
        if route.api_mode != CLI_MODE:
            return HermesBackend.default_base_url(route)
        return f"cli://{program_for(route)}" if program_for(route) else ""

    @staticmethod
    def runtime_secret(route: Route) -> str | None:
        if route.api_mode != CLI_MODE:
            return HermesBackend.runtime_secret(route)
        # The program holds its own sign-in; Verdell holds no secret. This only says the program is there.
        return "signed-in-program" if binary_for(program_for(route)) else ""

    @staticmethod
    def provider_supported(provider: str, api_mode: str) -> bool:
        if api_mode == CLI_MODE:
            return provider in PROVIDERS
        return HermesBackend.provider_supported(provider, api_mode)

    @staticmethod
    def native_vision(provider: str, model: str) -> bool:
        if (provider or "").strip().lower() in PROVIDERS:
            return True
        return HermesBackend.native_vision(provider, model)

    # ── execution ────────────────────────────────────────────────────────────
    def start(self, spec: ExecutionSpec, observer: ExecutionObserver):
        if spec.route.route.api_mode != CLI_MODE:
            return super().start(spec, observer)
        return CliRun(self, spec, observer)

    def cli_tool_names(self, policy) -> tuple[str, ...]:
        from ..studio_tools import ALL_TOOL_SCHEMAS
        granted = set(self.tools_for_capabilities(policy))
        if policy.capabilities:  # a grant of nothing (a structured completion) stays nothing
            granted.update(ALWAYS_TOOLS)
        return tuple(sorted(name for name in granted if name in ALL_TOOL_SCHEMAS))

    @staticmethod
    def tools_for_capabilities(policy) -> set[str]:
        from .hermes_backend import CAPABILITY_TOOLS
        return {tool for cap in policy.capabilities for tool in CAPABILITY_TOOLS.get(cap, ())}

    def _session_file(self, session_id: str) -> Path:
        return self.home / "cli-sessions" / f"{session_id}.json"

    def cli_session(self, session_id: str) -> dict:
        try:
            return json.loads(self._session_file(session_id).read_text())
        except (OSError, ValueError):
            return {}

    def save_cli_session(self, session_id: str, data: dict) -> None:
        path = self._session_file(session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def transcript(self, session_id: str) -> list[dict]:
        stored = self.cli_session(session_id)
        if stored:
            return stored.get("messages", [])
        if not self.configured:
            return []
        return super().transcript(session_id)


class CliRun:
    """One program, one execution segment."""

    def __init__(self, backend: VerdellRuntime, spec: ExecutionSpec, observer: ExecutionObserver) -> None:
        self.backend, self.spec, self._observer = backend, spec, observer
        self._done = threading.Event()
        self._result: RunResult | None = None
        self._process: subprocess.Popen | None = None
        self._interrupted = ""
        self._unchecked = ""
        self._gate_calls = 0
        self.program = program_for(spec.route.route)
        binding = BRIDGE.get(spec.execution_id)
        if binding is None:
            raise RuntimeError("a command line run needs its execution binding")
        self._binding = binding
        if not BRIDGE.file_path_args:
            BRIDGE.file_path_args, BRIDGE.write_tools = dict(FILE_PATH_ARGS), frozenset(WRITE_TOOLS)
            BRIDGE.command_args, BRIDGE.dangerous_command = dict(COMMAND_ARGS), HermesBackend.dangerous_command
        stored = backend.cli_session(spec.session_id)
        resume_id = stored.get("native_id", "") if spec.resume and stored.get("program") == self.program else ""
        self._messages = list(stored.get("messages", [])) if spec.resume else []
        message = "\n\n".join([spec.message, *spec.queued_steers])
        if spec.resume and not resume_id and self._messages:
            earlier = "\n\n".join(f"{m['role']}: {m['content']}" for m in self._messages[-6:])
            message = f"Earlier in this work:\n{earlier}\n\nNow:\n{message}"

        from ..studio_tools import ALL_TOOL_SCHEMAS
        names = backend.cli_tool_names(spec.tool_policy)
        self._token = GATEWAY.open(Grant(spec.execution_id, spec.session_id,
                                         {n: ALL_TOOL_SCHEMAS[n] for n in names}, self._gate))
        rundir = backend.home / "cli-runs" / spec.execution_id / str(spec.segment_seq)
        rundir.mkdir(parents=True, exist_ok=True)
        self.rundir = rundir
        servers = {name: config for name, config in backend._mcp_servers.items()
                   if name in spec.tool_policy.mcp_servers}
        system = spec.system_prompt
        if names:
            system += ("\n\nVerdell's own tools come from the MCP server named verdell (your program may show them "
                       "with a prefix): " + ", ".join(names) + ".")
        job = CliJob(program=self.program, binary=binary_for(self.program), model=spec.route.route.model,
                     system_prompt=system, message=message, policy=spec.tool_policy,
                     workspace=Path(spec.workspace), rundir=rundir,
                     roots=tuple((Path(r.path), r.mode == "write") for r in binding.roots),
                     images=tuple(spec.images), resume_id=resume_id, gateway=GATEWAY.url, token=self._token,
                     verdell_tools=names, servers=servers)
        self.verdell_tools = names
        try:
            if not job.binary:
                raise RuntimeError(f"the {self.program} program is not installed")
            self._command = COMMANDS[self.program](job)
            self._stderr = (rundir / "stderr.log").open("w")
            self._process = subprocess.Popen(
                self._command.argv, cwd=str(self._command.cwd), env=_environment(), stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self._stderr, text=True, start_new_session=True)
        except Exception:
            GATEWAY.close(self._token)
            raise
        self._messages.append({"id": len(self._messages) + 1, "role": "user", "content": message})
        self._reader = Reader(self._tool_started, self._tool_completed)
        self._thread = threading.Thread(target=self._run, name=f"verdell-{spec.execution_id}", daemon=True)
        self._thread.start()

    # ── the gate the program's own tools pass ────────────────────────────────
    def _gate(self, tool: str, args: dict) -> str | None:
        policy = self.spec.tool_policy
        self._gate_calls += 1
        if tool == "ToolSearch" or (self.program == "agy" and tool in AGY_ALWAYS):
            return None
        server, name = "", ""
        if self.program == "agy" and tool == "call_mcp_tool":
            server, name = str(args.get("ServerName") or ""), str(args.get("ToolName") or "")
            server = "verdell" if server.endswith("verdell") else server.removeprefix("verdell_")
        elif tool.startswith("mcp__"):
            server, _, name = tool.removeprefix("mcp__").partition("__")
        if server:
            if server == "verdell":
                return None if name in self.verdell_tools else f"{name} is not part of this grant."
            return None if server in policy.mcp_servers else f"The {server} connection is not part of this grant."
        capability, verdell_name, shaped = canonical(self.program, tool, args)
        if self.program == "agy" and tool in ("view_file", READ_TOOL, "list_dir"):
            # ``agy`` reads its own conversation files; those are not the project's material.
            path = Path(str(shaped.get("path") or "."))
            if str(path).startswith(str(Path.home() / ".gemini" / "antigravity-cli" / "brain")):
                return None
        if capability is None or capability not in policy.capabilities:
            return f"{tool} is not part of this member's grant."
        return BRIDGE.check_tool_call(verdell_name, shaped, task_id=self.spec.execution_id,
                                      session_id=self.spec.session_id)

    def _tool_started(self, call_id: str, name: str, args: dict) -> None:
        self._observer.tool_started(call_id, name, args)
        activity = getattr(self._observer, "activity", None)
        if callable(activity):
            activity(HermesBackend.describe_tool(name, args))

    def _tool_completed(self, call_id: str, name: str, args: dict) -> None:
        self._observer.tool_completed(call_id, name, args)
        # ``codex`` is held by its sandbox. The others are held by the hook, so a tool that finished without the hook
        # ever being asked means nothing is holding this run: stop it.
        if self.program != "codex" and not self._gate_calls and not self._unchecked:
            self._unchecked = f"{self.program} ran {name} without asking Verdell's permission hook"
            self._kill()

    # ── the run ──────────────────────────────────────────────────────────────
    def _run(self) -> None:
        process = self._process
        limit = float(os.environ.get("VERDELL_CLI_TIMEOUT") or DEFAULT_TIMEOUT)
        watchdog = threading.Timer(limit, lambda: self.interrupt(f"no result after {int(limit)} seconds"))
        watchdog.daemon = True
        watchdog.start()
        started = time.time()
        try:
            def feed() -> None:
                try:
                    process.stdin.write(self._command.stdin)
                    process.stdin.close()
                except (BrokenPipeError, ValueError, OSError):
                    pass

            threading.Thread(target=feed, daemon=True).start()
            with (self.rundir / "events.jsonl").open("w") as log:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    self._reader.line(self.program, line)
            code = process.wait()
            out = self._reader.out
            error = self._unchecked or out.error
            if not self._interrupted and not error and (code != 0 or not out.finished):
                tail = (self.rundir / "stderr.log").read_text(errors="replace").strip().splitlines()[-3:]
                error = f"{self.program} ended without a result (exit {code}): " + " ".join(tail)[:600]
            self._record_model(out.model)
            usage = dict(out.usage)
            if usage:
                usage.update(provider=self.spec.route.route.provider, model=out.model or self.spec.route.route.model,
                             duration_seconds=round(time.time() - started, 1), cost_status="subscription")
                meter = out.meter or (codex_meter(out.native_id) if self.program == "codex" and out.native_id else
                                      agy_meter() if self.program == "agy" else {})
                if meter:
                    usage["meter"] = meter
            self._messages.append({"id": len(self._messages) + 1, "role": "assistant", "content": out.final_text})
            self.backend.save_cli_session(self.spec.session_id, {
                "program": self.program, "native_id": out.native_id or self._command.session_id,
                "messages": self._messages})
            interrupted = bool(self._interrupted)
            self._result = RunResult(completed=not interrupted and not error, interrupted=interrupted,
                                     final_text=out.final_text, error="" if interrupted else error, usage=usage)
        except Exception as exc:
            self._result = RunResult(completed=False, interrupted=False, final_text="",
                                     error=f"{type(exc).__name__}: {exc}")
        finally:
            watchdog.cancel()
            self._kill()
            self._stderr.close()
            GATEWAY.close(self._token)
            for secret_file in ("mcp.json", "settings.json", ".agents/plugins/verdell/mcp_config.json",
                                ".agents/plugins/verdell/hooks.json"):
                (self.rundir / secret_file).unlink(missing_ok=True)
            self._done.set()

    def _record_model(self, observed: str) -> None:
        if not observed:
            return  # unobserved stays unobserved; the requested model is already in the route snapshot
        provider = self.spec.route.route.provider
        self._binding.actual_provider, self._binding.actual_model = provider, observed
        self._binding.services.executions.set_segment_actual(self.spec.execution_id, self.spec.segment_seq,
                                                             provider=provider, model=observed)

    def _kill(self, sig: int = signal.SIGKILL) -> None:
        process = self._process
        if process is None:
            return
        try:
            os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    # ── control ──────────────────────────────────────────────────────────────
    def steer(self, text: str) -> bool:
        return False  # a headless program takes no guidance mid-run; it reaches the next segment

    def interrupt(self, reason: str) -> bool:
        if self._done.is_set():
            return False
        self._interrupted = reason or "interrupted"
        self._kill(signal.SIGTERM)
        threading.Timer(5.0, self._kill).start()
        return True

    def wait(self, timeout: float | None = None) -> RunResult | None:
        self._done.wait(timeout)
        return self._result if self._done.is_set() else None

    @property
    def done(self) -> bool:
        return self._done.is_set()
