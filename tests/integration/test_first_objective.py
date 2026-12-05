"""Approved project → first objective → workbench, through the conversational front door."""

from __future__ import annotations

import json
import os

from fastapi.testclient import TestClient

from tests.integration.studio_script import concept_make_json, concept_plan_json, marker_of, proposal_json, user_of
from verdell.application.concepting import MAKE_MARKER, PLAN_MARKER
from verdell.application.crystallization import CLASSIFY_MARKER, REFINE_MARKER
from verdell.application.http import build_app
from verdell.creative.genesis import MARKERS
from verdell.application.planning import PLANNING_MARKER
from verdell.identity import VERDELL_ID
from verdell.proof.simulation import ScriptedProvider, text

IDEA = (
    "Create a tiny fictional weather station that only records weather from places that no longer exist. "
    "It should feel scientific, lonely, and slightly impossible — not horror."
)

WEATHER_PROPOSAL = proposal_json("Lost Weather Station", [("Maren Quill", "observational writer"),
                                                         ("Ivo Finch", "instrument designer")],
                                 first="Establish the Lost Weather Station",
                                 summary="A tiny station that records weather only from places that no longer exist.")

WEATHER_PLAN = {
    "objective": {
        "title": "Establish the Lost Weather Station",
        "intent": "Give the station a scientific, lonely, slightly impossible presence before anything is produced.",
        "completion_criteria": [
            "the station's observational voice is defined",
            "one representative reading from a vanished place exists",
            "the station's relationship to weather that can no longer happen is clearly established",
            "Chris has accepted the direction or asked for a revision",
        ],
    },
    "work_pieces": [
        {
            "key": "voice",
            "title": "Define the station's observational voice",
            "description": "How the instruments speak: spare, scientific, a little homesick.",
            "owner": "Maren Quill",
            "artifact_expectation": "a written voice direction",
            "depends_on": [],
        },
        {
            "key": "instruments",
            "title": "Design the instrument wall",
            "description": "The gauges, paper, and quiet machinery of a station that should not still be working.",
            "owner": "Ivo Finch",
            "artifact_expectation": "instrument-wall description",
            "depends_on": [],
        },
        {
            "key": "reading",
            "title": "Write the first vanished-place reading",
            "description": "One observation taken from a place that no longer exists.",
            "owner": "Maren Quill",
            "artifact_expectation": "one representative reading",
            "depends_on": ["voice"],
        },
        {
            "key": "relation",
            "title": "Establish how the station records impossible weather",
            "description": "The relationship between the instruments and weather that can no longer happen.",
            "owner": "Ivo Finch",
            "artifact_expectation": "a short relational note",
            "depends_on": ["instruments"],
        },
    ],
}


def _blob(request: dict) -> str:
    return json.dumps(request).lower()


def _studio(request: dict) -> dict | None:
    """The crystallization judgements for the weather idea (research is switched off in tests)."""
    marker = marker_of(request)
    if marker == MARKERS["seed reading"]:
        latest = user_of(request).rsplit("Chris's latest message:", 1)[-1].lower()
        if "weather station" in latest or "no longer exist" in latest:
            return text(json.dumps({"kind": "seed", "brief": latest.strip(), "visual": False,
                                    "first_read": "A lonely instrument hut for vanished places. Let me shape it."}))
        return text(json.dumps({"kind": "chat"}))
    if marker == MARKERS["brief constraints"]:
        return text(json.dumps({"constraints": [{"text": "not horror", "kind": "avoid"}]}))
    if marker == MARKERS["proposal"]:
        return text(WEATHER_PROPOSAL)
    if marker == CLASSIFY_MARKER:
        return text(json.dumps({"kind": "chat"}))
    if marker == REFINE_MARKER:
        return text(json.dumps({"changed": False}))
    return None


def _talker(request: dict) -> dict:
    blob = _blob(request)
    if PLAN_MARKER.lower() in blob:
        return text(concept_plan_json(title="Station voice", kind="sample passage",
                                      medium="writing", form="text", owner="Maren Quill"))
    if MAKE_MARKER.lower() in blob:
        return text(concept_make_json(title="Station voice", form="text"))
    if PLANNING_MARKER.lower() in blob:
        return text(json.dumps(WEATHER_PLAN))
    scripted = _studio(request)
    if scripted is not None:
        return scripted
    if "what are we working on first" in blob:
        return text(
            "We're establishing the Lost Weather Station — a scientific, lonely outpost "
            "that records weather from places that no longer exist. First, Maren is defining "
            "the observational voice, and Ivo is designing the instrument wall."
        )
    if "hello" in blob or "just testing" in blob:
        return text("Hello. I'm Verdell — what's on your mind?")
    return text("I'm Verdell, and I heard you.")


def _malformed_plan(request: dict) -> dict:
    blob = _blob(request)
    if PLANNING_MARKER.lower() in blob:
        return text("Here is a plan {{{ not json")
    scripted = _studio(request)
    if scripted is not None:
        return scripted
    return text("A tiny weather station for vanished places. Scientific and lonely.")


def _conversation_route(app, provider, *, label="sim-weather", model="sim-weather",
                        url_env="VERDELL_WEATHER_URL", key_env="VERDELL_WEATHER_KEY"):
    os.environ[url_env] = provider.base_url
    os.environ[key_env] = "sim-key"
    route = app.routes.create(label=label, provider="custom", model=model,
                              base_url_env=url_env, credential_env=key_env)
    app.routes.set_policy(scope="global", scope_id="", role="conversation",
                          account="custom", model=model, route_id=route.id)
    return route


def test_approved_weather_station_gets_a_first_objective_and_workbench(app):
    provider = ScriptedProvider("sim-weather", _talker)
    try:
        route = _conversation_route(app, provider)
        app.product.crystallizer.run_inline = True
        app.product.concepting.run_inline = True
        client = TestClient(build_app(app.product))
        first = client.post("/v1/product/messages", json={"session_id": "idea-weather", "text": IDEA})
        assert first.status_code == 200, first.text
        proposal = first.json()["proposal"]
        assert proposal["name"] == "Lost Weather Station"
        assert "project_id" not in first.json()
        assert app.projects.list() == []
        assert app.workbench.planning_status("idea-weather") == "none"

        approved = client.post("/v1/product/approve", json={
            "session_id": "idea-weather", "proposal_id": proposal["id"],
        })
        assert approved.status_code == 200, approved.text
        project_id = approved.json()["project_id"]
        project = app.projects.get(project_id)
        assert project.title == "Lost Weather Station"
        names = [m.name for m in app.members.list_project(project_id)]
        assert names == ["Maren Quill", "Ivo Finch"]
        assert approved.json().get("objective") is None
        assert approved.json()["concept"]["status"] == "presenting"
        assert app.workbench.current_objective(project_id) is None
        established = client.post(f"/v1/product/projects/{project_id}/concept", json={"action": "approve"})
        assert established.status_code == 200, established.text

        objective = client.get(f"/v1/product/projects/{project_id}/objective").json()["objective"]
        assert objective["title"] == WEATHER_PLAN["objective"]["title"]
        assert objective["status"] == "active"
        assert len(objective["completion_criteria"]) >= 2
        assert not any("%" in item for item in objective["completion_criteria"])

        bench = client.get(f"/v1/product/projects/{project_id}/workbench").json()
        pieces = bench["workbench"]
        assert 2 <= len(pieces) <= 6
        member_ids = {m.id for m in app.members.list_project(project_id)}
        member_names = {m.name for m in app.members.list_project(project_id)}
        assert {item["owner"] for item in pieces} <= member_names
        assert {item["owner_id"] for item in pieces} <= member_ids
        piece_ids = {item["id"] for item in pieces}
        for item in pieces:
            for dep in item["depends_on"]:
                assert dep["id"] in piece_ids
        reading = next(item for item in pieces if item["title"].startswith("Write the first"))
        assert reading["depends_on"][0]["title"] == "Define the station's observational voice"

        snapshot = client.get("/v1/product/projects").json()["projects"]
        chosen = next(p for p in snapshot if p["id"] == project_id)
        assert chosen["current_objective"]["title"] == objective["title"]
        assert chosen["workbench"]
        assert chosen["deliverables"] == []
        assert chosen["files"]  # Concept Artifacts stay in the library
        assert [i for i in chosen["needs_you"] if i.get("needs_user")] == []
        # ACTIVE is what is actually running; a planned objective is not activity.
        assert chosen["active"] == []
        assert all(item["status"] == "queued" for item in chosen["workbench"])
        assert app.ledger.list_project(project_id)
        assert all(e.member_id == VERDELL_ID for e in app.executions.list_project(project_id))
        evals = app.executions.list_project(f"eval:{project_id}")
        assert evals
        requested = app.executions.segments(evals[0].id)[0]["route"]
        assert requested["model"] == "sim-weather"
        assert requested["resolved_from"] == "global_role"
        assert app.executions.tool_events(evals[0].id) == []
        assert route.model == "sim-weather"

        history = client.get(f"/v1/product/sessions/{project_id}").json()["messages"]
        assert history[0]["content"] == IDEA
        follow = client.post("/v1/product/messages", json={
            "session_id": project_id, "project_id": project_id,
            "text": "What are we working on first?",
        })
        assert follow.status_code == 200, follow.text
        reply = follow.json()["reply"].lower()
        assert "weather" in reply or "station" in reply or "voice" in reply
        assert follow.json()["project_id"] == project_id
        assert "proposal" not in follow.json()
        chat = json.dumps(provider.chat_requests())
        assert "Current objective: Establish the Lost Weather Station" in chat
        assert PLANNING_MARKER in chat
    finally:
        provider.close()


def test_casual_conversation_does_not_plan(app):
    provider = ScriptedProvider("sim-casual-plan", _talker)
    try:
        _conversation_route(app, provider, label="sim-casual-plan", model="sim-casual-plan",
                            url_env="VERDELL_CASUAL_PLAN_URL", key_env="VERDELL_CASUAL_PLAN_KEY")
        client = TestClient(build_app(app.product))
        hello = client.post("/v1/product/messages", json={"session_id": "idea-casual-plan", "text": "hello"})
        assert hello.status_code == 200, hello.text
        assert "proposal" not in hello.json()
        testing = client.post("/v1/product/messages", json={
            "session_id": "idea-casual-plan", "text": "I was just testing whether you could talk.",
        })
        assert testing.status_code == 200, testing.text
        assert "proposal" not in testing.json()
        assert app.projects.list() == []
        chat = json.dumps(provider.chat_requests()).lower()
        assert PLANNING_MARKER.lower() not in chat
    finally:
        provider.close()


def test_malformed_planning_keeps_the_approved_project(app):
    provider = ScriptedProvider("sim-bad-plan", _malformed_plan)
    try:
        _conversation_route(app, provider, label="sim-bad-plan", model="sim-bad-plan",
                            url_env="VERDELL_BAD_PLAN_URL", key_env="VERDELL_BAD_PLAN_KEY")
        app.product.crystallizer.run_inline = True
        app.product.concepting.run_inline = True
        client = TestClient(build_app(app.product))
        first = client.post("/v1/product/messages", json={"session_id": "idea-bad-plan", "text": IDEA})
        assert first.status_code == 200, first.text
        proposal = first.json()["proposal"]
        approved = client.post("/v1/product/approve", json={
            "session_id": "idea-bad-plan", "proposal_id": proposal["id"],
        })
        assert approved.status_code == 200, approved.text
        project_id = approved.json()["project_id"]
        assert app.projects.get(project_id).title == "Lost Weather Station"
        assert [m.name for m in app.members.list_project(project_id)] == ["Maren Quill", "Ivo Finch"]
        conversation = app.conversations.for_member(project_id, VERDELL_ID)
        assert conversation is not None
        assert conversation.project_id == project_id
        assert app.workbench.current_objective(project_id) is None
        assert app.workbench.list_objectives(project_id) == []
        assert app.workbench.list_project_pieces(project_id) == []
        assert app.workbench.planning_status(project_id) == "none"
        snapshot = client.get("/v1/product/projects").json()["projects"][0]
        assert snapshot["id"] == project_id
        assert [i for i in snapshot["needs_you"] if i.get("needs_user")] == []
        assert snapshot["workbench"] == []
        assert snapshot["current_objective"] is None
        view = client.get(f"/v1/product/sessions/{project_id}").json()
        assert view["needs_you"] == []
        assert view["messages"]
    finally:
        provider.close()
