"""One project worked in both systems: the Collective and LAB share its memory, decisions, evidence and history.

The runtime is replaced at the runner (every launch plan is captured and answered at once), so the real planning path
(WorkService.plan_for, LAB's shape_launch, the route resolver) is what is under test. Git is real.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.brain.service import CONSOLIDATION_MARKER
from verdell.executions import ExecutionState
from verdell.identity import VERDELL_ID
from verdell.orchestration import ExecutionOutcome
from verdell.projects import AestheticDirection


def _git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


class Runner:
    """Captures what each launch was planned to be, then finishes it the way Hermes would."""

    def __init__(self, app):
        self.app, self.plans = app, []
        self.replies: list = []
        self.consolidation = {"title": "t", "summary": "s", "operations": []}
        app.runner.launch = self.launch
        app.runner.complete_once = self.complete_once
        app.lab.run_inline = True
        app.brain.run_inline = True

    def launch(self, record, plan, *, resume):
        record = self.app.executions.get(record.id)
        self.plans.append(SimpleNamespace(record=record, plan=plan, resume=resume))
        reply = "Done."
        if self.replies:
            reply = self.replies.pop(0)(Path(record.workspace)) or "Done."
        self.app.conversations.add_message(record.conversation_id, "assistant", reply)
        self.app.executions.set_state(record.id, ExecutionState.COMPLETED, reply)
        outcome = ExecutionOutcome(record.id, ExecutionState.COMPLETED, 1, reply, "")
        self.app.lab._finished(SimpleNamespace(execution_id=record.id), outcome)
        return SimpleNamespace(execution_id=record.id, wait=lambda timeout=None: outcome)

    def complete_once(self, *, system_prompt, message, **_):
        if CONSOLIDATION_MARKER in system_prompt:
            self.consolidated = message
            return json.dumps(self.consolidation), {"model": "m"}
        raise AssertionError("unexpected structured call")


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("U", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("K", "key")
    app = VerdellApp(tmp_path / "verdell")
    route = app.routes.create(label="r", provider="custom", model="m", base_url_env="U", credential_env="K")
    app.routes.set_policy(scope="global", scope_id="", role="", account="custom", model="m", route_id=route.id)
    runner = Runner(app)
    client = TestClient(build_app(app.product))
    # A Collective project, as crystallization would leave it: an idea, a direction, and Canon Chris recorded.
    project = app.projects.create(title="Harbour Board", brief="A tide board for the harbour office",
                                  direction=AestheticDirection("an old brass tide clock", ("#b08d57", "#2f5d50"), ()))
    app.projects.set_creative(project.id, proposal_id="prp_x", brief="a tide board that feels like a brass clock",
                              creative={"proposition": "Tide times you can read from across the room"})
    app.canon.add(project_id=project.id, title="Readable from across the room", content="Times at least 48px.",
                     category="Constraint", decided_by="human:chris")
    folder = tmp_path / "Projects" / "harbour-board"
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.email", "t@example.com")
    _git(folder, "config", "user.name", "T")
    (folder / "index.html").write_text("<h1>Harbour Board</h1>\n")
    (folder / "check.sh").write_text("grep -q Harbour index.html\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    return SimpleNamespace(app=app, client=client, runner=runner, project=project, folder=folder)


def _open_in_lab(world):
    made = world.client.post("/v1/lab/projects", json={"folder": str(world.folder), "project_id": world.project.id})
    assert made.status_code == 200, made.text
    world.client.put(f"/v1/lab/projects/{world.project.id}/proof",
                     json={"proof": [{"label": "Check", "command": "bash check.sh"}]})


def test_a_collective_project_opens_in_lab_as_the_same_project(world):
    _open_in_lab(world)
    pid = world.project.id
    assert world.app.projects.systems(pid) == {"collective", "lab"}
    assert pid in [p["id"] for p in world.client.get("/v1/product/projects").json()["projects"]]
    assert pid in [p["id"] for p in world.client.get("/v1/lab/projects").json()["projects"]]
    snapshot = next(p for p in world.app.product.projects() if p["id"] == pid)
    assert snapshot["lab"]["folder"] == str(world.folder) and snapshot["systems"] == ["collective", "lab"]
    pulse = world.client.get(f"/v1/lab/projects/{pid}/pulse").json()
    assert pulse["settled"][0]["text"].startswith("Readable from across the room")  # Canon, in LAB


def test_lab_works_with_what_the_collective_decided(world):
    _open_in_lab(world)
    world.client.post(f"/v1/lab/projects/{world.project.id}/turns", json={"text": "why is the heading so plain?"})
    prompt = world.runner.plans[-1].plan.system_prompt
    assert "Readable from across the room" in prompt and "Times at least 48px." in prompt  # Canon
    assert "brass" in prompt and "Tide times you can read from across the room" in prompt  # creative direction
    assert "THINK" in prompt and "LAB" in prompt
    assert world.runner.plans[-1].plan.workspace == world.folder


def test_one_conversation_two_working_characters(world):
    _open_in_lab(world)
    pid = world.project.id
    world.app.product.converse_verdell(session_id=pid, text="the board should feel like brass and sea-glass",
                                       project_id=pid, author=__import__("verdell.executions", fromlist=["Author"]).Author("human", "chris"))
    collective = world.runner.plans[-1]
    assert not world.app.lab.owns(collective.record.id)
    assert "creative studio" in collective.plan.system_prompt and "also worked in LAB" in collective.plan.system_prompt

    world.client.post(f"/v1/lab/projects/{pid}/turns", json={"text": "why is the heading plain?"})
    lab_run = world.runner.plans[-1]
    assert world.app.lab.owns(lab_run.record.id) and lab_run.record.id != collective.record.id
    # LAB hears what was said in the Collective, in the same conversation.
    assert "the board should feel like brass and sea-glass" in lab_run.plan.system_prompt

    world.app.product.converse_verdell(session_id=pid, text="what did LAB find?", project_id=pid,
                                       author=__import__("verdell.executions", fromlist=["Author"]).Author("human", "chris"))
    back = world.runner.plans[-1]
    assert back.record.id == collective.record.id and back.resume  # the Collective resumes its own runtime session
    assert "why is the heading plain?" in back.plan.system_prompt  # and hears what was said in LAB
    thread = world.client.get(f"/v1/lab/projects/{pid}/thread").json()["messages"]
    assert [m["content"] for m in thread if m["role"] == "user"] == [
        "the board should feel like brass and sea-glass", "why is the heading plain?", "what did LAB find?"]


def test_evidence_and_decisions_travel_both_ways(world):
    _open_in_lab(world)
    pid = world.project.id
    world.runner.replies.append(lambda f: (f / "index.html").write_text("<h1 class=big>Harbour Board</h1>\n"))
    world.client.post(f"/v1/lab/projects/{pid}/turns", json={"text": "make the heading bigger", "mode": "act"})
    # Chris answers a Needs You item while working in LAB.
    item = world.app.attention.raise_item(kind="approval", title="Run npm install", detail="npm install",
                                          needs_user=True, project_id=pid, dedupe_key="k1")
    world.client.post(f"/v1/product/attention/{item.id}", json={"response": "approve"})
    # And judges a piece of Collective work.
    record = world.app.executions.create(project_id=pid, member_id=VERDELL_ID, objective_id="", handoff_id="",
                                         tool_policy={}, workspace=str(world.project.workspace))
    from verdell.artifacts.models import ArtifactContract
    art = world.app.ledger.record(data=b"<svg xmlns='http://www.w3.org/2000/svg'/>", kind="image",
                                  title="Brass clock face study", media_type="image/svg+xml", relations=[],
                                  provenance={"project_id": pid, "member_id": VERDELL_ID, "execution_id": record.id,
                                              "hermes_session_id": "", "segment_seq": 1, "route": {},
                                              "executed_tool": "t", "contract": ArtifactContract(purpose="x")})
    world.client.post(f"/v1/product/artifacts/{art.id}/review", json={"decision": "accept", "note": "that's the brass"})

    brain = world.client.get(f"/v1/projects/{pid}/brain").json()
    kinds = {(e["system"], e["kind"]) for e in brain["evidence"]}
    assert kinds == {("lab", "proof"), ("collective", "review")}
    assert brain["decisions"][0]["title"] == "Run npm install" and brain["canon"][0]["title"].startswith("Readable")

    # Both systems' next prompts carry both.
    world.client.post(f"/v1/lab/projects/{pid}/turns", json={"text": "why is it brass?"})
    lab_prompt = world.runner.plans[-1].plan.system_prompt
    world.app.product.converse_verdell(session_id=pid, text="how is it looking?", project_id=pid,
                                       author=__import__("verdell.executions", fromlist=["Author"]).Author("human", "chris"))
    collective_prompt = world.runner.plans[-1].plan.system_prompt
    for prompt in (lab_prompt, collective_prompt):
        assert "Brass clock face study — Accepted by Chris: that's the brass" in prompt
        assert "make the heading bigger — Proven" in prompt
        assert "Run npm install: approve" in prompt


def test_one_session_one_brain_whichever_system_ends_it(world):
    _open_in_lab(world)
    pid = world.project.id
    author = __import__("verdell.executions", fromlist=["Author"]).Author("human", "chris")
    world.app.product.converse_verdell(session_id=pid, text="keep the brass but warmer", project_id=pid, author=author)
    world.app.attention.record_outcome(kind="work", title="Iris made a warmer brass study", summary="",
                                       project_id=pid, member_id="", execution_id="")
    world.runner.replies.append(lambda f: (f / "index.html").write_text("<h1 class=warm>Harbour Board</h1>\n"))
    world.client.post(f"/v1/lab/projects/{pid}/turns", json={"text": "make the heading warmer", "mode": "act"})
    world.runner.consolidation = {"title": "Warmer brass", "summary": "s", "operations": [
        {"op": "add", "kind": "decision", "text": "The brass leans warm, in the art and in the page."},
        {"op": "add", "kind": "constraint", "text": "Readable from across the room"}]}
    closed = world.client.post(f"/v1/lab/projects/{pid}/sessions/close").json()["session"]
    told = world.runner.consolidated
    assert "What the session made or settled in the Collective" in told and "Iris made a warmer brass study" in told
    assert "What the session changed in LAB" in told and "make the heading warmer" in told
    assert "Canon (accepted truth kept separately" in told
    brain = world.client.get(f"/v1/projects/{pid}/brain").json()
    assert [m["text"] for m in brain["active"]] == ["The brass leans warm, in the art and in the page.",
                                                   "Readable from across the room"]
    assert brain["sessions"][0]["id"] == closed["id"]
    # The next session in either system starts fresh and knows it.
    assert world.client.get(f"/v1/lab/projects/{pid}/thread").json()["messages"] == []
    world.app.product.converse_verdell(session_id=pid, text="where were we?", project_id=pid, author=author)
    assert "The brass leans warm" in world.runner.plans[-1].plan.system_prompt
    found = world.client.post(f"/v1/projects/{pid}/remember", json={"query": "warmer brass"}).json()["results"]
    assert {r["text"] for r in found} >= {"keep the brass but warmer"}


def test_a_lab_project_can_join_the_collective(world, tmp_path):
    other = tmp_path / "Projects" / "tool"
    other.mkdir()
    made = world.client.post("/v1/lab/projects", json={"folder": str(other)}).json()
    assert world.app.projects.systems(made["id"]) == {"lab"}
    assert made["id"] not in [p["id"] for p in world.app.product.projects()]
    world.client.post(f"/v1/projects/{made['id']}/systems", json={"system": "collective"})
    assert made["id"] in [p["id"] for p in world.app.product.projects()]


def test_a_named_model_works_in_the_collective_too(world, monkeypatch):
    views = [{"id": "deepseek", "label": "DeepSeek", "enabled": True, "credential_present": True}]
    monkeypatch.setattr(world.app.product_settings, "list_providers", lambda: views)
    monkeypatch.setattr(world.app.product_settings, "list_models", lambda a: [{"id": "deepseek-chat"}])
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    rec = world.app.providers.get("deepseek")
    if rec is None:
        pytest.skip("no deepseek provider in this build")
    author = __import__("verdell.executions", fromlist=["Author"]).Author("human", "chris")
    pid = world.project.id
    world.app.product.converse_verdell(session_id=pid, text="use DeepSeek: give me three names", project_id=pid,
                                       author=author)
    assert world.runner.plans[-1].plan.route.route.model == "deepseek-chat"
    world.app.product.converse_verdell(session_id=pid, text="and three more", project_id=pid, author=author)
    assert world.runner.plans[-1].plan.route.route.model == "m"  # automatic again
    world.app.product.converse_verdell(session_id=pid, text="have Grok weigh in", project_id=pid, author=author)
    assert "Tell him so" in world.runner.plans[-1].plan.system_prompt


def test_a_lab_folder_opened_before_systems_were_recorded_stays_lab_only(world, tmp_path):
    other = tmp_path / "Projects" / "older"
    other.mkdir()
    made = world.client.post("/v1/lab/projects", json={"folder": str(other)}).json()
    with world.app.db.transaction() as conn:  # as an earlier build left it: a LAB folder, no systems recorded
        conn.execute("DELETE FROM proj_systems WHERE project_id = ?", (made["id"],))
    assert world.app.projects.systems(made["id"]) == {"lab"}
    assert made["id"] not in [p["id"] for p in world.app.product.projects()]


def test_lab_may_suggest_canon_but_only_chris_accepts_it(world):
    from verdell.collective import Capability as C
    _open_in_lab(world)
    pid = world.project.id
    world.client.post(f"/v1/lab/projects/{pid}/turns", json={"text": "why is the heading plain?"})
    grant = world.runner.plans[-1].plan.policy.capabilities
    assert C.CANON_PROPOSE in grant and C.CANON_RECORD not in grant
    assert "You cannot record it" in world.runner.plans[-1].plan.system_prompt
    # The session's consolidation suggests Canon; it waits under Needs You in both systems.
    world.app.evidence.record(project_id=pid, system="collective", kind="review", title="Brass study",
                              verdict="Accepted by Chris: that's the brass I meant", passed=True)
    world.runner.consolidation = {"title": "t", "summary": "s", "operations": [
        {"op": "canon", "text": "Numerals are engraved-style serif, never digital segments", "why": "Chris said so"},
        {"op": "canon", "text": "Readable from across the room"},  # already Canon: not suggested again
    ]}
    world.client.post(f"/v1/projects/{pid}/sessions/close")
    told = world.runner.consolidated
    assert "a decision only if one settles a lasting direction or constraint" in told and "Brass study" in told
    assert [e.title for e in world.app.canon.list(pid)] == ["Readable from across the room"]  # nothing recorded
    item = next(i for i in world.client.get(f"/v1/lab/projects/{pid}/pulse").json()["needs_you"] if i["kind"] == "canon")
    assert item["title"].startswith("Make Canon: Numerals are engraved-style")
    world.client.post(f"/v1/product/attention/{item['id']}", json={"response": "accept"})
    titles = [e["title"] for e in world.client.get(f"/v1/projects/{pid}/brain").json()["canon"]]
    assert any(t.startswith("Numerals are engraved-style") for t in titles)


def test_fresh_start_from_the_collective(world):
    pid = world.project.id
    author = __import__("verdell.executions", fromlist=["Author"]).Author("human", "chris")
    world.app.product.converse_verdell(session_id=pid, text="the brass should be warmer", project_id=pid, author=author)
    closed = world.client.post(f"/v1/projects/{pid}/sessions/close").json()["session"]
    assert closed["system"] == "collective"
    assert world.app.conversations.for_member(pid, VERDELL_ID) is None
    assert world.client.get("/v1/product/drafts").json()["drafts"] == []  # an archived session is not an idea
    found = world.client.post(f"/v1/projects/{pid}/remember", json={"query": "warmer brass"}).json()["results"]
    assert found and found[0]["text"] == "the brass should be warmer"
