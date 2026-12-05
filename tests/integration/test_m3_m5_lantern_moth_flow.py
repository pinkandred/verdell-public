"""M3–M5 on the Lantern Moth flow: scoped context, artifact capture + provenance, handoff, derived revision, review."""

from __future__ import annotations

import hashlib
import json

import pytest

from verdell.artifacts.models import ArtifactStatus
from verdell.artifacts.validation import validate
from verdell.executions import Author, ExecutionState
from verdell.proof import lantern_moth as lm
from verdell.proof.simulation import message_text
from verdell.review import Decision, NotAuthorized

from .conftest import hermes_transcript

HUMAN = Author("human", "chris")


@pytest.fixture()
def flow(app):
    providers = lm.start_simulation(app)
    state = lm.seed(app)
    iris = lm.run_iris(app)
    assert iris["state"] == "completed", iris
    handoff_id = lm.hand_off_to_milo(app, iris["execution_id"])
    milo_run = lm.start_milo(app, handoff_id)
    milo = milo_run.wait(120)
    assert milo.state is ExecutionState.COMPLETED, milo
    yield {"app": app, "providers": providers, "state": state, "iris": iris, "handoff_id": handoff_id, "milo": milo,
           "milo_record": app.executions.get(milo.execution_id)}
    for p in providers.values():
        p.close()


def _artifacts(app, state):
    arts = app.ledger.list_project(state["project_id"])
    concept = next(a for a in arts if a.title.endswith("concept v1"))
    note = next(a for a in arts if a.kind == "design_note")
    revision = next(a for a in arts if "Milo revision" in a.title)
    return concept, note, revision


def test_m3_each_member_sees_only_its_scoped_context(flow):
    app, providers = flow["app"], flow["providers"]
    iris_requests = [r for r in providers["sim-route-a"].chat_requests() if r.get("tools")]
    milo_requests = [r for r in providers["sim-route-b"].chat_requests() if r.get("tools")]
    iris_system = message_text(iris_requests[0]["messages"][0])
    milo_all = json.dumps(milo_requests)
    assert "You are Iris" in iris_system and "Lantern Moth" in iris_system and "Shape before detail" in iris_system
    assert "You are Milo" in milo_all and "Work is finished when the next stage can use it" in milo_all
    assert "A small nocturnal moth" in milo_all  # shared project context
    assert "Established facts" in milo_all and "deterministic checks: 5/6" in milo_all  # structured handoff
    # no Iris identity, objective, or transcript content reaches Milo
    for leaked in ("You are Iris", "Shape before detail", "Draw the Lantern Moth as an SVG", "iris_write_1",
                   "iris_submit_concept", "Concept and design note registered"):
        assert leaked not in milo_all, leaked
    milo_session = hermes_transcript(app, flow["milo_record"].hermes_session_id)
    assert not any("iris_" in json.dumps(r) for r in milo_session)


def test_m4_artifact_capture_and_provenance(flow):
    app, state = flow["app"], flow["state"]
    concept, note, revision = _artifacts(app, state)
    prov = app.ledger.provenance(concept.id)
    iris_record = app.executions.get(flow["iris"]["execution_id"])
    assert prov.project_id == state["project_id"] and prov.member_id == state["iris_id"]
    assert prov.execution_id == iris_record.id and prov.hermes_session_id == iris_record.hermes_session_id
    assert (prov.route["model"], prov.route["route_id"]) == ("sim-iris-a1", state["routes"]["sim-route-a"])
    assert (prov.executed_tool, prov.tool_call_id) == ("verdell_artifact_submit", "iris_submit_concept")
    assert (prov.source_tool, prov.source_tool_call_id, prov.source_path) == ("write_file", "iris_write_1", "lantern_moth_concept.svg")
    assert prov.contract == lm.CONTRACT and prov.recorded_at >= concept.created_at - 1
    data = app.ledger.bytes_of(concept.id)
    assert prov.content_hash == "sha256:" + hashlib.sha256(data).hexdigest() and data.startswith(b"<svg")
    assert (note.id, "companion_of", concept.id) in {(r["from_artifact_id"], r["kind"], r["to_artifact_id"])
                                                     for r in app.ledger.relations(note.id)}
    # independent of transcripts and workspaces: remove the workspace file, reopen Verdell without a runtime
    (app.projects.get(state["project_id"]).workspace / "lantern_moth_concept.svg").unlink()
    from verdell.app import VerdellApp
    cold = VerdellApp(app.data_dir)
    assert cold.ledger.bytes_of(concept.id) == data
    assert cold.ledger.export(concept.id)["provenance"]["source_tool"] == "write_file"


def test_m5_structured_handoff_derived_revision_and_review_authority(flow):
    app, state = flow["app"], flow["state"]
    concept, note, revision = _artifacts(app, state)
    handoff = app.handoffs.get(flow["handoff_id"])
    assert handoff.artifact_ids == (concept.id,) and handoff.from_member_id == state["iris_id"]
    assert handoff.to_member_id == state["milo_id"] and str(handoff.created_by) == "system:verdell-proof"
    assert app.handoffs.receiver_visible_ids(handoff) == (concept.id, note.id)

    rev_prov = app.ledger.provenance(revision.id)
    assert rev_prov.member_id == state["milo_id"] and rev_prov.handoff_id == handoff.id
    assert rev_prov.input_artifact_ids == (concept.id,) and rev_prov.route["model"] == "sim-milo-b1"
    assert (revision.id, "derived_from", concept.id) in {(r["from_artifact_id"], r["kind"], r["to_artifact_id"])
                                                         for r in app.ledger.relations(revision.id)}
    palette = app.projects.get(state["project_id"]).direction.palette
    assert not validate(app.ledger.bytes_of(concept.id), lm.CONTRACT.checks, palette=palette).passed
    assert validate(app.ledger.bytes_of(revision.id), lm.CONTRACT.checks, palette=palette).passed
    notes = app.review.notes(concept.id)
    assert notes and notes[0].author_member_id == state["milo_id"] and "svg.palette_subset" in notes[0].text
    assert app.ledger.get(concept.id).status is ArtifactStatus.PROPOSED  # a critique moves nothing

    for producer in (state["iris_id"], state["milo_id"]):
        with pytest.raises(NotAuthorized):
            app.review.decide(artifact_id=revision.id, decision=Decision.APPROVE, reviewer=Author("member", producer),
                              rationale="self-approval")
    assert app.ledger.get(revision.id).status is ArtifactStatus.PROPOSED

    app.review.decide(artifact_id=revision.id, decision=Decision.APPROVE, reviewer=HUMAN, rationale="usable at 64px")
    assert app.ledger.get(revision.id).status is ArtifactStatus.ACCEPTED
    assert app.ledger.get(concept.id).status is ArtifactStatus.SUPERSEDED
    assert app.ledger.get(note.id).status is ArtifactStatus.PROPOSED
