"""Objective and work-piece store. No runtime."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.collective import IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection
from verdell.workbench import PIECE_QUEUED, WorkPieceDraft, WorkbenchInvalid


def _world(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    lumen = app.members.create(
        name="Lumen Vale", role="art director", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Hushed"},
        tool_policy=ToolPolicy("inherit", frozenset()),
    )
    reed = app.members.create(
        name="Reed Hollow", role="writer", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Warm"},
        tool_policy=ToolPolicy("inherit", frozenset()),
    )
    project = app.projects.create(
        title="Memory Vendor", brief="A roadside machine that dispenses memories.",
        direction=AestheticDirection("Melancholy and inviting.", (), ()),
    )
    app.members.associate_project(project.id, lumen.id, role="art director", rationale="mood")
    app.members.associate_project(project.id, reed.id, role="writer", rationale="slips")
    return app, project, lumen, reed


def _drafts(lumen_id, reed_id):
    return (
        WorkPieceDraft(
            key="identity", title="Define the machine's visual identity",
            description="Settle the face, materials, and palette of the found machine.",
            owner_id=lumen_id, artifact_expectation="a written visual direction",
        ),
        WorkPieceDraft(
            key="memory", title="Write the first dispensed memory",
            description="One memory the machine might give away on a faded slip.",
            owner_id=reed_id, artifact_expectation="one representative memory slip",
            depends_on=("identity",),
        ),
        WorkPieceDraft(
            key="place", title="Establish the roadside setting",
            description="The closed attraction around the machine.",
            owner_id=lumen_id, artifact_expectation="a place description",
        ),
    )


def test_objective_requires_concrete_completion_criteria(tmp_path):
    app, project, lumen, reed = _world(tmp_path)
    drafts = _drafts(lumen.id, reed.id)
    members = frozenset({lumen.id, reed.id})
    with pytest.raises(WorkbenchInvalid, match="completion criteria"):
        app.workbench.install(
            project_id=project.id, title="Establish the Memory Vendor",
            intent="Make the machine feel real.", criteria=(), pieces=drafts,
            member_ids=members)
    with pytest.raises(WorkbenchInvalid, match="percentage"):
        app.workbench.install(
            project_id=project.id, title="Establish the Memory Vendor",
            intent="Make the machine feel real.",
            criteria=("Concept is 80% developed", "Chris likes it enough"),
            pieces=drafts, member_ids=members)
    with pytest.raises(WorkbenchInvalid, match="concrete"):
        app.workbench.install(
            project_id=project.id, title="Establish the Memory Vendor",
            intent="Make the machine feel real.",
            criteria=("Explore the idea sufficiently", "Keep going until it feels done"),
            pieces=drafts, member_ids=members)
    assert app.workbench.current_objective(project.id) is None
    assert app.workbench.list_project_pieces(project.id) == []


def test_work_piece_owner_must_be_a_project_member(tmp_path):
    app, project, lumen, reed = _world(tmp_path)
    stranger = app.members.create(
        name="Nix Calder", role="object designer", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Tactile"},
        tool_policy=ToolPolicy("inherit", frozenset()),
    )
    with pytest.raises(WorkbenchInvalid, match="Collective member"):
        app.workbench.install(
            project_id=project.id, title="Establish the Memory Vendor",
            intent="Make the machine feel real enough to stand in front of.",
            criteria=(
                "the machine's visual identity is defined",
                "one dispensed memory exists as a representative artifact",
            ),
            pieces=_drafts(lumen.id, stranger.id),
            member_ids=frozenset({lumen.id, reed.id}),
        )
    assert app.workbench.current_objective(project.id) is None
    assert app.workbench.list_objectives(project.id) == []


def test_dependencies_must_reference_pieces_in_the_same_plan(tmp_path):
    app, project, lumen, reed = _world(tmp_path)
    drafts = (
        WorkPieceDraft(
            key="identity", title="Define the machine's visual identity",
            description="Settle the face of the found machine.",
            owner_id=lumen.id,
            depends_on=("missing-key",),
        ),
        WorkPieceDraft(
            key="memory", title="Write the first dispensed memory",
            description="One memory the machine might give away.",
            owner_id=reed.id,
        ),
    )
    with pytest.raises(WorkbenchInvalid, match="unknown piece"):
        app.workbench.install(
            project_id=project.id, title="Establish the Memory Vendor",
            intent="Make the machine feel real enough to stand in front of.",
            criteria=(
                "the machine's visual identity is defined",
                "one dispensed memory exists as a representative artifact",
            ),
            pieces=drafts, member_ids=frozenset({lumen.id, reed.id}),
        )
    assert app.workbench.list_objectives(project.id) == []
    assert app.workbench.list_project_pieces(project.id) == []


def test_install_persists_objective_and_pieces_atomically(tmp_path):
    app, project, lumen, reed = _world(tmp_path)
    objective = app.workbench.install(
        project_id=project.id, title="Establish the Memory Vendor",
        intent="Make the roadside machine feel real enough to stand in front of.",
        criteria=(
            "the machine's visual identity is defined",
            "one dispensed memory exists as a representative artifact",
            "Chris has accepted the direction or asked for a revision",
        ),
        pieces=_drafts(lumen.id, reed.id),
        member_ids=frozenset({lumen.id, reed.id}),
        source="approval_plan",
    )
    assert objective.status == "active"
    assert app.workbench.current_objective(project.id).id == objective.id
    pieces = app.workbench.list_pieces(objective.id)
    assert 2 <= len(pieces) <= 6
    assert {p.status for p in pieces} == {PIECE_QUEUED}
    by_key_title = {p.title: p for p in pieces}
    memory = by_key_title["Write the first dispensed memory"]
    identity = by_key_title["Define the machine's visual identity"]
    assert memory.owner_id == reed.id
    assert memory.dependency_ids == (identity.id,)
    assert identity.dependency_ids == ()
    assert app.workbench.planning_status(project.id) == "ready"


def test_existing_project_without_an_objective_remains_valid(tmp_path):
    app, project, _lumen, _reed = _world(tmp_path)
    assert app.workbench.current_objective(project.id) is None
    assert app.workbench.list_project_pieces(project.id) == []
    assert app.workbench.planning_status(project.id) == "none"
    assert app.projects.get(project.id).title == "Memory Vendor"
    assert app.members.list_project(project.id)


def test_failed_plan_creates_no_partial_rows(tmp_path):
    app, project, lumen, reed = _world(tmp_path)
    app.workbench.record_failure(project.id, "structured output was not a JSON object")
    assert app.workbench.current_objective(project.id) is None
    assert app.workbench.list_objectives(project.id) == []
    assert app.workbench.list_project_pieces(project.id) == []
    record = app.workbench.plan_record(project.id)
    assert record.status == "failed"
    assert "JSON" in record.error
