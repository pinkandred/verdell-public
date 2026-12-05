"""Autonomy ladder, capability grants, workspace access and the runtime gate. No runtime."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from verdell import attention as att
from verdell.access import COLLECTIVE_DEFAULT, READ, WRITE, Root, check_path, effective_policy, folder_to_request
from verdell.app import VerdellApp
from verdell.autonomy import (HANDOFF, NEEDS_YOU, RETRY, STOP, VARY, classify_failure, next_step, policy_for,
                              resolve)
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.executions import ExecutionState, WorkKind
from verdell.orchestration import ExecutionOutcome
from verdell.projects import AestheticDirection
from verdell.runtime.bridge import Bridge, ExecutionBinding
from verdell.artifacts.models import ArtifactContract
from verdell.schedules import describe
from verdell.workbench import PIECE_BLOCKED, PIECE_NEEDS_YOU, WorkPieceDraft

C = Capability


def test_profiles_and_custom_switches():
    guided, balanced, high = policy_for("guided"), policy_for("balanced"), policy_for("high")
    assert not guided.delegate and guided.confirm_starts and not guided.read_outside_workspace
    assert balanced.vary_approach and balanced.continue_work and not balanced.consequential_actions
    assert high.max_retries > balanced.max_retries > guided.max_retries
    custom = policy_for("custom", {"autoReplanJobs": False, "showExecutionPlanBeforeStart": True,
                                   "spendingLimits": {"daily": 7.5}})
    assert not custom.vary_approach and custom.confirm_starts and custom.daily_spend_limit == 7.5
    assert policy_for("custom", {"masterAutonomy": False}).max_retries == 0
    assert policy_for("nonsense").profile == "balanced"


def test_project_override_wins_but_the_daily_cap_stays_global(tmp_path):
    app = VerdellApp(tmp_path / "v")
    app.settings.put_autonomy("high", {"spendingLimits": {"daily": 3}})
    app.settings.put("autonomy:project:prj_x", {"profile": "guided"})
    assert resolve(app.settings).profile == "high"
    project = resolve(app.settings, project_id="prj_x")
    assert project.profile == "guided" and project.source == "project" and project.daily_spend_limit == 3
    assert resolve(app.settings, project_id="prj_x", work_profile="balanced").source == "work"


def test_the_ladder_never_sends_ordinary_failure_to_chris():
    balanced = policy_for("balanced")
    assert classify_failure("") == "budget"
    assert classify_failure("Connection error: timed out") == "transient"
    assert classify_failure("Error code: 401 invalid api key") == "credential"
    assert next_step(balanced, attempts=1, failure="transient", handoff_available=True) == RETRY
    assert next_step(balanced, attempts=3, failure="transient", handoff_available=True) == VARY
    assert next_step(balanced, attempts=4, failure="other", handoff_available=True) == HANDOFF
    assert next_step(balanced, attempts=4, failure="other", handoff_available=False) == STOP
    assert next_step(policy_for("guided"), attempts=2, failure="other", handoff_available=True) == STOP
    assert next_step(balanced, attempts=1, failure="credential", handoff_available=True) == NEEDS_YOU


def _member(policy=ToolPolicy("collective-inherit", frozenset())):
    return SimpleNamespace(id="mem_a", tool_policy=policy)


def test_grants_follow_the_member_and_the_autonomy():
    balanced, guided = policy_for("balanced"), policy_for("guided")
    inherited = effective_policy(_member(), balanced, background=True)
    assert inherited.capabilities == COLLECTIVE_DEFAULT
    assert C.DELEGATE not in effective_policy(_member(), guided).capabilities
    verdell_bg = effective_policy(None, balanced, background=True)
    assert C.SCHEDULE not in verdell_bg.capabilities and C.WORK_DIRECT not in verdell_bg.capabilities
    assert {C.SCHEDULE, C.WORK_DIRECT} <= effective_policy(None, balanced).capabilities
    explicit = effective_policy(_member(ToolPolicy("p", frozenset({C.WORKSPACE_READ}), frozenset({"godot"}))),
                                balanced, mcp_servers=frozenset({"other"}))
    assert C.WORKSPACE_READ in explicit.capabilities and explicit.mcp_servers == {"godot", "other"}


def test_file_access_decisions(tmp_path):
    workspace, approved, readonly, elsewhere = (tmp_path / n for n in ("ws", "approved", "ro", "elsewhere"))
    for folder in (workspace, approved, readonly, elsewhere):
        folder.mkdir()
    roots = (Root(approved, WRITE), Root(readonly, READ))
    assert check_path("notes.md", workspace=workspace, roots=roots, write=True, read_outside=False).allowed
    assert check_path(str(approved / "a.txt"), workspace=workspace, roots=roots, write=True, read_outside=False).allowed
    ro = check_path(str(readonly / "a"), workspace=workspace, roots=roots, write=True, read_outside=True)
    assert not ro.allowed and ro.ask
    outside_read = check_path(str(elsewhere / "a"), workspace=workspace, roots=roots, write=False, read_outside=True)
    assert outside_read.allowed
    outside_write = check_path(str(elsewhere / "a"), workspace=workspace, roots=roots, write=True, read_outside=True)
    assert not outside_write.allowed and outside_write.ask
    secret = check_path(str(Path.home() / ".ssh" / "id_ed25519"), workspace=workspace, roots=(Root(Path.home(), WRITE),),
                        write=False, read_outside=True)
    assert not secret.allowed and not secret.ask
    (elsewhere / "repo" / ".git").mkdir(parents=True)
    (elsewhere / "repo" / "src").mkdir()
    assert folder_to_request(str(elsewhere / "repo" / "src" / "x.py"), workspace) == (elsewhere / "repo").resolve()


def _binding(tmp_path, services, **kw):
    return ExecutionBinding(execution_id="exe_1", project_id="prj_1", member_id="mem_1", session_id="vss_1",
                            segment_seq=1, route_snapshot={}, workspace=tmp_path, tool_policy=ToolPolicy("p", frozenset()),
                            contract=ArtifactContract(purpose="x"), palette=(), reference_artifact_ids=(),
                            handoff_id="", services=services, **kw)


def test_bridge_gate_asks_for_folders_and_flagged_commands_and_follows_helpers(tmp_path):
    calls = []
    services = SimpleNamespace(access_requested=lambda b, **k: calls.append(("access", k)),
                               approval_requested=lambda b, **k: calls.append(("approval", k)))
    bridge = Bridge()
    bridge.file_path_args = {"read": "path", "write": "path"}
    bridge.write_tools = frozenset({"write"})
    bridge.command_args = {"shell": "command"}
    bridge.dangerous_command = lambda cmd: (("rm -rf" in cmd), "recursive delete")
    bridge.bind(_binding(tmp_path, services))
    assert bridge.check_tool_call("read", {"path": "ok.txt"}, task_id="exe_1") is None
    refusal = bridge.check_tool_call("write", {"path": "/elsewhere/x"}, task_id="exe_1")
    assert refusal and "asked Chris" in refusal and calls[-1][0] == "access"
    assert bridge.check_tool_call("shell", {"command": "ls"}, task_id="exe_1") is None
    waiting = bridge.check_tool_call("shell", {"command": "rm -rf build"}, task_id="exe_1")
    assert waiting and "Waiting on Chris" in waiting and calls[-1] == ("approval", {"tool": "shell",
                                                                                  "command": "rm -rf build",
                                                                                  "description": "recursive delete"})
    bridge.get("exe_1").approved_commands.add("rm -rf build")
    assert bridge.check_tool_call("shell", {"command": "rm -rf build"}, task_id="exe_1") is None
    # A helper spawned inside the execution is held to the same gate.
    bridge.alias_session("vss_child", "vss_1")
    assert bridge.check_tool_call("write", {"path": "/elsewhere/y"}, task_id="subagent-1", session_id="vss_child")
    assert bridge.check_tool_call("write", {"path": "/elsewhere/y"}, task_id="stranger", session_id="vss_x") is None
    bridge.unbind("exe_1")
    assert bridge.resolve("subagent-1", "vss_child") is None


def test_attention_asks_once_and_outcomes_are_recorded(tmp_path):
    app = VerdellApp(tmp_path / "v")
    first = app.attention.raise_item(kind=att.APPROVAL, title="t", detail="d", needs_user=True, dedupe_key="k")
    again = app.attention.raise_item(kind=att.APPROVAL, title="t2", detail="d2", needs_user=True, dedupe_key="k")
    assert first.id == again.id and len(app.attention.open_items(None)) == 1
    app.attention.resolve(first.id, "approve")
    assert app.attention.open_items(None) == []
    app.attention.record_outcome(kind="work", title="Finished", summary="s", project_id="prj_1")
    assert [o.title for o in app.attention.outcomes("prj_1")] == ["Finished"]


def test_schedule_descriptions_are_plain_words():
    assert describe({"kind": "cron", "expr": "0 8 * * *"}) == "Every day at 8 AM"
    assert describe({"kind": "cron", "expr": "30 17 * * 5"}) == "Every Friday at 5:30 PM"
    assert describe({"kind": "interval", "minutes": 120}) == "Every 2 hours"


def _world(tmp_path):
    app = VerdellApp(tmp_path / "v")
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d"))
    members = [app.members.create(name=n, role="r", identity={IdentityKind.TEMPERAMENT: n}, default_route_id="",
                                  tool_policy=ToolPolicy("collective-inherit", frozenset())) for n in ("Ana", "Bo")]
    for m in members:
        app.members.associate_project(project.id, m.id, role="r")
    objective = app.workbench.install(project_id=project.id, title="Objective title", intent="An intent here.",
                                      criteria=("a concrete first outcome", "a concrete second outcome"),
                                      pieces=(WorkPieceDraft("a", "Piece A", "desc", members[0].id),
                                              WorkPieceDraft("b", "Piece B", "desc", members[1].id)),
                                      member_ids=frozenset(m.id for m in members))
    piece = app.workbench.list_pieces(objective.id)[0]
    record = app.executions.create(project_id=project.id, member_id=members[0].id, objective_id="", handoff_id="",
                                   tool_policy={"name": "x", "capabilities": []}, workspace=str(project.workspace),
                                   kind=WorkKind.PIECE.value, title=piece.title, piece_id=piece.id)
    app.workbench.update_piece(piece.id, execution_id=record.id, status="active")
    deferred = []
    app.work._defer = lambda fn, delay=0.0: deferred.append((fn, delay))
    return app, project, members, piece, record, deferred


def _fail(app, record, error, attempts):
    app.executions.update_fields(record.id, attempts=attempts)
    app.executions.set_state(record.id, ExecutionState.FAILED)
    app.work._failed_work(app.executions.get(record.id),
                          ExecutionOutcome(record.id, ExecutionState.FAILED, 1, "", error, {}))


def test_failed_piece_walks_the_ladder_before_anything_is_surfaced(tmp_path):
    app, project, members, piece, record, deferred = _world(tmp_path)
    _fail(app, record, "Connection error: timed out", attempts=1)
    assert len(deferred) == 1 and app.attention.open_items(project.id) == []     # RETRY, quietly
    _fail(app, record, "the model gave up", attempts=4)
    assert len(deferred) == 2 and app.workbench.get_piece(piece.id).owner_id == members[1].id  # HANDOFF
    assert any("moved from Ana to Bo" in o.title for o in app.attention.outcomes(project.id))
    app.settings.put_autonomy("guided")
    _fail(app, record, "the model gave up", attempts=4)
    items = app.attention.open_items(project.id)
    assert len(items) == 1 and items[0].kind == att.BLOCKED and items[0].needs_user is False       # STOPPED
    assert app.workbench.get_piece(piece.id).status == PIECE_BLOCKED


def test_a_piece_is_never_handed_back_to_someone_who_already_failed_it(tmp_path):
    app, project, members, piece, record, deferred = _world(tmp_path)
    _fail(app, record, "the model gave up", attempts=4)
    assert app.workbench.get_piece(piece.id).owner_id == members[1].id                           # HANDOFF to Bo
    second = app.executions.create(project_id=project.id, member_id=members[1].id, objective_id="", handoff_id="",
                                   tool_policy={"name": "x", "capabilities": []}, workspace=str(project.workspace),
                                   kind=WorkKind.PIECE.value, title=piece.title, piece_id=piece.id)
    app.workbench.update_piece(piece.id, execution_id=second.id, status="active")
    _fail(app, second, "the model gave up", attempts=4)
    assert app.workbench.get_piece(piece.id).owner_id == members[1].id, "not back to Ana"
    assert app.workbench.get_piece(piece.id).status == PIECE_BLOCKED and len(deferred) == 1
    items = app.attention.open_items(project.id)
    assert [i.kind for i in items] == [att.BLOCKED] and items[0].needs_user is False


def test_a_credential_failure_is_the_one_that_needs_chris(tmp_path):
    app, project, _members, piece, record, deferred = _world(tmp_path)
    _fail(app, record, "Error code: 401 - invalid api key", attempts=1)
    items = app.attention.open_items(project.id)
    assert deferred == [] and len(items) == 1 and items[0].kind == att.CREDENTIAL and items[0].needs_user
    assert app.workbench.get_piece(piece.id).status == PIECE_NEEDS_YOU


def test_live_findings_are_covered(tmp_path):
    from verdell.access import is_secret, register_secret_path
    from verdell.schedules import _sounds_once, one_time
    balanced = policy_for("balanced")
    # A route naming a model the provider does not serve: hand the work on and tell Chris about the setting.
    error = "HTTP 400: The supported API model names are deepseek-flash, but you passed deepseek-no-such-model."
    assert classify_failure(error) == "config"
    assert next_step(balanced, attempts=1, failure="config", handoff_available=True) == HANDOFF
    assert next_step(balanced, attempts=1, failure="config", handoff_available=False) == NEEDS_YOU
    # "in 2 minutes" is one moment, even if the model wrote a repeat.
    assert _sounds_once("in 2 minutes") and not _sounds_once("every morning at 8")
    assert one_time("every 2m", "in 2 minutes") == "2m"
    # Runtime secrets registered at startup are refused to file tools.
    home = tmp_path / "hermes"
    (home / "verdell").mkdir(parents=True)
    register_secret_path(home / "verdell")
    assert is_secret(home / "verdell" / "endpoint.json")
    # Inline scripts are only flagged as uninspectable: Balanced lets them run, Guided asks.
    assert balanced.opaque_scripts and not policy_for("guided").opaque_scripts


def test_inline_scripts_pass_the_gate_only_when_policy_allows(tmp_path):
    services = SimpleNamespace(access_requested=lambda b, **k: None, approval_requested=lambda b, **k: None)
    bridge = Bridge()
    bridge.command_args = {"shell": "command"}
    bridge.dangerous_command = lambda cmd: (True, "script execution via -e/-c flag") if "-c" in cmd \
        else (("rm -rf" in cmd), "recursive delete")
    bridge.bind(_binding(tmp_path, services, allow_opaque_scripts=True))
    assert bridge.check_tool_call("shell", {"command": "python3 -c 'print(1)'"}, task_id="exe_1") is None
    assert bridge.check_tool_call("shell", {"command": "rm -rf build"}, task_id="exe_1")
    bridge.get("exe_1").allow_opaque_scripts = False
    assert bridge.check_tool_call("shell", {"command": "python3 -c 'print(1)'"}, task_id="exe_1")
