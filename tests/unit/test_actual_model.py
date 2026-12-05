"""Requested route/model stays on the snapshot; actual runtime identity is recorded separately."""

from __future__ import annotations

from verdell.runtime.bridge import ExecutionBinding
from verdell.runtime.hermes_backend import HermesBackend
from verdell.runtime.spec import ExecutionSpec
from verdell.routing import ResolvedRoute


class _FakeAgent:
    def __init__(self, provider="", model=""):
        self.provider, self.model = provider, model


def test_requested_and_actual_model_persist_independently(world):
    route = world.app.routes.create(label="live-a", provider="deepseek", model="deepseek-chat",
                                    credential_env="DEEPSEEK_API_KEY")
    snapshot = {"route_id": route.id, "label": route.label, "provider": "deepseek", "model": "deepseek-chat",
                "api_mode": "chat_completions", "base_url": "https://api.deepseek.com/v1", "resolved_from": "member-default"}
    seq = world.app.executions.open_segment(world.iris_exec.id, snapshot)
    world.app.executions.set_segment_actual(world.iris_exec.id, seq, provider="deepseek", model="deepseek-flash")
    segment = world.app.executions.segments(world.iris_exec.id)[-1]
    assert segment["route"]["model"] == "deepseek-chat"
    assert segment["route"]["provider"] == "deepseek"
    assert segment["actual_model"] == "deepseek-flash"
    assert segment["actual_provider"] == "deepseek"
    stored = world.app.routes.get(route.id)
    assert stored.model == "deepseek-chat" and stored.provider == "deepseek"
    member = world.app.members.get(world.iris.id)
    assert member.name == "Iris" and member.default_route_id == world.route.id


def test_absent_actual_model_is_not_fabricated(world):
    snapshot = {"route_id": world.route.id, "provider": "custom", "model": "m-a"}
    seq = world.app.executions.open_segment(world.iris_exec.id, snapshot)
    world.app.executions.set_segment_actual(world.iris_exec.id, seq, provider="", model="")
    segment = world.app.executions.segments(world.iris_exec.id)[-1]
    assert segment["actual_model"] == "" and segment["actual_provider"] == ""
    assert segment["route"]["model"] == "m-a"


def test_observed_identity_does_not_copy_requested_when_blank():
    assert HermesBackend.observed_runtime_identity(_FakeAgent()) == ("", "")
    assert HermesBackend.observed_runtime_identity(_FakeAgent("deepseek", "deepseek-flash")) == (
        "deepseek", "deepseek-flash")


def test_provenance_records_actual_model_without_rewriting_requested_route(world):
    snapshot = {"route_id": "rte_x", "provider": "deepseek", "model": "deepseek-chat"}
    binding = ExecutionBinding(
        execution_id=world.iris_exec.id, project_id=world.project.id, member_id=world.iris.id, session_id="vss_x",
        segment_seq=1, route_snapshot=snapshot, workspace=world.project.workspace, tool_policy=world.iris.tool_policy,
        contract=world.iris_obj.contract, palette=world.project.direction.palette, reference_artifact_ids=(),
        handoff_id="", services=world.app, actual_provider="deepseek", actual_model="deepseek-flash",
    )
    artifact = world.app.artifact_tools.submit(
        binding, {"kind": "svg_concept", "title": "concept", "content": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><g id='silhouette'/></svg>"},
        executed_tool="verdell_artifact_submit", session_id="vss_x")
    prov = world.app.ledger.provenance(artifact["artifact_id"])
    assert prov.route["model"] == "deepseek-chat"
    assert prov.extra["actual_model"] == "deepseek-flash"
    assert prov.extra["actual_provider"] == "deepseek"
    assert world.iris.name == "Iris"
    assert world.app.routes.get(world.route.id).model == "m-a"


def test_adapter_kwargs_keep_the_requested_model(world):
    route = world.app.routes.create(label="req", provider="deepseek", model="deepseek-chat",
                                    credential_env="DEEPSEEK_API_KEY")
    resolved = ResolvedRoute(route=route, base_url="https://api.deepseek.com/v1", api_key="secret", source="member-default")
    spec = ExecutionSpec(execution_id="exe_x", session_id="vss_x", segment_seq=1, project_id=world.project.id,
                         member_id=world.iris.id, route=resolved, system_prompt="sys", message="go",
                         tool_policy=world.iris.tool_policy, workspace=world.project.workspace)
    kwargs = HermesBackend.agent_kwargs(spec)
    assert kwargs["model"] == "deepseek-chat" and kwargs["provider"] == "deepseek"
