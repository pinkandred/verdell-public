"""What differs between ``claude``, ``codex`` and ``agy``: how a grant becomes the program's allowed tools, how the
program is started, and how its event stream reads. Everything else about a run is shared (:mod:`cli_backend`).

Each program is the unmodified binary, signed in as Chris. Verdell never handles its credentials.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..collective import Capability as C
from ..usage import claude_meter
from .hermes_backend import COMMAND_TOOL, PATCH_TOOL, READ_TOOL, SEARCH_TOOL, WRITE_TOOL

SHIM = str(Path(__file__).with_name("mcp_stdio.py"))
HOOK = str(Path(__file__).with_name("gate_hook.py"))

#: Native tool name -> (the capability that grants it, Verdell's name for the same act).
CLAUDE_TOOLS = {
    "Read": (C.WORKSPACE_READ, READ_TOOL), "Glob": (C.WORKSPACE_READ, SEARCH_TOOL),
    "Grep": (C.WORKSPACE_READ, SEARCH_TOOL), "Write": (C.WORKSPACE_WRITE, WRITE_TOOL),
    "Edit": (C.WORKSPACE_WRITE, PATCH_TOOL), "Bash": (C.TERMINAL, COMMAND_TOOL),
    "WebSearch": (C.WEB_RESEARCH, "web_search"), "WebFetch": (C.WEB_RESEARCH, "web_extract"),
    "Skill": (C.SKILLS, "skill_view"),
}
_AGY_BROWSER = ("open_browser_url", "read_browser_page", "list_browser_pages", "click_browser_pixel",
                "capture_browser_screenshot", "capture_browser_console_logs", "browser_click_element",
                "browser_get_dom", "browser_input", "browser_press_key", "browser_scroll", "browser_move_mouse")
#: ``agy`` names a tool to its hook by step type (``write_file``, ``edit_file``), not always as its tool list does.
AGY_TOOLS = {
    **{name: (C.WORKSPACE_READ, READ_TOOL) for name in (READ_TOOL, "view_file")},
    **{name: (C.WORKSPACE_READ, SEARCH_TOOL) for name in ("list_dir", "find_by_name", "grep_search")},
    **{name: (C.WORKSPACE_WRITE, WRITE_TOOL) for name in (WRITE_TOOL, "write_to_file")},
    **{name: (C.WORKSPACE_WRITE, PATCH_TOOL) for name in
       ("edit_file", "replace_file_content", "multi_replace_file_content", "sed_file", "notebook_edit")},
    **{name: (C.TERMINAL, COMMAND_TOOL) for name in
       ("run_command", "command_status", "send_command_input", "manage_task")},
    "search_web": (C.WEB_RESEARCH, "web_search"), "read_url_content": (C.WEB_RESEARCH, "web_extract"),
    "read_url": (C.WEB_RESEARCH, "web_extract"),
    "generate_image": (C.IMAGE_GENERATE, "image_generate"),
    **{name: (C.BROWSER, name) for name in _AGY_BROWSER},
}
#: Harmless control tools of ``agy`` that touch nothing.
AGY_ALWAYS = ("finish", "wait", "wait_5_seconds", "list_permissions")
_PATH_KEYS = ("file_path", "path", "Path", "AbsolutePath", "TargetFile", "DirectoryPath", "SearchPath",
              "SearchDirectory", "notebook_path")


def canonical(program: str, tool: str, args: dict) -> tuple[C | None, str, dict]:
    """``(capability or None if unknown, Verdell tool name, arguments in Verdell's shape)``."""
    table = CLAUDE_TOOLS if program == "claude" else AGY_TOOLS
    if tool not in table:
        return None, tool, args
    capability, name = table[tool]
    shaped = dict(args)
    path = next((str(args[k]) for k in _PATH_KEYS if args.get(k)), "")
    if name in (READ_TOOL, WRITE_TOOL, SEARCH_TOOL, PATCH_TOOL):
        shaped = {"path": path or "."}
    elif name == COMMAND_TOOL:
        shaped = {"command": str(args.get("command") or args.get("CommandLine") or "")}
    return capability, name, shaped


@dataclass
class CliJob:
    program: str
    binary: str
    model: str
    system_prompt: str
    message: str
    policy: object
    workspace: Path
    rundir: Path
    #: (path, may write)
    roots: tuple[tuple[Path, bool], ...] = ()
    images: tuple[str, ...] = ()
    resume_id: str = ""
    gateway: str = ""
    token: str = ""
    verdell_tools: tuple[str, ...] = ()
    #: Other configured MCP servers this grant names: name -> config.
    servers: dict = field(default_factory=dict)


@dataclass
class Command:
    argv: list[str]
    stdin: str
    cwd: Path
    session_id: str = ""


def _private(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)
    return path


def _shim_server(job: CliJob) -> dict:
    return {"command": sys.executable, "args": [SHIM],
            "env": {"VERDELL_GATEWAY": job.gateway, "VERDELL_TOKEN": job.token}}


def _hook_command(job: CliJob) -> str:
    import shlex
    return shlex.join([sys.executable, HOOK, job.program, job.gateway, job.token])


def granted_builtins(job: CliJob) -> list[str]:
    table = CLAUDE_TOOLS if job.program == "claude" else AGY_TOOLS
    return [name for name, (capability, _) in table.items() if capability in job.policy.capabilities]


def _servers(job: CliJob, program: str) -> dict:
    """Connections as each program writes them: a command is the same everywhere; an HTTP address is not."""
    shapes = {"claude": lambda url: {"type": "http", "url": url}, "agy": lambda url: {"serverUrl": url}}
    return {name: shapes[program](config["url"]) if "url" in config else config
            for name, config in job.servers.items()}


# ── claude ───────────────────────────────────────────────────────────────────
def claude_command(job: CliJob) -> Command:
    builtins = granted_builtins(job)
    allowed = builtins + [f"mcp__verdell__{t}" for t in job.verdell_tools] + [f"mcp__{s}" for s in job.servers]
    mcp = _private(job.rundir / "mcp.json",
                   json.dumps({"mcpServers": {"verdell": _shim_server(job), **_servers(job, "claude")}}))
    settings = _private(job.rundir / "settings.json", json.dumps({"hooks": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": _hook_command(job), "timeout": 30}]}]}}))
    system = _private(job.rundir / "system.md", job.system_prompt)
    session = job.resume_id or str(uuid.uuid4())
    argv = [job.binary, "-p", "--model", job.model, "--input-format", "stream-json", "--output-format",
            "stream-json", "--verbose", "--setting-sources", "", "--strict-mcp-config", "--mcp-config", str(mcp),
            "--settings", str(settings), "--permission-mode", "dontAsk", "--tools", ",".join(builtins),
            "--allowedTools", ",".join(allowed), "--disable-slash-commands", "--system-prompt-file", str(system)]
    for path, _write in job.roots:
        argv += ["--add-dir", str(path)]
    argv += ["--resume", session] if job.resume_id else ["--session-id", session]
    content: list[dict] = []
    for image in job.images:
        media = mimetypes.guess_type(image)[0] or "image/png"
        content.append({"type": "text", "text": f"Image: {Path(image).name}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                    "data": base64.b64encode(Path(image).read_bytes()).decode()}})
    content.append({"type": "text", "text": job.message})
    stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
    return Command(argv, stdin, job.workspace, session)


# ── codex ────────────────────────────────────────────────────────────────────
def _toml(value) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{json.dumps(k)} = {_toml(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def codex_command(job: CliJob) -> Command:
    """``codex`` has no per-tool list: the grant becomes its sandbox (may it write, where) and its web switch."""
    writes = C.WORKSPACE_WRITE in job.policy.capabilities or C.TERMINAL in job.policy.capabilities
    config = {
        "approval_policy": "never",
        "sandbox_mode": "workspace-write" if writes else "read-only",
        "web_search": "live" if C.WEB_RESEARCH in job.policy.capabilities else "disabled",
        "developer_instructions": job.system_prompt,
        "mcp_servers.verdell": {**_shim_server(job), "default_tools_approval_mode": "approve",
                                "tool_timeout_sec": 3600},
    }
    if writes:
        config["sandbox_workspace_write.writable_roots"] = [str(p) for p, write in job.roots if write]
        # Without these, codex's sandbox also lets it write anywhere under the temporary folders.
        config["sandbox_workspace_write.exclude_slash_tmp"] = True
        config["sandbox_workspace_write.exclude_tmpdir_env_var"] = True
    for name, server in job.servers.items():
        config[f"mcp_servers.{name}"] = {**server, "default_tools_approval_mode": "approve"}
    argv = [job.binary, "exec"] + (["resume", job.resume_id] if job.resume_id else [])
    argv += ["--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "-m", job.model]
    for key, value in config.items():
        argv += ["-c", f"{key}={_toml(value)}"]
    for image in job.images:
        argv += ["-i", image]
    argv.append("-")
    return Command(argv, job.message, job.workspace, job.resume_id)


# ── agy ──────────────────────────────────────────────────────────────────────
def agy_command(job: CliJob) -> Command:
    """``agy`` takes MCP servers, hooks and rules from a plugin in the folder it starts in, so each run gets its own
    folder holding one; the project workspace is added beside it and never receives Verdell's files."""
    plugin = job.rundir / ".agents" / "plugins" / "verdell"
    _private(plugin / "plugin.json", json.dumps({"name": "verdell"}))
    _private(plugin / "mcp_config.json",
             json.dumps({"mcpServers": {"verdell": _shim_server(job), **_servers(job, "agy")}}))
    _private(plugin / "hooks.json", json.dumps({"verdell-gate": {"PreToolUse": [
        {"matcher": "*", "hooks": [{"type": "command", "command": _hook_command(job), "timeout": 30}]}]}}))
    parts = [job.system_prompt, f"Your working folder for this work is {job.workspace}. Use absolute paths in it."]
    if job.images:
        parts.append("Images to look at before answering:\n" + "\n".join(job.images))
    parts.append(job.message)
    argv = [job.binary, "--model", job.model, "--output-format", "stream-json", "--log-file",
            str(job.rundir / "agy.log"), "--add-dir", str(job.workspace)]
    seen = {job.workspace}
    for path in [p for p, _ in job.roots] + [Path(i).parent for i in job.images]:
        if path not in seen:
            seen.add(path)
            argv += ["--add-dir", str(path)]
    if job.resume_id:
        argv += ["--conversation", job.resume_id]
    argv += ["-p", "\n\n".join(p for p in parts if p)]
    return Command(argv, "", job.rundir, job.resume_id)


# ── reading the event streams ────────────────────────────────────────────────
@dataclass
class Transcript:
    """What a run said and did, read from the program's own events."""

    native_id: str = ""
    final_text: str = ""
    error: str = ""
    finished: bool = False
    usage: dict = field(default_factory=dict)
    #: The subscription's weekly meter, when the program says it in its stream.
    meter: dict = field(default_factory=dict)
    model: str = ""
    offered_tools: tuple[str, ...] = ()


class Reader:
    def __init__(self, observer_start, observer_done) -> None:
        self.out = Transcript()
        self._start, self._done = observer_start, observer_done
        self._open: dict[str, tuple[str, dict]] = {}
        self._steps: dict[int, str] = {}

    def _tool(self, call_id: str, name: str, args: dict, *, done: bool) -> None:
        if call_id not in self._open:
            self._open[call_id] = (name, args)
            self._start(call_id, name, args)
        if done:
            name, args = self._open[call_id]
            self._done(call_id, name, args)

    def line(self, program: str, raw: str) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if isinstance(event, dict):
            getattr(self, f"_{program}")(event)

    def _claude(self, event: dict) -> None:
        kind = event.get("type")
        if event.get("session_id"):
            self.out.native_id = event["session_id"]
        if kind == "rate_limit_event":
            reading = claude_meter(event)
            if reading:
                reading["first"] = self.out.meter.get("first", reading["used"])
                self.out.meter = reading
        if kind == "system" and event.get("subtype") == "init":
            self.out.model = event.get("model") or ""
            self.out.offered_tools = tuple(event.get("tools") or ())
        elif kind in ("assistant", "user"):
            for block in (event.get("message") or {}).get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use":
                    name, args = block.get("name") or "", block.get("input") or {}
                    if name.startswith("mcp__verdell__"):
                        name = name.removeprefix("mcp__verdell__")
                    else:
                        _, name, args = canonical("claude", name, args)
                    self._tool(block.get("id") or "", name, args, done=False)
                elif block.get("type") == "tool_result" and not block.get("is_error"):
                    if block.get("tool_use_id") in self._open:
                        self._tool(block["tool_use_id"], "", {}, done=True)
        elif kind == "result":
            self.out.finished = True
            usage = event.get("usage") or {}
            read = sum(int(usage.get(k) or 0) for k in
                       ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            wrote = int(usage.get("output_tokens") or 0)
            self.out.usage = {"input_tokens": read, "output_tokens": wrote, "total_tokens": read + wrote,
                              "cached_input_tokens": int(usage.get("cache_read_input_tokens") or 0),
                              "estimated_cost_usd": event.get("total_cost_usd"), "api_calls": event.get("num_turns")}
            if event.get("is_error") or event.get("subtype") != "success":
                self.out.error = str(event.get("result") or event.get("subtype") or "claude reported an error")
            else:
                self.out.final_text = str(event.get("result") or "")

    def _codex(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "thread.started":
            self.out.native_id = event.get("thread_id") or ""
        elif kind in ("item.started", "item.completed"):
            item, done = event.get("item") or {}, kind == "item.completed"
            what, call_id = item.get("type"), item.get("id") or ""
            if what == "agent_message" and done:
                self.out.final_text = item.get("text") or ""
            elif what == "command_execution":
                self._tool(call_id, COMMAND_TOOL, {"command": item.get("command") or ""}, done=done)
            elif what == "file_change":
                for index, change in enumerate(item.get("changes") or []):
                    self._tool(f"{call_id}.{index}", PATCH_TOOL, {"path": change.get("path") or ""}, done=done)
            elif what == "mcp_tool_call":
                name = item.get("tool") or ""
                if item.get("server") != "verdell":
                    name = f"mcp__{item.get('server')}__{name}"
                self._tool(call_id, name, item.get("arguments") or {}, done=done and not item.get("error"))
            elif what == "web_search":
                self._tool(call_id, "web_search", {"query": item.get("query") or ""}, done=done)
        elif kind == "turn.completed":
            self.out.finished = True
            usage = event.get("usage") or {}
            read, wrote = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
            self.out.usage = {"input_tokens": read, "output_tokens": wrote, "total_tokens": read + wrote,
                              "cached_input_tokens": int(usage.get("cached_input_tokens") or 0)}
        elif kind in ("turn.failed", "error"):
            detail = event.get("error") or event.get("message") or "codex reported an error"
            self.out.error = str(detail.get("message") if isinstance(detail, dict) else detail)

    def _agy(self, event: dict) -> None:
        kind = event.get("event")
        if event.get("conversation_id"):
            self.out.native_id = event["conversation_id"]
        if kind == "init":
            init = event.get("init") or {}
            self.out.model = init.get("model") or ""
            self.out.offered_tools = tuple(init.get("tools") or ())
        elif kind == "step_update":
            step = event.get("step_update") or {}
            if step.get("step_type") != "tool":
                return
            info = step.get("tool_info") or {}
            name, args = step.get("tool_name") or info.get("name") or "", info.get("parameters") or {}
            if name == "call_mcp_tool":
                server, name = str(args.get("ServerName") or ""), str(args.get("ToolName") or "")
                args = args.get("Arguments") or {}
                if not server.endswith("verdell"):
                    name = f"mcp__{server}__{name}"
            else:
                _, name, args = canonical("agy", name, args)
            self._tool(f"step{step.get('step_index')}", name, args, done=step.get("state") == "DONE")
        elif kind == "result":
            result = event.get("result") or {}
            self.out.finished = True
            self.out.native_id = result.get("conversation_id") or self.out.native_id
            usage = result.get("usage") or {}
            self.out.usage = {k: int(usage.get(k) or 0) for k in ("input_tokens", "output_tokens", "total_tokens")}
            self.out.usage["cached_input_tokens"] = int(usage.get("cache_read_tokens") or 0)
            if result.get("status") == "SUCCESS":
                self.out.final_text = result.get("response") or ""
            else:
                self.out.error = str(result.get("error") or result.get("status") or "agy reported an error")


COMMANDS = {"claude": claude_command, "codex": codex_command, "agy": agy_command}
