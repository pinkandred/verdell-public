"""Front-door Verdell conversation: no project required, real routing, distinct from members."""

from __future__ import annotations

import json
import os

from fastapi.testclient import TestClient

from verdell.application.http import build_app
from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.identity import VERDELL_ID, VERDELL_NAME
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, text


def _talker(request: dict) -> dict:
    blob = json.dumps(request).lower()
    if "vending machine that dispenses memories" in blob and "idea for something" in blob:
        return text("The memory vending machine from earlier still sits at the roadside.")
    if "hello" in blob:
        return text("Hello. I'm Verdell — what's on your mind?")
    if "saltmarsh" in blob:
        return text("Holding Saltmarsh in context: the tide stays strange.")
    return text("I'm Verdell, and I heard you.")


def _route(app, provider, *, label, model, url_env, key_env):
    os.environ[url_env] = provider.base_url
    os.environ[key_env] = "sim-key"
    return app.routes.create(label=label, provider="custom", model=model,
                             base_url_env=url_env, credential_env=key_env)


def _iris(app, route_id):
    return app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route_id,
        identity={IdentityKind.PHILOSOPHY: "Shape first."},
        tool_policy=ToolPolicy("iris-concept", frozenset({
            Capability.WORKSPACE_READ, Capability.WORKSPACE_WRITE,
            Capability.ARTIFACT_READ, Capability.ARTIFACT_SUBMIT,
        })),
    )


def test_verdell_talks_with_no_project_and_keeps_the_session(app):
    provider = ScriptedProvider("sim-verdell", _talker)
    try:
        route = _route(app, provider, label="sim-verdell", model="sim-verdell",
                       url_env="VERDELL_FRONT_URL", key_env="VERDELL_FRONT_KEY")
        app.routes.set_policy(scope="global", scope_id="", role="conversation",
                              account="custom", model="sim-verdell", route_id=route.id)
        iris_route = _route(app, provider, label="sim-iris-front", model="sim-iris",
                            url_env="VERDELL_FRONT_IRIS_URL", key_env="VERDELL_FRONT_IRIS_KEY")
        _iris(app, iris_route.id)
        before = len(app.projects.list())
        client = TestClient(build_app(app.product))

        hello = client.post("/v1/product/messages", json={"session_id": "idea-abc", "text": "hello"})
        assert hello.status_code == 200, hello.text
        body = hello.json()
        assert body["member_name"] == VERDELL_NAME
        assert "Select a project" not in body["reply"]
        assert "hello" in body["reply"].lower()
        assert "verdell" in body["reply"].lower()
        assert "project_id" not in body
        assert len(app.projects.list()) == before
        assert all(m.id != VERDELL_ID for m in app.members.list())

        idea = client.post("/v1/product/messages", json={
            "session_id": "idea-abc", "text": "I have an idea for something.",
        })
        assert idea.status_code == 200, idea.text
        vending = client.post("/v1/product/messages", json={
            "session_id": "idea-abc",
            "text": "It's a vending machine that dispenses memories.",
        })
        assert vending.status_code == 200, vending.text
        assert "memory vending machine from earlier" in vending.json()["reply"].lower()

        history = client.get("/v1/product/sessions/idea-abc").json()["messages"]
        assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant", "user", "assistant"]
        assert history[0]["content"] == "hello"
        assert history[-2]["content"] == "It's a vending machine that dispenses memories."

        prompt = json.dumps(provider.chat_requests())
        assert "You are Verdell" in prompt
        assert "You are Iris" not in prompt
        executions = [e for e in app.executions.list_project("idea-abc") if e.member_id == VERDELL_ID]
        assert len(executions) == 1
        assert executions[0].hermes_session_id
        assert len(app.executions.segments(executions[0].id)) == 3
    finally:
        provider.close()


def test_new_idea_is_a_clean_unbound_session(app):
    provider = ScriptedProvider("sim-verdell-idea", _talker)
    try:
        route = _route(app, provider, label="sim-verdell-idea", model="sim-verdell",
                       url_env="VERDELL_IDEA_URL", key_env="VERDELL_IDEA_KEY")
        app.routes.set_policy(scope="global", scope_id="", role="conversation",
                              account="custom", model="sim-verdell", route_id=route.id)
        client = TestClient(build_app(app.product))
        first = client.post("/v1/product/messages", json={"session_id": "idea-one", "text": "hello"})
        assert first.status_code == 200, first.text
        second = client.post("/v1/product/messages", json={"session_id": "idea-two", "text": "hello"})
        assert second.status_code == 200, second.text
        one = client.get("/v1/product/sessions/idea-one").json()["messages"]
        two = client.get("/v1/product/sessions/idea-two").json()["messages"]
        assert len(one) == 2 and len(two) == 2
        assert one[0]["content"] == "hello" and two[0]["content"] == "hello"
        assert {e.hermes_session_id for e in app.executions.list_project("idea-one")} != {
            e.hermes_session_id for e in app.executions.list_project("idea-two")}
    finally:
        provider.close()


def test_selected_project_adds_context_and_is_not_required(app):
    provider = ScriptedProvider("sim-verdell-project", _talker)
    try:
        route = _route(app, provider, label="sim-verdell-project", model="sim-verdell",
                       url_env="VERDELL_PRJ_URL", key_env="VERDELL_PRJ_KEY")
        app.routes.set_policy(scope="global", scope_id="", role="conversation",
                              account="custom", model="sim-verdell", route_id=route.id)
        iris_route = _route(app, provider, label="sim-iris-project", model="sim-iris",
                            url_env="VERDELL_PRJ_IRIS_URL", key_env="VERDELL_PRJ_IRIS_KEY")
        iris = _iris(app, iris_route.id)
        project = app.projects.create(
            title="Saltmarsh", brief="a tidal mystery",
            direction=AestheticDirection("strange", ("#24151c",), ()),
        )
        app.projects.add_objective(
            project_id=project.id, title="Stage 1", description="Draw the walker.",
            assigned_member_id=iris.id,
            contract=ArtifactContract(purpose="concept", checks=("svg.well_formed",), media_type="image/svg+xml"),
        )
        client = TestClient(build_app(app.product))
        unbound = client.post("/v1/product/messages", json={"session_id": "idea-free", "text": "hello"})
        assert unbound.status_code == 200, unbound.text
        assert "project_id" not in unbound.json()
        bound = client.post("/v1/product/messages", json={
            "session_id": project.id, "project_id": project.id, "text": "hello",
        })
        assert bound.status_code == 200, bound.text
        assert bound.json()["member_name"] == VERDELL_NAME
        assert bound.json()["project_id"] == project.id
        prompt = json.dumps(provider.chat_requests())
        assert "Saltmarsh" in prompt
        assert "You are Verdell" in prompt
        snapshot = client.get("/v1/product/projects").json()["projects"][0]
        assert snapshot["collective"][0]["name"] == "Iris Vale"
        assert all(m["name"] != VERDELL_NAME for m in snapshot["collective"])
    finally:
        provider.close()


def test_verdell_conversation_honors_the_conversation_route_and_route_changes(app):
    first_provider = ScriptedProvider("sim-route-a", lambda req: text("answered by route-a"))
    second_provider = ScriptedProvider("sim-route-b", lambda req: text("answered by route-b"))
    try:
        route_a = _route(app, first_provider, label="sim-a", model="sim-a",
                         url_env="VERDELL_A_URL", key_env="VERDELL_A_KEY")
        route_b = _route(app, second_provider, label="sim-b", model="sim-b",
                         url_env="VERDELL_B_URL", key_env="VERDELL_B_KEY")
        app.routes.set_policy(scope="global", scope_id="", role="conversation",
                              account="custom", model="sim-a", route_id=route_a.id)
        app.routes.set_policy(scope="global", scope_id="", role="worker",
                              account="custom", model="sim-b", route_id=route_b.id)
        client = TestClient(build_app(app.product))
        first = client.post("/v1/product/messages", json={"session_id": "idea-route", "text": "hello"})
        assert first.status_code == 200, first.text
        assert first.json()["reply"] == "answered by route-a"
        assert first_provider.chat_requests()
        assert not second_provider.chat_requests()
        requested = app.executions.segments(app.executions.list_project("idea-route")[0].id)[0]["route"]
        assert requested["model"] == "sim-a"
        assert requested["resolved_from"] == "global_role"

        app.routes.set_policy(scope="global", scope_id="", role="conversation",
                              account="custom", model="sim-b", route_id=route_b.id)
        second = client.post("/v1/product/messages", json={"session_id": "idea-route-2", "text": "hello"})
        assert second.status_code == 200, second.text
        assert second.json()["reply"] == "answered by route-b"
        assert second_provider.chat_requests()
        later = app.executions.segments(app.executions.list_project("idea-route-2")[0].id)[0]["route"]
        assert later["model"] == "sim-b"
        assert later["resolved_from"] == "global_role"
        effective = client.get("/v1/routes/effective?role=conversation").json()
        assert effective["resolved"]["model"] == "sim-b"
        assert effective["resolved"]["origin"] == "global_role"
    finally:
        first_provider.close()
        second_provider.close()
