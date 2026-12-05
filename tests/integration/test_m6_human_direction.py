"""M6: human steer / interrupt / resume on Milo, with member identity independent of route."""

from __future__ import annotations

import json
import time

from verdell.artifacts.validation import validate
from verdell.executions import Author, DirectionKind, DirectionStatus, ExecutionState
from verdell.proof import lantern_moth as lm
from verdell.proof.simulation import message_text

from .conftest import hermes_transcript

HUMAN = Author("human", "chris")
STEER_TEXT = "Make the wings asymmetric: the right wing grows larger."
RESUME_TEXT = "Keep the asymmetry and finish."
ASYMMETRIC_WING = "M128 118 C 196 48"


def _wait_until(predicate, *, timeout: float, interval: float = 0.1, what: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(f"timed out after {timeout}s waiting for {what}")


def _content(row: dict) -> str:
    return message_text(row)


def test_m6_steer_interrupt_resume_keeps_milo_identity_across_routes(app):
    providers = lm.start_simulation(
        app,
        lm.SimulationControls(steer_window=30, hold_for_interrupt=True, critique_word_delay=0.3),
    )
    try:
        state = lm.seed(app)
        milo_before = app.members.get(state["milo_id"])
        iris = lm.run_iris(app)
        assert iris["state"] == ExecutionState.COMPLETED.value, iris
        assert iris["artifact_ids"], iris

        hof = lm.hand_off_to_milo(app, iris["execution_id"])
        run = lm.start_milo(app, hof)
        steer = run.steer(STEER_TEXT, HUMAN)

        _wait_until(
            lambda: any(
                e["phase"] == "complete" and e["executed_tool"] == "verdell_artifact_inspect"
                for e in app.executions.tool_events(run.execution_id)
            ),
            timeout=45,
            what="Milo verdell_artifact_inspect to complete",
        )
        time.sleep(1)

        interrupt = run.interrupt("stop, I want to redirect", HUMAN)
        out = run.wait(60)
        assert out is not None, "Milo did not finish after interrupt"
        assert out.state is ExecutionState.INTERRUPTED, out

        record = app.executions.get(run.execution_id)
        assert record.member_id == state["milo_id"]
        session_id = record.hermes_session_id

        steer = app.executions.direction(steer.id)
        interrupt = app.executions.direction(interrupt.id)
        assert steer.status is DirectionStatus.DELIVERED, steer
        assert "hermes session" in steer.evidence and "message" in steer.evidence, steer.evidence
        assert interrupt.status is DirectionStatus.DELIVERED, interrupt
        assert str(steer.author) == "human:chris" and str(interrupt.author) == "human:chris"
        assert steer.plane == "data" and interrupt.plane == "control"

        transcript = hermes_transcript(app, session_id)
        steer_indexes = [
            i for i, row in enumerate(transcript)
            if row["role"] == "user" and "[Verdell direction from human:chris]" in _content(row)
        ]
        assert steer_indexes, [(r["role"], _content(r)[:240]) for r in transcript]
        steer_at = steer_indexes[0]
        assert steer_at > 0 and transcript[steer_at - 1]["role"] == "tool", [
            (r["role"], _content(r)[:240]) for r in transcript[max(0, steer_at - 2):steer_at + 1]
        ]
        assert STEER_TEXT in _content(transcript[steer_at])

        inbox = app.executions.directions(run.execution_id)
        assert {d.id for d in inbox} >= {steer.id, interrupt.id}

        r2 = app.runner.resume(
            run.execution_id,
            message=RESUME_TEXT,
            author=HUMAN,
            route_override=app.routes.by_label("sim-route-b2").id,
        )
        resumed = r2.wait(120)
        assert resumed is not None, "resume did not finish"
        assert resumed.state is ExecutionState.COMPLETED, resumed
        assert r2.execution_id == run.execution_id

        after = app.executions.get(run.execution_id)
        assert after.hermes_session_id == session_id
        assert after.member_id == state["milo_id"]
        segments = app.executions.segments(run.execution_id)
        assert [s["route"]["model"] for s in segments] == ["sim-milo-b1", "sim-milo-b2"]
        assert [s["route"]["label"] for s in segments] == ["sim-route-b", "sim-route-b2"]
        assert {s["hermes_session_id"] for s in segments} == {session_id}

        milo_after = app.members.get(state["milo_id"])
        assert milo_after == milo_before
        assert milo_after.name == "Milo"
        assert milo_after.default_route_id == state["routes"]["sim-route-b"]

        arts = app.ledger.list_project(state["project_id"])
        concept = next(a for a in arts if a.execution_id == iris["execution_id"] and a.kind == "svg_concept")
        revisions = [a for a in arts if a.execution_id == run.execution_id and a.kind == "svg_concept"]
        assert revisions, {
            "artifacts": [(a.kind, a.title, a.execution_id) for a in arts],
            "resume_state": resumed.state.value,
            "resume_text": resumed.final_text[:500],
            "b2_messages": [
                [(m.get("role"), message_text(m)[:240]) for m in req.get("messages", [])]
                for req in providers["sim-route-b2"].chat_requests()
            ],
        }
        revision = revisions[0]
        svg = app.ledger.bytes_of(revision.id).decode()
        assert ASYMMETRIC_WING in svg
        palette = app.projects.get(state["project_id"]).direction.palette
        assert validate(app.ledger.bytes_of(revision.id), lm.CONTRACT.checks, palette=palette).passed
        assert not validate(app.ledger.bytes_of(concept.id), lm.CONTRACT.checks, palette=palette).passed

        relations = {(r["from_artifact_id"], r["kind"], r["to_artifact_id"]) for r in app.ledger.relations(revision.id)}
        assert (revision.id, "derived_from", concept.id) in relations

        rev_prov = app.ledger.provenance(revision.id)
        assert rev_prov.member_id == state["milo_id"]
        assert rev_prov.execution_id == run.execution_id
        assert rev_prov.hermes_session_id == session_id
        assert rev_prov.handoff_id == hof
        assert rev_prov.input_artifact_ids == (concept.id,)
        assert rev_prov.executed_tool == "verdell_artifact_submit"
        assert rev_prov.route["model"] == "sim-milo-b2"
        assert rev_prov.route["label"] == "sim-route-b2"
        assert rev_prov.segment_seq == 2
        assert rev_prov.contract == lm.CONTRACT
        assert rev_prov.content_hash == revision.content_hash

        directions = app.executions.directions(run.execution_id)
        kinds = {d.kind: d for d in directions}
        assert DirectionKind.STEER in kinds and DirectionKind.INTERRUPT in kinds and DirectionKind.RESUME in kinds
        assert kinds[DirectionKind.RESUME].status is DirectionStatus.DELIVERED, kinds[DirectionKind.RESUME]
        assert all(str(d.author) == "human:chris" for d in directions), directions

        milo_requests = [r for r in providers["sim-route-b"].chat_requests() if r.get("tools")]
        milo_b2_requests = [r for r in providers["sim-route-b2"].chat_requests() if r.get("tools")]
        milo_all = json.dumps(milo_requests + milo_b2_requests)
        assert "You are Milo" in milo_all
        for leaked in ("You are Iris", "Shape before detail", "Draw the Lantern Moth as an SVG",
                       "iris_write_1", "iris_submit_concept", "Concept and design note registered"):
            assert leaked not in milo_all, leaked
        assert not any("iris_" in json.dumps(row) for row in hermes_transcript(app, session_id))
        assert milo_b2_requests, "resume did not hit sim-route-b2"
        resume_history = [message_text(m) for r in milo_b2_requests for m in r.get("messages", [])]
        assert any(STEER_TEXT in text for text in resume_history), resume_history
        assert any(RESUME_TEXT in text for text in resume_history), resume_history
        assert any("asymmetr" in text.lower() for text in resume_history)
    finally:
        for provider in providers.values():
            provider.close()
