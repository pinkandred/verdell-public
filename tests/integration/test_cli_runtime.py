"""The command line runtime: a grant becomes the program's tools, Verdell's MCP server answers, the hook holds it.

The program is a stand-in; the MCP shim, the permission hook, the gateway and the execution record are the real ones.
The three real programs are proved by ``scripts/prove_runner.py``, which spends subscription and is not run here.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from verdell.app import VerdellApp
from verdell.collective import Capability as C, IdentityKind, ToolPolicy
from verdell.executions import Author
from verdell.projects import AestheticDirection
from verdell.routing import RouteUnavailable
from verdell.runtime import cli_adapters
from verdell.runtime.cli_adapters import CliJob, Reader

FAKE = Path(__file__).with_name("fake_claude.py")


@pytest.fixture()
def studio(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_CLI_CLAUDE", str(FAKE))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-must-never-reach-a-program")
    app = VerdellApp(tmp_path / "data")
    route = app.routes.upsert_labeled(label="claude cli", provider="claude-cli", model="claude-sonnet-5-5",
                                      api_mode="cli", account="claude-cli")
    member = app.members.create(
        name="Runner", role="proof", identity={IdentityKind.VOICE: "plain"}, default_route_id=route.id,
        tool_policy=ToolPolicy("p", frozenset({C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.CANON_READ})))
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d"))
    app.canon.add(project_id=project.id, title="Warm light", content="Only fire is warm.", category="Visual")
    return app, member, project


def _run(app, member, project, instructions="Report."):
    record = app.work.start_task(title="t", instructions=instructions, member_id=member.id, project_id=project.id)
    running = app.runner.live.get(record.id)
    if running is not None:
        assert running.wait(60) is not None
    return app.executions.get(record.id)


def test_a_grant_becomes_tools_and_the_hook_holds_the_workspace(studio):
    app, member, project = studio
    record = _run(app, member, project)
    assert record.state.value == "completed", record.summary
    report = json.loads(record.summary)
    assert {"verdell_canon", "verdell_handbook", "verdell_needs_you"} <= set(report["tools"])
    assert "verdell_work" not in report["tools"] and report["ungranted"] is True
    assert "Warm light" in report["canon"]
    assert report["gate"] == {"inside": "allow", "outside": "deny", "shell": "deny", "unknown": "deny"}
    assert report["api_key_visible"] is False
    events = app.executions.tool_events(record.id)
    assert [e["executed_tool"] for e in events if e["phase"] == "complete"] == ["verdell_canon"]
    segment = app.executions.segments(record.id)[-1]
    assert segment["route"]["provider"] == "claude-cli"
    assert "claude-sonnet-5-5" in json.dumps(segment)
    assert not list((app.backend.home / "cli-runs").rglob("mcp.json")), "the run's token file is removed"


def test_a_follow_up_resumes_the_programs_own_session(studio):
    app, member, project = studio
    record = _run(app, member, project)
    app.work.resume(record.id, "Again.", "human:chris", raw=True)
    app.runner.live[record.id].wait(60)
    assert json.loads(app.executions.get(record.id).summary)["resumed"] is True


def test_a_tool_that_never_asked_the_hook_stops_the_run(studio):
    app, member, project = studio
    record = _run(app, member, project, "NOHOOK")
    assert record.state.value == "failed" and "permission hook" in record.summary


def test_interrupt_stops_the_program(studio):
    app, member, project = studio
    record = app.work.start_task(title="t", instructions="SLEEP", member_id=member.id, project_id=project.id)
    running = app.runner.live[record.id]
    running.interrupt("enough", Author("human", "chris"))
    outcome = running.wait(30)
    assert outcome is not None and outcome.state.value == "interrupted"


def test_a_missing_program_is_refused_by_name(studio, monkeypatch):
    app, member, project = studio
    monkeypatch.setenv("VERDELL_CLI_CLAUDE", "/nowhere/claude")
    with pytest.raises(RouteUnavailable, match="not authenticated|not installed"):
        app.route_resolver.resolve(member, project.id)


def _job(tmp_path, program, capabilities):
    return CliJob(program=program, binary=program, model="m", system_prompt='Say "hi".\nTwice.', message="go",
                  policy=ToolPolicy("p", frozenset(capabilities)), workspace=tmp_path, rundir=tmp_path / "run",
                  gateway="http://127.0.0.1:1", token="tok", verdell_tools=("verdell_canon",))


def _config(argv):
    return {k: tomllib.loads(f"v={v}")["v"] for k, v in
            (argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-c")}


def test_codex_grant_becomes_its_sandbox(tmp_path):
    read_only = _config(cli_adapters.codex_command(_job(tmp_path, "codex", {C.WORKSPACE_READ})).argv)
    assert read_only["sandbox_mode"] == "read-only" and read_only["web_search"] == "disabled"
    assert read_only["developer_instructions"] == 'Say "hi".\nTwice.'
    writes = _config(cli_adapters.codex_command(_job(tmp_path, "codex", {C.WORKSPACE_WRITE, C.WEB_RESEARCH})).argv)
    assert writes["sandbox_mode"] == "workspace-write" and writes["web_search"] == "live"
    assert writes["sandbox_workspace_write.exclude_slash_tmp"] is True
    assert writes["mcp_servers.verdell"]["env"]["VERDELL_TOKEN"] == "tok"


def test_agy_keeps_its_files_out_of_the_workspace(tmp_path):
    command = cli_adapters.agy_command(_job(tmp_path, "agy", {C.WORKSPACE_READ}))
    assert command.cwd == tmp_path / "run" and not (tmp_path / ".agents").exists()
    plugin = command.cwd / ".agents" / "plugins" / "verdell"
    assert json.loads((plugin / "hooks.json").read_text())["verdell-gate"]["PreToolUse"][0]["matcher"] == "*"
    assert "--dangerously-skip-permissions" not in command.argv


@pytest.mark.parametrize("program,lines,tool,text", [
    ("codex", [{"type": "thread.started", "thread_id": "th"},
               {"type": "item.completed", "item": {"id": "1", "type": "mcp_tool_call", "server": "verdell",
                                                   "tool": "verdell_canon", "arguments": {}, "error": None}},
               {"type": "item.completed", "item": {"id": "2", "type": "agent_message", "text": "done"}},
               {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 2}}], "verdell_canon", "done"),
    ("agy", [{"event": "step_update", "step_update": {"step_type": "tool", "step_index": 1, "state": "DONE",
                                                      "tool_name": "call_mcp_tool", "tool_info": {"parameters": {
                                                          "ServerName": "verdell_verdell",
                                                          "ToolName": "verdell_canon", "Arguments": {}}}}},
             {"event": "result", "result": {"conversation_id": "c", "status": "SUCCESS", "response": "done",
                                            "usage": {"total_tokens": 7}}}], "verdell_canon", "done"),
])
def test_each_event_stream_reads_into_the_same_record(program, lines, tool, text):
    seen = []
    reader = Reader(lambda *a: None, lambda call, name, args: seen.append(name))
    for line in lines:
        reader.line(program, json.dumps(line))
    assert seen == [tool] and reader.out.final_text == text and reader.out.finished and reader.out.usage
