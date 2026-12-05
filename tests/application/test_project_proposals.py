"""Conversational project creation on the product API. No Hermes, no live provider."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.concepting import MAKE_MARKER, PLAN_MARKER
from verdell.application.http import build_app
from verdell.application.proposals import ProposedMember
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.identity import VERDELL_ID, VERDELL_NAME
from verdell.projects import AestheticDirection


def _app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


def _proposal(app, session="idea-x", title="Memory Vendor"):
    conversation = app.conversations.open(project_id=session, member_id=VERDELL_ID)
    app.conversations.add_message(conversation.id, "user", "a mysterious vending machine of memories")
    app.conversations.add_message(conversation.id, "assistant", "Melancholy, not scary. I can see it.")
    execution = app.executions.create(
        project_id=session, member_id=VERDELL_ID, objective_id="", handoff_id="",
        tool_policy={}, workspace=str(app.data_dir / "conversations" / session),
    )
    app.conversations.set_execution(conversation.id, execution.id)
    record = app.proposals.record(
        conversation_id=conversation.id, session_id=session, title=title,
        summary="A roadside machine that dispenses memories.",
        direction="Melancholy and inviting, like an abandoned attraction.",
        members=(
            ProposedMember("Lumen Vale", "art director", "Hushed and exacting", "Holds the visual melancholy."),
            ProposedMember("Reed Hollow", "narrative designer", "Warm, slightly haunted", "Writes the dispensed memories."),
        ),
        approach=("Settle the roadside mood and palette.", "Describe the machine as a found object."),
    )
    return conversation, execution, record


def _script_concept(app):
    def complete_once(*, system_prompt, **_kwargs):
        if PLAN_MARKER in system_prompt:
            return json.dumps({
                "exploring": "The machine is still prose.",
                "rationale": "One study.",
                "artifacts": [{"key": "a", "title": "The machine", "purpose": "feel the direction",
                               "kind": "form study", "medium": "visual", "owner": "Lumen Vale", "form": "svg"}],
            }), {}
        if MAKE_MARKER in system_prompt:
            return json.dumps({
                "title": "The machine",
                "body": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 4 4"><rect width="4" height="4"/></svg>',
                "media": "image/svg+xml",
            }), {}
        return json.dumps({"kind": "chat"}), {}

    app.runner.complete_once = complete_once
    app.product.concepting.run_inline = True


def test_awaiting_proposal_is_needs_you_and_not_a_project(tmp_path):
    app = _app(tmp_path)
    _conversation, _execution, record = _proposal(app)
    client = TestClient(build_app(app.product))
    view = client.get("/v1/product/sessions/idea-x").json()
    assert view["proposal"]["name"] == "Memory Vendor"
    assert view["proposal"]["status"] == "awaiting_user"
    assert [m["name"] for m in view["proposal"]["collective"]] == ["Lumen Vale", "Reed Hollow"]
    assert view["needs_you"][0]["kind"] == "proposal"
    assert view["needs_you"][0]["needs_user"] is True
    assert "Lumen Vale" in view["needs_you"][0]["title"] or "Memory Vendor" in view["needs_you"][0]["title"]
    assert app.projects.list() == []
    listed = client.get("/v1/product/projects").json()["projects"]
    assert listed == []


def test_approve_creates_project_and_collective_and_rebinds_the_conversation(tmp_path):
    app = _app(tmp_path)
    conversation, execution, record = _proposal(app)
    _script_concept(app)
    client = TestClient(build_app(app.product))
    response = client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id})
    assert response.status_code == 200, response.text
    body = response.json()
    project_id = body["project_id"]
    assert project_id.startswith("prj_")
    assert body["member_name"] == VERDELL_NAME
    project = app.projects.get(project_id)
    assert project.title == "Memory Vendor"
    assert "memories" in project.brief.lower()
    names = [m.name for m in app.members.list_project(project_id)]
    assert names == ["Lumen Vale", "Reed Hollow"]
    for member in app.members.list_project(project_id):
        assert member.id != VERDELL_ID
        assert member.default_route_id == ""
        assert "deepseek" not in member.identity_text().lower()
        assert "claude" not in member.identity_text().lower()
        blob = member.identity_text().lower()
        assert "gpt" not in blob
    bound = app.conversations.get(conversation.id)
    assert bound.project_id == project_id
    assert app.executions.get(execution.id).project_id == project_id
    history = client.get(f"/v1/product/sessions/{project_id}").json()["messages"]
    assert history[0]["content"] == "a mysterious vending machine of memories"
    assert history[1]["role"] == "assistant"
    assert history[-1]["role"] == "assistant"
    assert any("Memory Vendor" in m["content"] for m in history if m["role"] == "assistant")
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["id"] == project_id
    assert snapshot["name"] == "Memory Vendor"
    assert {m["name"] for m in snapshot["collective"]} == {"Lumen Vale", "Reed Hollow"}
    assert all(m["name"] != VERDELL_NAME for m in snapshot["collective"])
    asking = [i for i in snapshot["needs_you"] if i.get("needs_user")]
    assert asking and asking[0]["kind"] == "concept"
    assert snapshot["workbench"] == []
    assert snapshot["current_objective"] is None
    assert snapshot["planning"]["status"] == "none"
    assert snapshot["concept"]["status"] == "presenting"
    assert app.workbench.list_objectives(project_id) == []
    later = client.get(f"/v1/product/sessions/{project_id}").json()
    assert later["proposal"] is None
    assert later["concept"]["status"] == "presenting"
    assert record.id == app.proposals.get(record.id).id
    assert app.proposals.get(record.id).status == "approved"
    assert app.proposals.get(record.id).project_id == project_id


def test_keep_talking_does_not_create_a_project_and_clears_needs_you(tmp_path):
    app = _app(tmp_path)
    conversation, _execution, record = _proposal(app)
    client = TestClient(build_app(app.product))
    response = client.post("/v1/product/defer", json={"session_id": "idea-x", "proposal_id": record.id})
    assert response.status_code == 200, response.text
    assert response.json()["deferred"] is True
    assert app.projects.list() == []
    assert app.proposals.get(record.id).status == "deferred"
    view = client.get("/v1/product/sessions/idea-x").json()
    assert view["proposal"] is None
    assert view["needs_you"] == []
    assert [m["content"] for m in view["messages"]][0] == "a mysterious vending machine of memories"
    assert app.conversations.get(conversation.id).project_id == "idea-x"


def test_existing_selected_project_snapshot_is_not_a_new_project_proposal(tmp_path):
    app = _app(tmp_path)
    route = app.routes.create(label="r-a", provider="custom", model="m-a",
                              base_url_env="U_A", credential_env="K_A")
    iris = app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route.id,
        identity={IdentityKind.PHILOSOPHY: "Shape first."},
        tool_policy=ToolPolicy("iris", frozenset({Capability.ARTIFACT_SUBMIT})),
    )
    project = app.projects.create(
        title="Saltmarsh", brief="a tidal mystery",
        direction=AestheticDirection("strange", ("#24151c",), ()),
    )
    app.members.associate_project(project.id, iris.id, role="concept artist", rationale="already here")
    client = TestClient(build_app(app.product))
    listed = client.get("/v1/product/projects").json()["projects"]
    assert listed[0]["id"] == project.id
    assert listed[0]["needs_you"] == []
    assert listed[0]["collective"][0]["name"] == "Iris Vale"
    assert listed[0]["current_objective"] is None
    assert listed[0]["workbench"] == []
    assert listed[0]["planning"]["status"] == "none"
    view = client.get(f"/v1/product/sessions/{project.id}").json()
    assert view["proposal"] is None
    assert len(app.projects.list()) == 1


def test_approve_adopts_an_existing_member_instead_of_duplicating(tmp_path):
    app = _app(tmp_path)
    route = app.routes.create(label="r-a", provider="custom", model="m-a",
                              base_url_env="U_A", credential_env="K_A")
    existing = app.members.create(
        name="Lumen Vale", role="someone else", default_route_id=route.id,
        identity={IdentityKind.PHILOSOPHY: "Already herself."},
        tool_policy=ToolPolicy("inherit", frozenset()),
    )
    _conversation, _execution, record = _proposal(app)
    _script_concept(app)
    client = TestClient(build_app(app.product))
    project_id = client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id}).json()["project_id"]
    members = app.members.list_project(project_id)
    assert [m.name for m in members] == ["Lumen Vale", "Reed Hollow"]
    assert members[0].id == existing.id
    assert members[0].identity[IdentityKind.PHILOSOPHY] == "Already herself."
