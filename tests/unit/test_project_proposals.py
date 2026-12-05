"""Project proposal parsing, validation, and persistence. No runtime."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.application.proposals import (
    AWAITING, ProposalInvalid, ProposedMember, extract_json_object,
    parse_readiness, validate_proposal_payload,
)
from verdell.identity import VERDELL_ID


def test_extract_json_object_ignores_prose_and_fences():
    raw = 'Sure.\n```json\n{"ready": false, "reason": "small talk"}\n```\n'
    assert extract_json_object(raw) == {"ready": False, "reason": "small talk"}
    assert extract_json_object("hello") is None
    assert extract_json_object("{not json") is None


def test_casual_readiness_is_not_a_proposal():
    ready, payload = parse_readiness('{"ready": false, "reason": "greeting", "proposal": null}')
    assert ready is False
    assert payload is None


def test_proposal_schema_requires_a_small_collective_and_a_first_move():
    with pytest.raises(ProposalInvalid):
        validate_proposal_payload({"title": "X", "summary": "Y", "members": [], "approach": ["a"]})
    with pytest.raises(ProposalInvalid):
        validate_proposal_payload({
            "title": "X", "summary": "Y",
            "members": [{"name": "Only", "role": "one"}],
            "approach": ["a"],
        })
    with pytest.raises(ProposalInvalid):
        validate_proposal_payload({
            "title": "X", "summary": "Y",
            "members": [
                {"name": "A", "role": "art", "personality": "q", "rationale": "why"},
                {"name": "B", "role": "words", "personality": "q", "rationale": "why"},
            ],
            "approach": [],
        })
    payload = validate_proposal_payload({
        "title": "Memory Vendor",
        "summary": "A roadside machine that dispenses memories.",
        "direction": "Melancholy and inviting.",
        "members": [
            {"name": "Lumen", "role": "art director", "personality": "Hushed", "rationale": "Mood."},
            {"name": "Reed", "role": "writer", "personality": "Warm", "rationale": "The slips."},
            {"name": "spare 1", "role": "x", "personality": "y", "rationale": "z"},
            {"name": "spare 2", "role": "x", "personality": "y", "rationale": "z"},
            {"name": "spare 3", "role": "x", "personality": "y", "rationale": "z"},
        ],
        "approach": ["Settle the mood.", "Design the machine.", "Write one memory.", "extra", "extra2", "extra3", "extra4"],
    })
    assert len(payload["members"]) == 4
    assert len(payload["approach"]) == 6


def test_malformed_readiness_fails_closed():
    with pytest.raises(ProposalInvalid):
        parse_readiness("I think we should make a project now.")
    with pytest.raises(ProposalInvalid):
        parse_readiness('{"ready": true}')


def test_no_canned_project_or_stock_collective_in_the_crystallizer():
    from pathlib import Path
    source = (Path(__file__).resolve().parents[2] / "src/verdell/application/crystallization.py").read_text()
    assert "Iris" not in source
    assert "Milo" not in source
    assert "Sable" not in source
    assert "Memory Vendor" not in source


def test_proposal_is_not_a_project_until_approval(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    conversation = app.conversations.open(project_id="idea-x", member_id=VERDELL_ID)
    record = app.proposals.record(
        conversation_id=conversation.id, session_id="idea-x",
        title="Memory Vendor", summary="A roadside machine that dispenses memories.",
        direction="Melancholy and inviting.",
        members=(
            ProposedMember("Lumen", "art director", "Hushed", "Holds the mood."),
            ProposedMember("Reed", "writer", "Warm", "Writes the slips."),
        ),
        approach=("Settle the visual identity.", "Write one memory slip."),
        status=AWAITING,
    )
    assert app.projects.list() == []
    assert app.proposals.awaiting_for(conversation.id).id == record.id
    assert record.as_product()["name"] == "Memory Vendor"
    assert "rte_" not in str(record.as_product())
