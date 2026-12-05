"""Structured first-objective planning. No runtime."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from verdell.application.planning import PlanInvalid, bind_owners, parse_plan
from verdell.identity import VERDELL_ID, verdell_system_prompt
from verdell.projects import AestheticDirection
from verdell.workbench import WorkPieceDraft


def _payload(**overrides):
    data = {
        "objective": {
            "title": "Establish the Lost Weather Station",
            "intent": "Give the station a scientific, lonely, slightly impossible presence.",
            "completion_criteria": [
                "the station's observational voice is defined",
                "one representative reading from a vanished place exists",
                "the station's relationship to weather that can no longer happen is clear",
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
                "key": "reading",
                "title": "Write the first vanished-place reading",
                "description": "One observation from a place that no longer exists.",
                "owner": "Ivo Finch",
                "artifact_expectation": "one representative reading",
                "depends_on": ["voice"],
            },
            {
                "key": "instruments",
                "title": "Design the instrument wall",
                "description": "The gauges and paper that make the station feel real.",
                "owner": "Maren Quill",
                "artifact_expectation": "instrument-wall description",
                "depends_on": [],
            },
        ],
    }
    data.update(overrides)
    return data


def test_parse_plan_requires_objective_criteria_and_pieces():
    parsed = parse_plan(json.dumps(_payload()))
    assert parsed["title"] == "Establish the Lost Weather Station"
    assert len(parsed["completion_criteria"]) >= 2
    assert 2 <= len(parsed["work_pieces"]) <= 6
    with pytest.raises(PlanInvalid):
        parse_plan("not json")
    with pytest.raises(PlanInvalid):
        parse_plan(json.dumps({"objective": {"title": "X", "intent": "Y"}}))
    with pytest.raises(PlanInvalid):
        parse_plan(json.dumps({
            "objective": {"title": "X", "intent": "Y", "completion_criteria": ["only one"]},
            "work_pieces": _payload()["work_pieces"],
        }))


def test_mechanical_work_pieces_are_rejected():
    data = _payload()
    data["work_pieces"][0]["title"] = "call model and save JSON"
    with pytest.raises(PlanInvalid, match="creative production"):
        parse_plan(json.dumps(data))


def test_owners_must_be_project_members_not_invented_people():
    assignments = (
        SimpleNamespace(member=SimpleNamespace(id="mem_aaa", name="Maren Quill")),
        SimpleNamespace(member=SimpleNamespace(id="mem_bbb", name="Ivo Finch")),
    )
    parsed = parse_plan(json.dumps(_payload()))
    drafts = bind_owners(parsed["work_pieces"], assignments)
    assert all(isinstance(d, WorkPieceDraft) for d in drafts)
    assert {d.owner_id for d in drafts} <= {"mem_aaa", "mem_bbb"}
    parsed["work_pieces"][0]["owner"] = "A Stranger"
    with pytest.raises(PlanInvalid, match="Collective member"):
        bind_owners(parsed["work_pieces"], assignments)
    parsed["work_pieces"][0]["owner"] = VERDELL_ID
    with pytest.raises(PlanInvalid, match="Collective member"):
        bind_owners(parsed["work_pieces"], assignments)


def test_no_canned_project_in_the_planner_prompt():
    source = (Path(__file__).resolve().parents[2] / "src/verdell/application/planning.py").read_text()
    assert "Iris" not in source
    assert "Milo" not in source
    assert "Memory Vendor" not in source
    assert "weather station" not in source.lower()


def test_conversation_prompt_answers_from_persisted_objective():
    objective = SimpleNamespace(
        title="Establish the Lost Weather Station",
        intent="A scientific outpost that records weather from vanished places.",
        completion_criteria=("the observational voice is defined",
                             "one vanished-place reading exists"),
    )
    pieces = (
        SimpleNamespace(title="Define the station's observational voice",
                        status="queued", owner_name="Maren Quill"),
        SimpleNamespace(title="Write the first vanished-place reading",
                        status="queued", owner_name="Ivo Finch"),
    )
    project = type("P", (), {
        "title": "Lost Weather Station", "brief": "Weather from places that no longer exist.",
        "direction": AestheticDirection("scientific, lonely, slightly impossible", (), ("horror",)),
    })()
    prompt = verdell_system_prompt(project, objective=objective, pieces=pieces)
    assert "Current objective: Establish the Lost Weather Station" in prompt
    assert "Define the station's observational voice" in prompt
    assert "Maren Quill" in prompt
    assert "what we are working on first" in prompt
    assert "You are Iris" not in prompt
