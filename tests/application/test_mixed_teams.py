"""Collective members in LAB teams: themselves, read-only, on their own routes, through the same room and Brain."""

from __future__ import annotations

import json

import pytest

from verdell.collective import Capability as C
from verdell.collective import IdentityKind, ToolPolicy
from verdell.lab.prompts import PROPOSAL_MARKER
from verdell.lab.team import SYNTHESIS_MARKER

from .test_agent_room import room  # noqa: F401
from .test_lab_api import PROPOSAL, _capture, _tracking, _turns, lab  # noqa: F401


@pytest.fixture()
def team(room):
    iris = room.app.members.create(
        name="Iris Vale", role="concept artist", identity={IdentityKind.PHILOSOPHY: "Silhouette before detail."},
        default_route_id="",
        tool_policy=ToolPolicy("iris", frozenset({C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.TERMINAL, C.VISION,
                                                  C.CODE_EXECUTE, C.CANON_PROPOSE, C.IMAGE_GENERATE})))
    tomas = room.app.members.create(name="Tomas Rill", role="Godot interaction designer",
                                    identity={IdentityKind.PHILOSOPHY: "Feel first."}, default_route_id="",
                                    tool_policy=ToolPolicy("tomas", frozenset({C.WORKSPACE_READ})))
    room.app.members.associate_project(room.id, iris.id, role="concept artist")
    room.app.members.associate_project(room.id, tomas.id, role="interaction designer")
    room.iris, room.tomas = iris, tomas
    _tracking(room)
    return room


def _settle(team):
    team.runtime.edits += [
        lambda f: "Warm brass, engraved numerals; the price must read at a glance.",
        lambda f: "Feasible: one CSS block in price.py's page; engraved numerals need a serif we already ship.",
        lambda f: "Settled direction: engraved serif numerals on warm brass.\nDone looks like:\n- the price reads at a glance",
    ]
    team.runtime.plan_replies.append({**PROPOSAL, "title": "Engraved brass price"})
    team.client.post(f"/v1/lab/projects/{team.id}/turns",
                     json={"text": "Have Iris and Haiku work out the redesign together"})


def test_a_member_and_a_coding_agent_settle_a_direction_before_anything_is_built(team):
    _settle(team)
    iris_read, findings, settle = team.runtime.launches[-3:]
    # Iris is herself, read-only, on her own route; the coding agent is Haiku.
    assert "persistent member of Verdell's Collective" in iris_read["prompt"] and "IN LAB, AS YOURSELF" in iris_read["prompt"]
    assert iris_read["grant"] >= {C.WORKSPACE_READ, C.VISION, C.CANON_READ}
    assert not iris_read["grant"] & {C.WORKSPACE_WRITE, C.TERMINAL, C.CODE_EXECUTE, C.IMAGE_GENERATE, C.DELEGATE}
    assert iris_read["route_id"] == ""
    assert team.app.executions.get(team.app.lab.agents.for_turn(_turns(team)[-1]["id"])[0].execution_id).member_id \
        == team.iris.id
    assert team.app.routes.get(findings["route_id"]).model == "haiku"
    assert "TECHNICAL FINDINGS" in findings["prompt"] and "Warm brass, engraved numerals" in findings["message"]
    assert settle["resume"] and "one CSS block" in settle["message"]
    turn = _turns(team)[-1]
    assert turn["state"] == "proposed" and turn["proposal"]["team"]["settled_by"] == "Iris Vale"
    assert "engraved serif numerals" in team.runtime.plans[-1]["message"]
    assert not any("price" in l["message"] and l["grant"] & {C.WORKSPACE_WRITE} for l in team.runtime.launches)


def test_the_settled_direction_is_built_shown_checked_and_survives_a_fresh_start(team):
    _settle(team)
    team.runtime.edits += [
        lambda f: (f / "price.py").write_text("def price(x):\n    return x  # engraved\n"),   # Haiku builds
        _capture(team, "The engraved price"),                                              # Show Me
        lambda f: "Approve: the numerals read as engraved brass at a glance.",            # Iris's design check
    ]
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "go ahead"})
    build, show, check = team.runtime.launches[-3:]
    assert team.app.routes.get(build["route_id"]).model == "haiku" and C.WORKSPACE_WRITE in build["grant"]
    assert "SHOW ME" in show["prompt"]
    assert "DESIGN CHECK" in check["message"] and "art_" in check["message"] and check["resume"]
    assert not check["grant"] & {C.WORKSPACE_WRITE, C.TERMINAL}
    messages = [m["content"] for m in team.client.get(f"/v1/lab/projects/{team.id}/thread").json()["messages"]]
    assert any(m.startswith("Iris Vale looked at it running: Approve:") for m in messages)
    evidence = team.client.get(f"/v1/projects/{team.id}/brain").json()["evidence"]
    assert {e["kind"] for e in evidence} >= {"proof", "shown", "review"}
    assert any(e["title"].startswith("Design check by Iris Vale") and e["passed"] for e in evidence)

    team.runtime.consolidation = {"title": "Engraved brass", "summary": "s", "operations": [
        {"op": "add", "kind": "decision", "text": "Prices are engraved serif numerals on warm brass."}]}
    team.client.post(f"/v1/projects/{team.id}/sessions/close")
    told = team.runtime.plans[-1]["consolidate"]
    assert "Iris Vale and haiku settled a direction together" in told and "Chris approved and built it" in told
    assert "design check on the running result: Approve" in told
    brain = team.client.get(f"/v1/projects/{team.id}/brain").json()
    decisions = [m for m in brain["active"] if m["kind"] == "decision"]
    assert decisions[0]["text"] == "engraved serif numerals on warm brass."  # Chris approved what they settled
    assert decisions[0]["why"] == "Settled by Iris Vale with haiku; approved by Chris"
    assert any(e["title"].startswith("Design check by Iris Vale") for e in brain["evidence"])  # evidence outlives it


def test_a_member_looks_at_what_was_built(team):
    team.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    return x  # v2\n"),
                           _capture(team, "price v2"), lambda f: "The numerals are too thin for across the room."]
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "add a comment to price()"})
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "show me price working"})
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "Have Iris look at what Haiku built"})
    look = team.runtime.launches[-1]
    assert "LOOK AT WHAT WAS BUILT" in look["message"] and "+    return x  # v2" in look["message"]
    assert "art_" in look["message"] and not look["grant"] & {C.WORKSPACE_WRITE, C.TERMINAL}
    messages = [m["content"] for m in team.client.get(f"/v1/lab/projects/{team.id}/thread").json()["messages"]]
    assert messages[-1].startswith("Iris Vale looked at it:") and "too thin" in messages[-1]


def test_a_member_can_review_a_change_as_themselves(team):
    team.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    # c\n    return x\n"),
                           lambda f: "Approve: the comment reads well."]
    team.client.post(f"/v1/lab/projects/{team.id}/turns",
                     json={"text": "add a comment to price() and have Iris review it"})
    reviewer = team.runtime.launches[-1]
    assert "REVIEW" in reviewer["prompt"] or "REVIEW" in reviewer["message"]
    turn = _turns(team)[-1]
    assert turn["changes"]["review"]["by"] == "Iris Vale" and turn["changes"]["review"]["approved"]
    assert not reviewer["grant"] & {C.WORKSPACE_WRITE, C.TERMINAL}


def test_the_collectives_opinion_brings_in_fitting_members(team):
    team.runtime.edits += [lambda f: "Iris read.", lambda f: "Tomas read.", lambda f: "Findings.",
                           lambda f: "Settled direction: x\nDone looks like:\n- y"]
    team.runtime.plan_replies.append(PROPOSAL)
    team.client.post(f"/v1/lab/projects/{team.id}/turns",
                     json={"text": "Get the Collective's opinion on this UI design, then have LAB build what they settle on"})
    agents = _turns(team)[-1]["agents"]
    assert {a["role"] for a in agents} == {"designer", "implementer"}
    assert sorted(a["label"].split(" · ")[0] for a in agents if a["role"] == "designer") == ["Iris Vale", "Tomas Rill"]


def test_the_plan_may_ask_a_fitting_member_to_look_and_chris_can_say_no(team):
    team.runtime.plan_replies += [{**PROPOSAL, "design_review": "Iris"}, {**PROPOSAL, "design_review": "Iris"}]
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "implement a redesigned price display"})
    assert _turns(team)[-1]["proposal"]["design_review"]["name"] == "Iris Vale"
    team.client.post(f"/v1/lab/projects/{team.id}/turns", json={"text": "skip Iris this time"})
    assert "design_review" not in _turns(team)[-1]["proposal"]
