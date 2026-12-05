"""HTTP product surface over verdell-next stores. No Hermes, no live provider."""

from __future__ import annotations

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.application.product import public_text
from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection


def _world(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    route = app.routes.create(label="r-a", provider="custom", model="m-a",
                              base_url_env="U_A", credential_env="K_A")
    iris = app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route.id,
        identity={IdentityKind.PHILOSOPHY: "Shape first.", IdentityKind.TEMPERAMENT: "Curious."},
        tool_policy=ToolPolicy("iris-concept", frozenset({Capability.ARTIFACT_SUBMIT})),
    )
    project = app.projects.create(
        title="Saltmarsh", brief="A coastline remembered by a lighthouse keeper.",
        direction=AestheticDirection("strange and beautiful", ("#24151c",), ("neon",)),
    )
    contract = ArtifactContract(purpose="concept", checks=("svg.well_formed",), media_type="image/svg+xml")
    app.projects.add_objective(project_id=project.id, title="Stage 1", description="draw",
                               assigned_member_id=iris.id, contract=contract)
    execution = app.executions.create(project_id=project.id, member_id=iris.id, objective_id="obj_x",
                                      handoff_id="", tool_policy={}, workspace=str(project.workspace))
    app.ledger.record(
        data=b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="#24151c"/></svg>',
        kind="svg_concept", title="Stage 1 — Melt-Walker", media_type="image/svg+xml",
        provenance={"project_id": project.id, "member_id": iris.id, "execution_id": execution.id,
                    "hermes_session_id": execution.hermes_session_id, "segment_seq": 1,
                    "route": {"model": "m-a"}, "executed_tool": "verdell_artifact_submit", "contract": contract},
    )
    return app, project, iris


def test_public_text_strips_internal_ids():
    raw = "Registered as art_10c849f412814a73 on exe_22bb87d1ba734877 with vss_3ed07cad38604487 as prp_aa11bb22cc33dd44 and wpc_bb22cc33dd44ee55."
    cleaned = public_text(raw)
    assert "art_" not in cleaned and "exe_" not in cleaned and "vss_" not in cleaned
    assert "prp_" not in cleaned and "wpc_" not in cleaned


def test_health_and_projects_hide_provider_identity(tmp_path):
    app, project, iris = _world(tmp_path)
    client = TestClient(build_app(app.product))
    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert health["provider"] == "" and health["model"] == ""
    listed = client.get("/v1/product/projects").json()["projects"]
    assert listed[0]["name"] == "Saltmarsh"
    assert listed[0]["id"] == project.id
    member = listed[0]["collective"][0]
    assert member["name"] == "Iris Vale"
    assert "deepseek" not in str(member).lower()
    assert member.get("provider") in (None, "", {})
    assert listed[0]["recent"][0]["title"] == "Stage 1 — Melt-Walker"
    assert listed[0]["files"][0]["name"] == "Stage 1 — Melt-Walker"
    assert listed[0]["needs_you"] == []
    agents = client.get("/v1/agents").json()["agents"]
    assert agents[0]["name"] == "Iris Vale"
    # Routing is a Settings concern and may be published on the agent summary.
    # The Collective card on the project snapshot still must not carry a provider.
    assert member.get("provider") in (None, "", {})


def test_api_prefix_used_by_the_existing_ui(tmp_path):
    app, project, _iris = _world(tmp_path)
    client = TestClient(build_app(app.product))
    listed = client.get("/api/v1/product/projects").json()["projects"]
    assert listed[0]["id"] == project.id


def test_artifact_preview_bytes(tmp_path):
    app, project, _iris = _world(tmp_path)
    client = TestClient(build_app(app.product))
    file_id = client.get("/v1/product/projects").json()["projects"][0]["files"][0]["id"]
    response = client.get(f"/v1/projects/{project.id}/library/{file_id}/content")
    assert response.status_code == 200
    assert "svg" in response.headers["content-type"]
    assert b"viewBox" in response.content


def test_hello_without_project_is_not_a_project_selection_refusal(tmp_path):
    app, project, _iris = _world(tmp_path)
    client = TestClient(build_app(app.product))
    response = client.post("/v1/product/messages", json={"session_id": "idea-abc", "text": "hello"})
    assert "Select a project" not in response.text
    assert "Collective member" not in response.text
    # No route is configured for Verdell conversation, so the failure is a named
    # route refusal — not a canned fake assistant reply, and not a silent fallback.
    assert response.status_code == 409
    assert response.json()["detail"] == "No model is configured for this work."
    listed = client.get("/v1/product/projects").json()["projects"]
    assert listed[0]["id"] == project.id
    assert all(m["name"] != "Verdell" for m in listed[0]["collective"])


def test_unbound_sessions_are_independent_and_are_not_member_chat(tmp_path):
    app, project, iris = _world(tmp_path)
    first = app.conversations.open(project_id="idea-one", member_id="verdell")
    app.conversations.add_message(first.id, "user", "hello")
    app.conversations.add_message(first.id, "assistant", "Hello. I'm Verdell.")
    second = app.conversations.open(project_id="idea-two", member_id="verdell")
    app.conversations.add_message(second.id, "user", "a new idea")
    member = app.conversations.open(project_id=project.id, member_id=iris.id)
    app.conversations.add_message(member.id, "user", "talk to Iris")
    client = TestClient(build_app(app.product))
    idea_one = client.get("/v1/product/sessions/idea-one").json()["messages"]
    idea_two = client.get("/v1/product/sessions/idea-two").json()["messages"]
    project_view = client.get(f"/v1/product/sessions/{project.id}").json()["messages"]
    assert [m["content"] for m in idea_one] == ["hello", "Hello. I'm Verdell."]
    assert [m["content"] for m in idea_two] == ["a new idea"]
    assert project_view == []
    opened = client.post("/v1/conversations", json={"session_id": f"{project.id}-{iris.id}", "agent_id": iris.id})
    assert opened.status_code == 200
    history = client.get(f"/v1/conversations/{opened.json()['conversation_id']}/messages").json()["messages"]
    assert history[0]["content"] == "talk to Iris"
    assert opened.json()["member_name"] == "Iris Vale"


def test_autonomy_writes_persist(tmp_path):
    app, _project, _iris = _world(tmp_path)
    client = TestClient(build_app(app.product))
    response = client.put("/v1/autonomy", json={"profile": "high"})
    assert response.status_code == 200
    assert client.get("/v1/autonomy").json()["autonomy"]["profile"] == "high"
