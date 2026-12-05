"""M2: persistent members execute concurrently on different routes under different structural policies."""

from __future__ import annotations

import json
import os

from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.executions import ExecutionState
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, message_text, text, tool_call

from .conftest import hermes_transcript

CONTRACT = ArtifactContract(purpose="note", media_type="text/markdown")


def _tool_results(request):
    return [message_text(m) for m in request.get("messages", []) if m.get("role") == "tool"]


def iris_model(request):
    if not request.get("tools"):
        return text("title")
    n = len(_tool_results(request))
    if n == 0:
        return tool_call("write_file", {"path": "iris_notes.md", "content": "IRIS WAS HERE"}, "iw")
    if n == 1:
        return tool_call("verdell_artifact_submit", {"kind": "design_note", "title": "notes", "path": "iris_notes.md"}, "is")
    return text("iris done")


def milo_model(request):
    if not request.get("tools"):
        return text("title")
    n = len(_tool_results(request))
    steps = [tool_call("write_file", {"path": "milo_notes.md", "content": "MILO SHOULD NOT WRITE"}, "mw"),
             tool_call("read_file", {"path": "/etc/hostname"}, "mr_outside"),
             tool_call("read_file", {"path": "iris_notes.md"}, "mr_inside")]
    return steps[n] if n < len(steps) else text("milo done")


def _world(app, iris_provider, milo_provider):
    os.environ.update({"M2_IRIS_URL": iris_provider.base_url, "M2_IRIS_KEY": "k1",
                       "M2_MILO_URL": milo_provider.base_url, "M2_MILO_KEY": "k2"})
    r_iris = app.routes.create(label="m2-iris", provider="custom", model="m2-iris-model",
                               base_url_env="M2_IRIS_URL", credential_env="M2_IRIS_KEY")
    r_milo = app.routes.create(label="m2-milo", provider="custom", model="m2-milo-model",
                               base_url_env="M2_MILO_URL", credential_env="M2_MILO_KEY")
    iris = app.members.create(name="Iris", role="concept artist", default_route_id=r_iris.id,
                              identity={IdentityKind.PHILOSOPHY: "silhouette first"},
                              tool_policy=ToolPolicy("iris", frozenset({Capability.WORKSPACE_READ, Capability.WORKSPACE_WRITE,
                                                                        Capability.ARTIFACT_SUBMIT})))
    milo = app.members.create(name="Milo", role="reviewer", default_route_id=r_milo.id,
                              identity={IdentityKind.PHILOSOPHY: "usable downstream"},
                              tool_policy=ToolPolicy("milo", frozenset({Capability.WORKSPACE_READ, Capability.ARTIFACT_READ})))
    project = app.projects.create(title="M2", brief="shared brief", direction=AestheticDirection("dir"))
    iris_obj = app.projects.add_objective(project_id=project.id, title="write", description="write notes",
                                          assigned_member_id=iris.id, contract=CONTRACT)
    milo_obj = app.projects.add_objective(project_id=project.id, title="read", description="read notes",
                                          assigned_member_id=milo.id, contract=CONTRACT)
    return iris, milo, project, iris_obj, milo_obj


def test_members_run_concurrently_on_distinct_routes_and_structural_policies(app):
    iris_p = ScriptedProvider("m2-iris-model", iris_model, delay=0.5)
    milo_p = ScriptedProvider("m2-milo-model", milo_model, delay=0.5)
    iris, milo, project, iris_obj, milo_obj = _world(app, iris_p, milo_p)

    iris_run = app.runner.start(member_id=iris.id, objective_id=iris_obj.id)
    milo_run = app.runner.start(member_id=milo.id, objective_id=milo_obj.id)
    iris_out, milo_out = iris_run.wait(120), milo_run.wait(120)
    assert iris_out.state is ExecutionState.COMPLETED and milo_out.state is ExecutionState.COMPLETED

    # different provider/model routes, truly concurrent
    assert {r.get("model") for r in iris_p.chat_requests()} == {"m2-iris-model"}
    assert {r.get("model") for r in milo_p.chat_requests()} == {"m2-milo-model"}
    assert any(a0 < b1 and b0 < a1 for a0, a1 in iris_p.windows for b0, b1 in milo_p.windows)

    # structural policy: the advertised tools are exactly the policy's tools
    def advertised(provider):
        return sorted(t["function"]["name"] for t in next(r for r in provider.chat_requests() if r.get("tools"))["tools"])
    assert advertised(iris_p) == list(app.backend.tools_for(iris.tool_policy))
    assert advertised(milo_p) == list(app.backend.tools_for(milo.tool_policy))
    assert "write_file" not in advertised(milo_p) and "verdell_artifact_submit" not in advertised(milo_p)

    # Milo's ungranted write never executed; reading outside the workspace was refused; inside was allowed
    milo_tools = [e["executed_tool"] for e in app.executions.tool_events(milo_run.execution_id) if e["phase"] == "start"]
    assert "write_file" not in milo_tools and not (project.workspace / "milo_notes.md").exists()
    milo_rows = [str(r["content"]) for r in hermes_transcript(app, milo_run.record.hermes_session_id) if r["role"] == "tool"]
    assert any("outside the approved workspaces" in c and "/etc/hostname" in c for c in milo_rows)
    assert any("IRIS WAS HERE" in c for c in milo_rows)

    # Iris's real work was captured as an artifact of her execution
    artifact = next(a for a in app.ledger.list_project(project.id))
    assert (artifact.created_by_member_id, artifact.execution_id) == (iris.id, iris_run.execution_id)

    # one project, many runtime sessions; each execution on its own session and route snapshot
    records = app.executions.list_project(project.id)
    assert len({r.hermes_session_id for r in records}) == 2
    assert [app.executions.segments(r.id)[0]["route"]["model"] for r in records] == ["m2-iris-model", "m2-milo-model"]
    iris_p.close(), milo_p.close()


def test_unavailable_route_is_refused_by_name_and_nothing_runs(app):
    iris_p = ScriptedProvider("x", iris_model)
    milo_p = ScriptedProvider("y", milo_model)
    iris, milo, project, iris_obj, milo_obj = _world(app, iris_p, milo_p)
    os.environ.pop("M2_IRIS_KEY")
    try:
        app.runner.start(member_id=iris.id, objective_id=iris_obj.id)
    except Exception as exc:
        assert "M2_IRIS_KEY" in str(exc)
    else:
        raise AssertionError("route without credentials must be refused")
    assert app.executions.list_project(project.id) == []
    assert iris_p.chat_requests() == []
    iris_p.close(), milo_p.close()
