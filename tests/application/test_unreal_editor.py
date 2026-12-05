"""Who has the Unreal editor: one owner file all programs can see, and no editor Verdell did not open is closed."""

from __future__ import annotations

import json
import os

import pytest

from verdell import attention as att
from verdell.app import VerdellApp
from verdell.projects import AestheticDirection
from verdell.unreal import OWNER_FILE, UnrealUnavailable


@pytest.fixture()
def editor(tmp_path, monkeypatch):
    app = VerdellApp(tmp_path / "verdell")
    project = app.projects.create(title="Harbor", brief="b", direction=AestheticDirection("d", (), ()))
    uproject = tmp_path / "SampleLevel" / "SampleLevel.uproject"
    uproject.parent.mkdir()
    uproject.write_text("{}")
    launcher = tmp_path / "launch.sh"
    launcher.write_text("#!/bin/sh\n")
    app.settings.put(f"unreal:{project.id}", {"uproject": str(uproject), "launcher": str(launcher), "mcp_port": 8000})
    state = {"port": False, "unit": False, "started": 0, "stopped": 0}
    service = app.unreal

    def start(*a):
        state.update(port=True, unit=True, started=state["started"] + 1)
        return ""

    def stop():
        state.update(port=False, unit=False, stopped=state["stopped"] + 1)

    monkeypatch.setattr(service, "port_open", lambda port: state["port"])
    monkeypatch.setattr(service, "unit_active", lambda: state["unit"])
    monkeypatch.setattr(service, "_start", start)
    monkeypatch.setattr(service, "_port_held", lambda port: False)
    monkeypatch.setattr(service, "_stop", stop)
    monkeypatch.setattr(service, "_ready", lambda pid, deadline: None)
    monkeypatch.setattr(app.backend, "connect_mcp", lambda: None)
    return app, project.id, uproject.parent / "Saved" / OWNER_FILE, state


def test_verdell_claims_the_editor_before_it_starts_and_lets_go_after(editor):
    app, pid, owner, state = editor
    app.unreal.open(pid, purpose="level pass")
    claim = json.loads(owner.read_text())
    assert claim["owner"] == "verdell" and claim["purpose"] == "level pass" and claim["unit"] == "verdell-unreal"
    assert app.unreal.close(pid)["closed"] and state["stopped"] == 1 and not owner.exists()


def test_an_editor_somebody_else_opened_is_never_closed_and_raises_one_needs_you(editor):
    app, pid, owner, state = editor
    state["port"] = True
    for _ in range(2):
        with pytest.raises(UnrealUnavailable, match="will not close it"):
            app.unreal.open(pid)
    assert app.unreal.close(pid)["closed"] is False and state["stopped"] == 0 and state["started"] == 0
    assert len([i for i in app.attention.open_items(pid) if i.kind == att.BLOCKED]) == 1


def test_another_agents_claim_is_honoured_until_that_agent_is_gone(editor):
    app, pid, owner, state = editor
    owner.parent.mkdir(parents=True, exist_ok=True)
    owner.write_text(json.dumps({"owner": "codex", "purpose": "harbor pass", "pid": os.getpid()}))
    with pytest.raises(UnrealUnavailable, match="codex has the editor"):
        app.unreal.open(pid)
    assert state["started"] == 0 and json.loads(owner.read_text())["owner"] == "codex"
    owner.write_text(json.dumps({"owner": "codex", "purpose": "harbor pass", "pid": 2**22 + 1}))
    app.unreal.open(pid)
    assert state["started"] == 1 and json.loads(owner.read_text())["owner"] == "verdell"


def test_a_crashed_verdell_editor_leaves_a_file_the_next_open_clears(editor):
    app, pid, owner, state = editor
    app.unreal.open(pid)
    state.update(port=False, unit=False)  # it crashed
    app.unreal.open(pid)
    assert state["started"] == 2 and json.loads(owner.read_text())["owner"] == "verdell"


def test_a_failed_start_leaves_a_clean_state(editor, monkeypatch):
    app, pid, owner, state = editor

    def never(project_id, deadline):
        raise UnrealUnavailable("did not answer")

    monkeypatch.setattr(app.unreal, "_ready", never)
    with pytest.raises(UnrealUnavailable):
        app.unreal.open(pid)
    assert not owner.exists() and state["unit"] is False


def test_idle_closes_only_after_twenty_quiet_minutes(editor):
    app, pid, owner, state = editor
    app.unreal.open(pid)
    assert app.unreal.close_if_idle(pid) is False
    app.unreal._used -= 21 * 60
    assert app.unreal.close_if_idle(pid) is True and not owner.exists()


def test_the_unreal_connection_is_an_http_address_each_program_can_read(editor):
    app, pid, _, _ = editor
    view = app.product_settings.save_mcp_server({"kind": "unreal", "projects": [pid]})
    assert view["name"] == "unreal"
    assert app.product_settings.mcp_server_configs()["unreal"] == {"url": "http://127.0.0.1:8000/mcp"}
    with pytest.raises(ValueError):
        app.product_settings.save_mcp_server({"kind": "unreal", "project_path": "/nowhere/x.uproject"})


def test_after_a_restart_verdell_still_watches_the_editor_it_opened(editor):
    app, pid, owner, state = editor
    app.unreal.open(pid)
    app.unreal.resume_watch(pid)
    assert app.unreal._timer is not None
    app.unreal.close(pid)


def test_a_level_builders_piece_opens_the_editor_before_the_run_and_not_for_others(editor, monkeypatch):
    app, pid, owner, state = editor
    from verdell.collective import Capability, IdentityKind, ToolPolicy
    from verdell.executions import WorkKind

    route = app.routes.create(label="r", provider="custom", model="m", base_url_env="U", credential_env="K")
    make = lambda name: app.members.create(name=name, role="builder", default_route_id=route.id,  # noqa: E731
                                           identity={IdentityKind.PHILOSOPHY: "p"},
                                           tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))
    mara, other = make("Mara"), make("Other")
    for member in (mara, other):
        app.members.associate_project(pid, member.id, role="builder")
    app.crafts.back(mara.id, "unreal_level_builder", project_id=pid, by="system:verdell")
    order = []
    monkeypatch.setattr(app.unreal, "open", lambda project_id, **kw: order.append("open"))
    monkeypatch.setattr(app.work, "plan_for", lambda record, **kw: None)
    monkeypatch.setattr(app.runner, "launch", lambda record, plan, **kw: order.append("launch"))
    run = lambda who: app.executions.create(project_id=pid, member_id=who.id, objective_id="", handoff_id="",  # noqa: E731
                                            tool_policy={}, workspace=str(app.data_dir), kind=WorkKind.PIECE.value)

    app.work._launch(run(other), message="m", author="human:chris", resume=False)
    assert order == ["launch"]
    order.clear()
    app.work._launch(run(mara), message="m", author="human:chris", resume=True)
    assert order == ["open", "launch"]


def test_a_run_whose_editor_died_is_not_graded_leaves_no_lesson_and_keeps_the_cause(editor, monkeypatch):
    app, pid, owner, state = editor
    from verdell import attention as att
    from verdell.collective import Capability, IdentityKind, ToolPolicy
    from verdell.executions import WorkKind
    from verdell.workbench import PIECE_BLOCKED, WorkPieceDraft

    route = app.routes.create(label="r", provider="custom", model="m", base_url_env="U", credential_env="K")
    mara = app.members.create(name="Mara", role="builder", default_route_id=route.id,
                              identity={IdentityKind.PHILOSOPHY: "p"},
                              tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))
    app.members.associate_project(pid, mara.id, role="builder")
    app.crafts.back(mara.id, "unreal_level_builder", project_id=pid, by="system:verdell")
    objective = app.workbench.install(
        project_id=pid, title="Audit", intent="audit", member_ids=frozenset({mara.id}),
        criteria=("Every finding names its actor", "Nothing in the project is saved"),
        pieces=tuple(WorkPieceDraft(key=k, title=f"Piece {k}", description="d", owner_id=mara.id,
                                    artifact_expectation="a table") for k in "ab"))
    piece = app.workbench.list_pieces(objective.id)[0]
    record = app.executions.create(project_id=pid, member_id=mara.id, objective_id="", handoff_id="", tool_policy={},
                                   workspace=str(app.data_dir), kind=WorkKind.PIECE.value, piece_id=piece.id)
    app.unreal.open(pid)
    state["unit"] = False  # it ended without Verdell closing it
    monkeypatch.setattr(app.review_loop, "_review", lambda *a: pytest.fail("a dead editor's run was graded"))

    assert app.review_loop.review(record.id, "report") is None
    assert app.workbench.get_piece(piece.id).status == PIECE_BLOCKED
    assert app.brain.practices.store.list(pid) == []
    (item,) = [i for i in app.attention.open_items(pid) if i.kind == att.BLOCKED]
    assert "editor-ended-" in item.detail
    assert list((app.data_dir / "reviews" / piece.id).glob("editor-ended-*.txt"))


def test_a_floating_window_reaching_onto_chris_screen_is_brought_back_inside_the_hidden_one(editor, monkeypatch):
    app = editor[0]
    from verdell import hypr

    monkeypatch.setattr(hypr, "monitors", lambda: [{"name": "VERDELL-STUDIO", "x": 1920, "y": 0, "width": 1920,
                                                    "height": 1080, "scale": 1}])
    window = lambda a, at, size, floating=True: {"address": a, "class": "UnrealEditor", "floating": floating,  # noqa: E731
                                                 "at": at, "size": size}
    monkeypatch.setattr(hypr, "clients", lambda: [
        window("0x1", [1329, 128], [1917, 1072]), window("0x2", [1940, 40], [800, 600]),
        window("0x3", [0, 0], [800, 600], floating=False)])
    placed = []
    monkeypatch.setattr(hypr, "place_window", lambda *a: placed.append(a) or True)

    assert app.unreal.contain_windows() == 1
    assert placed == [("0x1", 1920, 8, 1917, 1072)]
