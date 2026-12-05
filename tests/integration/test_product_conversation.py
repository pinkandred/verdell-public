"""A project conversation continues through the real runner on a simulation route."""

from __future__ import annotations

import os

from fastapi.testclient import TestClient

from verdell.application.http import build_app
from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, text


def _talker(request: dict) -> dict:
    return text("Keep the heap. Lose the drips. Make the edge less round.")


def test_two_turns_continue_the_same_member(app):
    provider = ScriptedProvider("sim-iris", _talker)
    os.environ["VERDELL_APP_SIM_URL"] = provider.base_url
    os.environ["VERDELL_APP_SIM_KEY"] = "sim-key"
    route = app.routes.create(label="sim-iris", provider="custom", model="sim-iris",
                              base_url_env="VERDELL_APP_SIM_URL", credential_env="VERDELL_APP_SIM_KEY")
    iris = app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route.id,
        identity={IdentityKind.PHILOSOPHY: "Shape first."},
        tool_policy=ToolPolicy("iris-concept", frozenset({
            Capability.WORKSPACE_READ, Capability.WORKSPACE_WRITE,
            Capability.ARTIFACT_READ, Capability.ARTIFACT_SUBMIT,
        })),
    )
    project = app.projects.create(
        title="Saltmarsh", brief="a tidal mystery",
        direction=AestheticDirection("strange", ("#24151c",), ()),
    )
    app.projects.add_objective(
        project_id=project.id, title="Stage 1 Melt-Walker", description="Draw the walker.",
        assigned_member_id=iris.id,
        contract=ArtifactContract(purpose="concept", checks=("svg.well_formed",), media_type="image/svg+xml"),
    )
    client = TestClient(build_app(app.product))
    try:
        opened = client.post("/v1/conversations", json={"session_id": f"{project.id}-{iris.id}", "agent_id": iris.id})
        assert opened.status_code == 200
        assert opened.json()["member_name"] == "Iris Vale"
        conversation_id = opened.json()["conversation_id"]
        first = client.post(f"/v1/conversations/{conversation_id}/turns",
                            json={"user_text": "Describe the change you would make to make it less cute."})
        assert first.status_code == 200, first.text
        assert "heap" in first.text.lower()
        assert "deepseek" not in first.text.lower()
        history = client.get(f"/v1/conversations/{conversation_id}/messages").json()["messages"]
        assert history[0]["role"] == "user"
        assert history[1]["role"] == "assistant"
        second = client.post(f"/v1/conversations/{conversation_id}/turns",
                             json={"user_text": "Keep that direction."})
        assert second.status_code == 200, second.text
        assert "heap" in second.text.lower()
        later = client.get(f"/v1/conversations/{conversation_id}/messages").json()["messages"]
        assert len(later) == 4
        assert later[-1]["role"] == "assistant"
        snapshot = client.get("/v1/product/projects").json()["projects"][0]
        assert snapshot["collective"][0]["name"] == "Iris Vale"
        assert all(m["name"] != "Verdell" for m in snapshot["collective"])
    finally:
        provider.close()
