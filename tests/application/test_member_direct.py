"""Talking to one Collective member in LAB: a consultation as themselves, or work within their craft — never more."""

from __future__ import annotations

import pytest

from verdell.collective import Capability as C
from verdell.collective import IdentityKind, ToolPolicy
from verdell.lab.craft_scope import CONSULT, SCOPES

from .test_agent_room import room  # noqa: F401
from .test_lab_api import _git, _turns, lab  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

GAMEPLAY = SCOPES["godot_2d_gameplay_engineer"]


@pytest.fixture()
def crew(team):
    ivo = team.app.members.create(
        name="Ivo Mercer", role="2D platforming director", identity={IdentityKind.PHILOSOPHY: "Feel is measured."},
        default_route_id="", tool_policy=ToolPolicy("ivo", frozenset({C.WORKSPACE_READ, C.WORKSPACE_WRITE, C.TERMINAL,
                                                                     C.DELEGATE, C.CODE_EXECUTE, C.IMAGE_GENERATE,
                                                                     C.BROWSER})))
    team.app.crafts.back(ivo.id, "godot_2d_gameplay_engineer", project_id=team.id)
    (team.folder / "player.gd").write_text("extends CharacterBody2D\nconst SPEED = 200\nconst JUMP = -300\n")
    _git(team.folder, "add", "-A")
    _git(team.folder, "commit", "-qm", "player")
    team.ivo = ivo
    return team


def _launch_of(crew, turn_id):
    return crew.runtime.launches[-1]


def test_talking_to_iris_is_a_consultation_with_her_as_herself(crew):
    crew.runtime.edits.append(lambda f: "The price reads like a spreadsheet cell; give it the weight of an engraving.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Iris, what do you think of price()?"})
    launch = crew.runtime.launches[-1]
    turn = _turns(crew)[-1]
    assert turn["mode"] == "think" and turn["context"]["specialist"]["name"] == "Iris Vale" and turn["agents"] == []
    assert crew.app.executions.get(turn_id_exec(crew, turn)).member_id == crew.iris.id
    assert launch["grant"] == CONSULT and launch["route_id"] == ""
    assert "persistent member of Verdell's Collective" in launch["prompt"] and "consultation" in launch["prompt"]
    messages = crew.client.get(f"/v1/lab/projects/{crew.id}/thread").json()["messages"]
    assert messages[-1]["author"] == "Iris Vale" and "engraving" in messages[-1]["content"]

    # "Okay, have Haiku make those changes": an ordinary build, on Haiku, that heard what Iris said.
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # engraved\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Okay, have Haiku make those changes.",
                                                                 "mode": "act"})
    build = crew.runtime.launches[-1]
    assert crew.app.routes.get(build["route_id"]).model == "haiku"
    assert "Iris Vale: The price reads like a spreadsheet cell" in build["prompt"]
    assert _turns(crew)[-1]["state"] == "proven"


def turn_id_exec(crew, turn):
    return crew.app.lab.store.turn(turn["id"]).execution_id


def test_a_creative_member_asked_to_build_still_only_advises(crew):
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Iris, fix the header"})
    turn = _turns(crew)[-1]
    assert turn["mode"] == "think" and "doesn't change files" in turn["context"]["scope_note"]
    assert crew.runtime.launches[-1]["grant"] == CONSULT


def test_the_godot_engineer_builds_within_the_craft_in_a_copy_with_only_the_crafts_tools(crew):
    crew.runtime.edits.append(lambda f: (f / "player.gd").write_text(
        "extends CharacterBody2D\nconst SPEED = 220\nconst JUMP = -340\nconst COYOTE = 0.1\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Godot Engineer, fix the player movement"})
    launch = crew.runtime.launches[-1]
    turn = _turns(crew)[-1]
    assert turn["mode"] == "try" and turn["experiment"] == "open" and turn["context"]["specialist"]["name"] == "Ivo Mercer"
    assert launch["workspace"] != str(crew.folder)  # an isolated copy
    assert launch["grant"] == GAMEPLAY.capabilities  # the craft's tools, not Ivo's broad Collective grant
    assert not launch["grant"] & {C.DELEGATE, C.CODE_EXECUTE, C.IMAGE_GENERATE, C.BROWSER}
    assert "Godot 2D Gameplay Engineer" in launch["prompt"] and "*.gd" in launch["prompt"]
    assert turn["state"] == "proven" and turn["changes"]["outside_scope"] == []
    assert "COYOTE" not in (crew.folder / "player.gd").read_text()
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "keep it"})
    assert "COYOTE" in (crew.folder / "player.gd").read_text()
    evidence = crew.client.get(f"/v1/projects/{crew.id}/brain").json()["evidence"]
    assert any(e["kind"] == "proof" and e["passed"] for e in evidence)


def test_changes_outside_the_craft_are_not_brought_in_silently(crew):
    def edit(folder):
        (folder / "player.gd").write_text("extends CharacterBody2D\nconst SPEED = 240\n")
        (folder / "price.py").write_text("def price(x):\n    return x  # also touched\n")
    crew.runtime.edits.append(edit)
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ivo, make the jump feel less floaty"})
    assert _turns(crew)[-1]["changes"]["outside_scope"] == ["price.py"]
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "keep it"})
    assert "also touched" not in (crew.folder / "price.py").read_text()
    said = crew.client.get(f"/v1/lab/projects/{crew.id}/thread").json()["messages"][-1]["content"]
    assert "outside their craft (price.py)" in said
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "keep it anyway"})
    assert "also touched" in (crew.folder / "price.py").read_text()


def test_a_task_outside_the_craft_gets_no_build_permission(crew):
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ivo, restyle the title header text"})
    turn = _turns(crew)[-1]
    assert turn["mode"] == "think" and turn["experiment"] is None
    assert "outside Ivo Mercer's Godot 2D Gameplay Engineer craft" in turn["context"]["scope_note"]
    assert crew.runtime.launches[-1]["grant"] == CONSULT


def test_a_craft_backing_another_project_gives_nothing_here(crew):
    with crew.app.db.transaction() as conn:
        conn.execute("UPDATE coll_member_crafts SET project_id = 'prj_elsewhere' WHERE member_id = ?", (crew.ivo.id,))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ivo, fix the player movement"})
    turn = _turns(crew)[-1]
    assert turn["mode"] == "think" and crew.runtime.launches[-1]["grant"] == CONSULT


def test_the_composer_says_who_will_answer(crew):
    view = crew.client.get("/v1/lab/shape", params={"text": "Iris, what about the header?", "project": crew.id}).json()
    assert view["to"] == "Iris Vale" and view["mode"] == "think" and not view["builds"]
    view = crew.client.get("/v1/lab/shape", params={"text": "Godot Engineer, fix the jump", "project": crew.id}).json()
    assert view["to"] == "Ivo Mercer" and view["builds"] and view["mode"] == "try"


def test_a_consultation_survives_a_fresh_start_through_the_brain(crew):
    crew.runtime.edits.append(lambda f: "Keep the jump short and snappy; floaty reads as unfinished.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Iris, how should the jump feel?"})
    crew.runtime.consolidation = {"title": "Jump feel", "summary": "s", "operations": []}
    crew.client.post(f"/v1/projects/{crew.id}/sessions/close")
    told = crew.runtime.plans[-1]["consolidate"]
    assert "Chris consulted Iris Vale (concept artist) directly" in told
    assert "Iris Vale: Keep the jump short and snappy" in told


def test_with_the_engineers_copy_open_others_look_at_the_copy_and_only_the_engineer_builds(crew):
    crew.runtime.edits.append(lambda f: (f / "player.gd").write_text(
        "extends CharacterBody2D\nconst SPEED = 220\nconst COYOTE = 0.1\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Godot Engineer, fix the player movement"})
    copy = crew.runtime.launches[-1]["workspace"]

    # "Ask Iris to look at what was built": Iris, read-only, at the copy — not Ivo carrying on.
    assert crew.client.get("/v1/lab/shape", params={"text": "Ask Iris to look at what was built",
                                                    "project": crew.id}).json()["to"] == "Iris Vale"
    crew.runtime.edits.append(lambda f: "The arc reads as certain footing.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ask Iris to look at what was built"})
    look = crew.runtime.launches[-1]
    assert look["workspace"] == copy and not look["grant"] & {C.WORKSPACE_WRITE, C.TERMINAL}
    assert "COYOTE" in look["message"]

    # Talking to Iris directly while the copy is open: a consultation on the copy.
    crew.runtime.edits.append(lambda f: "Keep the landing snappy.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Iris, what do you think of the jump now?"})
    consult = crew.runtime.launches[-1]
    assert consult["workspace"] == copy and consult["grant"] == CONSULT
    assert _turns(crew)[-1]["context"]["specialist"]["name"] == "Iris Vale"

    # Ivo again: more work in his own copy, as himself.
    crew.runtime.edits.append(lambda f: (f / "player.gd").write_text(
        "extends CharacterBody2D\nconst SPEED = 220\nconst COYOTE = 0.12\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "Ivo, make coyote time a little longer"})
    step = crew.runtime.launches[-1]
    assert step["workspace"] == copy and step["grant"] == GAMEPLAY.capabilities

    # "have Haiku ..." in the copy is Haiku's step, not Ivo's.
    crew.runtime.edits.append(lambda f: (f / "player.gd").write_text(
        "extends CharacterBody2D\nconst SPEED = 230\nconst COYOTE = 0.12\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "have Haiku raise the speed a bit"})
    haiku = crew.runtime.launches[-1]
    assert crew.app.routes.get(haiku["route_id"]).model == "haiku"
    assert "specialist" not in _turns(crew)[-1]["context"]
    assert "COYOTE" not in (crew.folder / "player.gd").read_text()
