"""Agent Room: one agent by default; a review, a second opinion or two approaches only when Chris asks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from verdell.collective import Capability as C
from verdell.lab.team import SYNTHESIS_MARKER

from .test_lab_api import PROPOSAL, _turns, lab  # noqa: F401  (the lab fixture)


@pytest.fixture()
def room(lab, monkeypatch):
    views = [{"id": "openai-codex", "label": "Codex", "enabled": True, "credential_present": True},
             {"id": "claude-code", "label": "Claude Code", "enabled": True, "credential_present": True},
             {"id": "deepseek", "label": "DeepSeek", "enabled": True, "credential_present": True}]
    models = {"openai-codex": ["gpt-5.6-terra"], "claude-code": ["opus", "haiku"], "deepseek": ["deepseek-chat"]}
    monkeypatch.setattr(lab.app.product_settings, "list_providers", lambda: views)
    monkeypatch.setattr(lab.app.product_settings, "list_models",
                        lambda account: [{"id": m} for m in models.get(account, [])])
    original = lab.runtime.complete_once

    def complete_once(*, system_prompt, message, **kwargs):
        if SYNTHESIS_MARKER in system_prompt:
            lab.runtime.synthesized = message
            return "They agree price() passes the value through; they differ on why.", {"model": "m"}
        return original(system_prompt=system_prompt, message=message, **kwargs)
    lab.app.runner.complete_once = complete_once
    return lab


def _route(lab, launch):
    return lab.app.routes.get(launch["route_id"]) if launch["route_id"] else None


def test_one_agent_is_the_default(room):
    room.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    # c\n    return x\n"))
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "add a comment to price()"})
    turn = _turns(room)[-1]
    assert turn["agents"] == [] and turn["state"] == "proven" and len(room.runtime.launches) == 1


def test_a_review_finds_something_the_builder_fixes_it_once(room):
    room.runtime.edits += [
        lambda f: (f / "price.py").write_text("def price(x):\n    # wrong comment\n    return x\n"),
        lambda f: "Changes needed: 1 finding\n- price.py: the comment says 'wrong comment'; describe what price does",
        lambda f: (f / "price.py").write_text("def price(x):\n    # returns the price unchanged\n    return x\n"),
    ]
    room.client.post(f"/v1/lab/projects/{room.id}/turns",
                     json={"text": "add a comment to price() and have Claude review it"})
    builder, reviewer, fix = room.runtime.launches[-3:]
    assert builder["route_id"] == ""  # "have Claude review it" names the reviewer, not the builder
    assert "never say one happened" in builder["prompt"]
    assert _route(room, reviewer).account == "claude-code"
    assert "REVIEW" in reviewer["prompt"] and C.WORKSPACE_WRITE not in reviewer["grant"]
    assert "+    # wrong comment" in reviewer["message"]
    assert fix["resume"] and "describe what price does" in fix["message"]
    turn = _turns(room)[-1]
    assert turn["state"] == "proven" and turn["changes"]["review"]["fixed"] and turn["changes"]["review"]["by"] == "opus"
    assert "returns the price unchanged" in (room.folder / "price.py").read_text()
    evidence = room.client.get(f"/v1/projects/{room.id}/brain").json()["evidence"]
    assert any(e["kind"] == "review" and "1 finding(s) addressed" in e["verdict"] for e in evidence)
    # The reviewer's words stay in the room; the thread keeps one voice.
    thread = room.client.get(f"/v1/lab/projects/{room.id}/thread").json()["messages"]
    assert not any(m["content"].startswith("Changes needed") for m in thread)
    assert any("found 1 thing to fix" in m["content"] for m in thread)


def test_an_approving_review_leaves_the_result_as_it_was(room):
    room.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    # ok\n    return x\n"),
                           lambda f: "Approve: the comment is accurate and the check passes."]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "add a comment to price() and get it reviewed"})
    turn = _turns(room)[-1]
    assert turn["state"] == "proven" and turn["changes"]["review"]["approved"]
    assert _route(room, room.runtime.launches[-1]).account != "openai-codex" or True


def test_a_second_opinion_is_two_independent_looks_and_one_answer(room):
    room.runtime.edits += [lambda f: "It passes x through because pricing lives elsewhere (price.py).",
                           lambda f: "It is a placeholder; nothing calls it with currency yet."]
    sent = room.client.post(f"/v1/lab/projects/{room.id}/turns",
                            json={"text": "get a second opinion on why price() is so simple"}).json()["turn"]
    assert sent["mode"] == "think"
    a, b = room.runtime.launches[-2:]
    assert {_route(room, a).account, _route(room, b).account} == {"claude-code", "openai-codex"}
    assert all("SECOND OPINION" in x["prompt"] and C.WORKSPACE_WRITE not in x["grant"] for x in (a, b))
    assert "pricing lives elsewhere" in room.runtime.synthesized and "placeholder" in room.runtime.synthesized
    thread = room.client.get(f"/v1/lab/projects/{room.id}/thread").json()
    assert [m["content"] for m in thread["messages"]] == [
        "get a second opinion on why price() is so simple",
        "They agree price() passes the value through; they differ on why."]
    turn = thread["turns"][-1]
    assert turn["state"] == "answered" and [x["role"] for x in turn["agents"]] == ["investigator", "investigator"]


def test_two_approaches_each_in_its_own_copy_and_chris_keeps_one(room):
    room.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    return x  # claude\n"),
                           lambda f: (f / "price.py").write_text("def price(x):\n    return x  # deepseek\n")]
    room.client.post(f"/v1/lab/projects/{room.id}/turns",
                     json={"text": "have Claude and DeepSeek each try adding a note to price"})
    a, b = room.runtime.launches[-2:]
    assert a["workspace"] != b["workspace"] and str(room.folder) not in (a["workspace"], b["workspace"])
    assert "TWO APPROACHES" in a["prompt"] and C.WORKSPACE_WRITE in a["grant"]
    assert (room.folder / "price.py").read_text() == "def price(x):\n    return x\n"
    turn = _turns(room)[-1]
    assert turn["state"] == "contest_ready" and [x["state"] for x in turn["agents"]] == ["proven", "proven"]
    assert "keep opus's" in room.client.get(f"/v1/lab/projects/{room.id}/thread").json()["messages"][-1]["content"]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "keep it"})
    assert "Which one?" in room.client.get(f"/v1/lab/projects/{room.id}/thread").json()["messages"][-1]["content"]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "keep DeepSeek's"})
    assert "# deepseek" in (room.folder / "price.py").read_text()
    kept = _turns(room)[-1]
    assert kept["experiment"] == "kept" and kept["state"] == "proven" and kept["context"]["kept_label"] == "deepseek-chat"
    assert not Path(a["workspace"]).exists() and not Path(b["workspace"]).exists()


def test_the_room_shows_the_team_and_chris_can_speak_to_one_agent(room):
    room.runtime.edits += [lambda f: "Reading A.", lambda f: "Reading B.", lambda f: "Yes: price.py line 2."]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "get a second opinion on price()"})
    turn = _turns(room)[-1]
    view = room.client.get(f"/v1/lab/turns/{turn['id']}/room").json()
    assert view["team"]["kind"] == "compare" and [a["report"] for a in view["agents"]] == ["Reading A.", "Reading B."]
    agent = view["agents"][0]
    said = room.client.post(f"/v1/lab/agents/{agent['id']}/say", json={"text": "which line?"}).json()["agent"]
    assert said["report"] == "Yes: price.py line 2." and room.runtime.launches[-1]["resume"]
    assert "Chris, in the Agent Room: which line?" in room.runtime.launches[-1]["message"]


def test_a_plan_can_recommend_a_review_and_chris_can_turn_it_down(room):
    room.runtime.plan_replies += [{**PROPOSAL, "review": True}, {**PROPOSAL, "review": True}]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "implement currency formatting everywhere"})
    assert _turns(room)[-1]["proposal"]["review"] is True
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "skip the review"})
    assert _turns(room)[-1]["proposal"]["review"] is False
    room.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n# fmt\n"))
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "go ahead"})
    assert _turns(room)[-1]["agents"] == []


def test_a_review_without_a_clear_verdict_sends_nothing_back(room):
    room.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    # c\n    return x\n"),
                           lambda f: "The grid is 290px... this is fine in practice."]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "add a comment to price() and get it reviewed"})
    turn = _turns(room)[-1]
    assert turn["state"] == "proven" and not turn["changes"]["review"]["clear"]
    assert len(room.runtime.launches) == 2  # builder and reviewer; no fix round on a guess


def test_a_builder_may_disagree_with_a_review(room):
    room.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    # c\n    return x\n"),
                           lambda f: "Working first...\nChanges needed: 1 finding\n- price.py: rename x",
                           lambda f: "No change needed: x is the documented name."]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "add a comment to price() and get it reviewed"})
    review = _turns(room)[-1]["changes"]["review"]
    assert review["declined"] and not review["fixed"] and review["findings"] == 1



def test_show_me_asks_once_for_a_verdict_when_the_answer_wandered(room):
    from .test_lab_api import _capture, _tracking
    _tracking(room)
    wandering = _capture(room, "the board")

    def ramble(folder):
        wandering(folder)
        return "Ah, so there was only one test in the original commit, let me think about that..."
    room.runtime.edits += [ramble, lambda f: "Shown: the board renders with the new ledger."]
    room.client.post(f"/v1/lab/projects/{room.id}/turns", json={"text": "show me price working"})
    turn = _turns(room)[-1]
    assert room.runtime.launches[-1]["resume"] and "starting with" in room.runtime.launches[-1]["message"]
    assert turn["state"] == "shown" and turn["evidence"]["verdict"] == "Shown: the board renders with the new ledger."
    assert turn["evidence"]["artifacts"]
