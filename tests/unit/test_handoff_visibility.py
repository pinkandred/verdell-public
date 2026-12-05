"""Handoff visibility: companions of included artifacts are readable; unrelated artifacts are not."""

from __future__ import annotations

import pytest

from verdell.artifacts.models import RelationKind
from verdell.runtime.bridge import ExecutionBinding

from .conftest import HUMAN


def test_handoff_exposes_companion_but_not_unrelated_artifacts(world):
    concept = world.record(kind="svg_concept")
    note = world.record(kind="design_note", relations=[(RelationKind.COMPANION_OF, concept.id)])
    unrelated = world.record(kind="design_note")
    handoff = world.app.handoffs.create(from_execution_id=world.iris_exec.id, to_member_id=world.milo.id,
                                        objective_id=world.milo_obj.id, artifact_ids=(concept.id,), created_by=HUMAN)
    assert handoff.artifact_ids == (concept.id,)
    visible = world.app.handoffs.receiver_visible_ids(handoff)
    assert visible == (concept.id, note.id)
    assert unrelated.id not in visible

    ctx = world.app.context.resolve(member_id=world.milo.id, objective_id=world.milo_obj.id, handoff_id=handoff.id)
    assert set(ctx.visible_artifact_ids) == {concept.id, note.id}
    assert unrelated.id not in ctx.visible_artifact_ids
    assert "IRIS-PHILOSOPHY" not in ctx.system_prompt() + ctx.task_message()

    reopened = type(world.app)(world.app.data_dir)
    again = reopened.handoffs.receiver_visible_ids(reopened.handoffs.get(handoff.id))
    assert again == (concept.id, note.id)


def test_milo_reads_companion_through_artifact_tool_and_unrelated_is_denied(world):
    concept = world.record(kind="svg_concept")
    note = world.record(kind="design_note", relations=[(RelationKind.COMPANION_OF, concept.id)])
    unrelated = world.record(kind="design_note")
    handoff = world.app.handoffs.create(from_execution_id=world.iris_exec.id, to_member_id=world.milo.id,
                                        objective_id=world.milo_obj.id, artifact_ids=(concept.id,), created_by=HUMAN)
    ctx = world.app.context.resolve(member_id=world.milo.id, objective_id=world.milo_obj.id, handoff_id=handoff.id)
    binding = ExecutionBinding(
        execution_id="exe_milo", project_id=world.project.id, member_id=world.milo.id, session_id="vss_x",
        segment_seq=1, route_snapshot={"model": "m-b"}, workspace=world.project.workspace,
        tool_policy=world.milo.tool_policy, contract=world.milo_obj.contract, palette=world.project.direction.palette,
        reference_artifact_ids=(), handoff_id=handoff.id, services=world.app,
        visible_artifact_ids=set(ctx.visible_artifact_ids),
    )
    tools = world.app.artifact_tools
    concept_payload = tools.read(binding, {"artifact_id": concept.id}, executed_tool="verdell_artifact_read",
                                 session_id="")
    note_payload = tools.read(binding, {"artifact_id": note.id}, executed_tool="verdell_artifact_read", session_id="")
    assert concept_payload["artifact_id"] == concept.id
    assert note_payload["artifact_id"] == note.id and "content" in note_payload
    with pytest.raises(PermissionError, match=unrelated.id):
        tools.read(binding, {"artifact_id": unrelated.id}, executed_tool="verdell_artifact_read", session_id="")
