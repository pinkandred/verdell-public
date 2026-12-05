"""First objective and workbench on the product API. No Hermes."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.concepting import MAKE_MARKER, PLAN_MARKER
from verdell.application.http import build_app
from verdell.application.planning import PLANNING_MARKER
from verdell.application.proposals import ProposedMember
from verdell.collective import IdentityKind, ToolPolicy
from verdell.identity import VERDELL_ID, VERDELL_NAME
from verdell.projects import AestheticDirection
from verdell.workbench import WorkPieceDraft


PLAN = {
    "objective": {
        "title": "Establish the Memory Vendor as a found object",
        "intent": "Make the roadside machine feel real enough to stand in front of.",
        "completion_criteria": [
            "the machine's visual identity is defined",
            "one dispensed memory exists as a representative artifact",
            "the roadside mood is clearly established",
            "Chris has accepted the direction or asked for a revision",
        ],
    },
    "work_pieces": [
        {
            "key": "identity",
            "title": "Define the machine's visual identity",
            "description": "Settle palette, materials, and the face of the machine.",
            "owner": "Lumen Vale",
            "artifact_expectation": "a written visual direction",
            "depends_on": [],
        },
        {
            "key": "memory",
            "title": "Write the first dispensed memory",
            "description": "One memory slip the machine might give away.",
            "owner": "Reed Hollow",
            "artifact_expectation": "one representative memory slip",
            "depends_on": ["identity"],
        },
        {
            "key": "place",
            "title": "Establish the roadside setting",
            "description": "The closed attraction that still holds the machine.",
            "owner": "Lumen Vale",
            "artifact_expectation": "a place description",
            "depends_on": [],
        },
    ],
}

CONCEPT_PLAN = {
    "exploring": "The machine is still only a description.",
    "rationale": "One found-object study lets you feel the melancholy before production.",
    "artifacts": [{
        "key": "machine", "title": "The roadside machine",
        "purpose": "Whether the found-object direction holds",
        "kind": "form study", "medium": "visual", "owner": "Lumen Vale", "form": "svg",
    }],
}
CONCEPT_MAKE = {
    "title": "The roadside machine",
    "body": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#3d2c1e"/></svg>',
    "media": "image/svg+xml",
}


def _app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


def _proposal(app, session="idea-x", title="Memory Vendor"):
    conversation = app.conversations.open(project_id=session, member_id=VERDELL_ID)
    app.conversations.add_message(conversation.id, "user", "a mysterious vending machine of memories")
    app.conversations.add_message(conversation.id, "assistant", "Melancholy, not scary. I can see it.")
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
    return conversation, record


def _script_plan(app, payload=PLAN):
    seen = []

    def complete_once(*, scope_key, system_prompt, message, project_id="", role="conversation", **_kwargs):
        seen.append({"role": role, "marker": PLANNING_MARKER in system_prompt,
                     "concept": PLAN_MARKER in system_prompt,
                     "project_id": project_id, "scope_key": scope_key,
                     "projects": [p.id for p in app.projects.list()]})
        if PLAN_MARKER in system_prompt:
            return json.dumps(CONCEPT_PLAN), {"model": "conversation-model", "resolved_from": "global_role"}
        if MAKE_MARKER in system_prompt:
            return json.dumps(CONCEPT_MAKE), {"model": "conversation-model", "resolved_from": "global_role"}
        return json.dumps(payload), {"model": "conversation-model", "resolved_from": "global_role"}

    app.runner.complete_once = complete_once
    app.product.concepting.run_inline = True
    return seen


def _establish(client, project_id):
    return client.post(f"/v1/product/projects/{project_id}/concept", json={"action": "approve"})


def test_approved_project_triggers_planning_after_creation(tmp_path):
    app = _app(tmp_path)
    conversation, record = _proposal(app)
    seen = _script_plan(app)
    client = TestClient(build_app(app.product))
    assert app.projects.list() == []
    body = client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id}).json()
    project_id = body["project_id"]
    assert body.get("objective") is None
    assert body["concept"]["status"] == "presenting"
    assert not any(row["marker"] for row in seen)
    assert any(row["concept"] for row in seen)
    established = _establish(client, project_id).json()
    assert established["objective"]["title"] == PLAN["objective"]["title"]
    assert any(row["marker"] for row in seen)
    objective = client.get(f"/v1/product/projects/{project_id}/objective").json()
    assert objective["objective"]["title"] == PLAN["objective"]["title"]
    assert len(objective["objective"]["completion_criteria"]) >= 2
    bench = client.get(f"/v1/product/projects/{project_id}/workbench").json()
    assert 2 <= len(bench["workbench"]) <= 6
    names = {m.name for m in app.members.list_project(project_id)}
    assert {item["owner"] for item in bench["workbench"]} <= names
    by_title = {item["title"]: item for item in bench["workbench"]}
    memory = by_title["Write the first dispensed memory"]
    assert memory["depends_on"][0]["title"] == "Define the machine's visual identity"
    assert all(dep["id"].startswith("wpc_") for item in bench["workbench"] for dep in item["depends_on"])
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["current_objective"]["title"] == PLAN["objective"]["title"]
    assert snapshot["workbench"]
    assert snapshot["deliverables"] == []
    assert [i for i in snapshot["needs_you"] if i.get("needs_user")] == []
    # ACTIVE is what is actually running. A planned objective is shown as the objective, not as activity.
    assert snapshot["active"] == []
    assert snapshot["files"]  # Concept Artifacts remain in the library
    assert app.ledger.list_project(project_id)
    assert all(e.member_id == VERDELL_ID for e in app.executions.list_project(project_id))
    assert all(item["status"] == "queued" for item in snapshot["workbench"])
    assert app.conversations.get(conversation.id).project_id == project_id


def test_planning_happens_after_project_creation_not_before(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    seen = _script_plan(app)
    client = TestClient(build_app(app.product))
    view = client.get("/v1/product/sessions/idea-x").json()
    assert view["proposal"]["id"] == record.id
    assert app.projects.list() == []
    assert seen == []
    client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id})
    assert seen and seen[0]["projects"]


def test_unapproved_proposal_does_not_plan(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    seen = _script_plan(app)
    client = TestClient(build_app(app.product))
    client.get("/v1/product/sessions/idea-x")
    assert seen == []
    assert app.projects.list() == []
    deferred = client.post("/v1/product/defer", json={"session_id": "idea-x", "proposal_id": record.id})
    assert deferred.status_code == 200
    assert seen == []
    assert app.projects.list() == []


def test_malformed_planner_result_creates_no_partial_workbench(tmp_path):
    app = _app(tmp_path)
    conversation, record = _proposal(app)

    def complete_once(**_kwargs):
        return "I would love to plan this now {{{ not json", {}

    app.runner.complete_once = complete_once
    app.product.concepting.run_inline = True
    client = TestClient(build_app(app.product))
    body = client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id}).json()
    project_id = body["project_id"]
    assert app.projects.get(project_id).title == "Memory Vendor"
    assert [m.name for m in app.members.list_project(project_id)] == ["Lumen Vale", "Reed Hollow"]
    assert app.conversations.get(conversation.id).project_id == project_id
    assert app.workbench.current_objective(project_id) is None
    assert app.workbench.list_objectives(project_id) == []
    assert app.workbench.list_project_pieces(project_id) == []
    assert app.workbench.planning_status(project_id) == "none"
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["workbench"] == []
    assert snapshot["current_objective"] is None
    assert [i for i in snapshot["needs_you"] if i.get("needs_user")] == []
    assert snapshot["planning"]["status"] == "none"
    later = client.get(f"/v1/product/sessions/{project_id}").json()
    assert [i for i in later["needs_you"] if i.get("needs_user")] == []


def test_planner_failure_does_not_roll_back_the_project(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    app.product.concepting.run_inline = True

    def complete_once(**_kwargs):
        raise RuntimeError("no conversation route")

    app.runner.complete_once = complete_once
    client = TestClient(build_app(app.product))
    body = client.post("/v1/product/approve", json={"session_id": "idea-x", "proposal_id": record.id}).json()
    project_id = body["project_id"]
    assert body.get("objective") is None
    assert app.projects.get(project_id)
    assert app.workbench.planning_status(project_id) == "none"
    assert app.concepts.for_project(project_id).status == "failed"


def test_existing_project_can_plan_explicitly_without_backfill_on_startup(tmp_path):
    app = _app(tmp_path)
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
        title="Saltmarsh", brief="a tidal mystery",
        direction=AestheticDirection("strange", ("#24151c",), ()),
    )
    app.members.associate_project(project.id, lumen.id, role="art director", rationale="already here")
    app.members.associate_project(project.id, reed.id, role="writer", rationale="already here")
    client = TestClient(build_app(app.product))
    listed = client.get("/v1/product/projects").json()["projects"][0]
    assert listed["current_objective"] is None
    assert listed["workbench"] == []
    assert listed["planning"]["status"] == "none"
    _script_plan(app)
    planned = client.post(f"/v1/product/projects/{project.id}/plan")
    assert planned.status_code == 200, planned.text
    body = planned.json()
    assert body["objective"]["title"] == PLAN["objective"]["title"]
    assert 2 <= len(body["workbench"]) <= 6
    again = client.post(f"/v1/product/projects/{project.id}/plan").json()
    assert again["objective"]["id"] == body["objective"]["id"]


def test_workshop_snapshot_renders_owners_and_dependencies(tmp_path):
    app = _app(tmp_path)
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
        direction=AestheticDirection("Melancholy.", (), ()),
    )
    app.members.associate_project(project.id, lumen.id, role="art director", rationale="mood")
    app.members.associate_project(project.id, reed.id, role="writer", rationale="slips")
    app.workbench.install(
        project_id=project.id, title="Establish the Memory Vendor",
        intent="Make the machine feel real enough to stand in front of.",
        criteria=(
            "the machine's visual identity is defined",
            "one dispensed memory exists as a representative artifact",
        ),
        pieces=(
            WorkPieceDraft(
                key="identity", title="Define the machine's visual identity",
                description="Settle the face of the found machine.",
                owner_id=lumen.id, artifact_expectation="visual direction",
            ),
            WorkPieceDraft(
                key="memory", title="Write the first dispensed memory",
                description="One memory the machine might give away.",
                owner_id=reed.id, artifact_expectation="a memory slip",
                depends_on=("identity",),
            ),
        ),
        member_ids=frozenset({lumen.id, reed.id}),
    )
    client = TestClient(build_app(app.product))
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["current_objective"]["title"] == "Establish the Memory Vendor"
    owners = {item["title"]: item["owner"] for item in snapshot["workbench"]}
    assert owners["Define the machine's visual identity"] == "Lumen Vale"
    assert owners["Write the first dispensed memory"] == "Reed Hollow"
    memory = next(item for item in snapshot["workbench"] if item["title"].startswith("Write"))
    assert memory["depends_on"][0]["title"] == "Define the machine's visual identity"
    assert snapshot["deliverables"] == []
    assert VERDELL_NAME not in {m["name"] for m in snapshot["collective"]}
