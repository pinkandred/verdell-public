"""M6 CLI proof: steer / interrupt / resume survive process boundaries."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from verdell.app import VerdellApp
from verdell.artifacts.models import ArtifactStatus
from verdell.artifacts.validation import validate
from verdell.executions import DirectionKind, DirectionStatus, ExecutionState
from verdell.proof import lantern_moth as lm

HUMAN = "human:chris"
STEER_TEXT = "keep the wings asymmetric"
RESUME_TEXT = "Keep the asymmetry and finish."
ASYMMETRIC_WING = "M128 118 C 196 48"


def _cli(data_dir: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "verdell.cli", "proof", *args, "--data-dir", str(data_dir)],
        capture_output=True, text=True, timeout=timeout,
    )


def _tag(output: str, name: str) -> dict:
    prefix = name + " "
    for line in output.splitlines():
        if line.startswith(prefix):
            return json.loads(line[len(prefix):])
    raise AssertionError(f"missing {name} in output:\n{output}")


def _wait_until(predicate, *, timeout: float, what: str, interval: float = 0.1) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError(f"timed out after {timeout}s waiting for {what}")


def test_lantern_moth_cli_steer_interrupt_resume_and_review(tmp_path):
    data_dir = tmp_path / "verdell"
    run_err = (tmp_path / "run.err").open("w")
    run = subprocess.Popen(
        [sys.executable, "-m", "verdell.cli", "proof", "run", "--data-dir", str(data_dir),
         "--steer-window", "60", "--hold-for-interrupt", "--timeout", "180"],
        stdout=subprocess.PIPE, stderr=run_err, text=True, bufsize=1,
    )
    stdout_lines: list[str] = []
    milo_started = None
    try:
        deadline = time.monotonic() + 120
        assert run.stdout is not None
        while time.monotonic() < deadline:
            line = run.stdout.readline()
            if line == "" and run.poll() is not None:
                break
            if not line:
                time.sleep(0.05)
                continue
            stdout_lines.append(line.rstrip("\n"))
            if line.startswith("MILO_STARTED "):
                milo_started = json.loads(line[len("MILO_STARTED "):])
                break
        assert milo_started, {
            "code": run.poll(),
            "stdout": "\n".join(stdout_lines),
            "stderr": (tmp_path / "run.err").read_text()[-4000:],
        }
        execution_id = milo_started["execution_id"]
        session_id = milo_started["session_id"]

        steer = _cli(data_dir, "steer", STEER_TEXT, "--member", "Milo", "--author", HUMAN)
        assert steer.returncode == 0, steer.stderr
        recorded = _tag(steer.stdout, "STEER_RECORDED")
        assert recorded["execution_id"] == execution_id

        store = VerdellApp(data_dir)
        _wait_until(
            lambda: any(
                e["phase"] == "complete" and e["executed_tool"] == "verdell_artifact_inspect"
                for e in store.executions.tool_events(execution_id)
            ),
            timeout=45,
            what="Milo inspect to complete in the run process",
        )
        time.sleep(1)

        interrupt = _cli(data_dir, "interrupt", "--member", "Milo", "--reason", "stop, I want to redirect",
                         "--author", HUMAN)
        assert interrupt.returncode == 0, interrupt.stderr
        assert _tag(interrupt.stdout, "INTERRUPT_RECORDED")["execution_id"] == execution_id

        rest, _ = run.communicate(timeout=60)
        stdout_lines.extend(rest.splitlines())
        milo_done = _tag("\n".join(stdout_lines), "MILO_DONE")
        assert milo_done["state"] == ExecutionState.INTERRUPTED.value, milo_done
        assert run.returncode == 0
    finally:
        if run.poll() is None:
            run.terminate()
            try:
                run.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                run.kill()
        run_err.close()

    resume = _cli(data_dir, "resume", RESUME_TEXT, "--member", "Milo", "--author", HUMAN,
                  "--route", "sim-route-b2", "--timeout", "120", timeout=150)
    assert resume.returncode == 0, resume.stderr + resume.stdout
    resumed = _tag(resume.stdout, "RESUMED")
    resume_done = _tag(resume.stdout, "RESUME_DONE")
    assert resumed["execution_id"] == execution_id
    assert resume_done["state"] == ExecutionState.COMPLETED.value, resume_done

    app = VerdellApp(data_dir).start_runtime()
    status = lm.status(app)
    assert len({status["project_id"]}) == 1
    milo_exec = next(e for e in status["executions"] if e["member"] == "Milo")
    iris_exec = next(e for e in status["executions"] if e["member"] == "Iris")
    assert milo_exec["id"] == execution_id
    assert milo_exec["hermes_session_id"] == session_id
    assert milo_exec["state"] == ExecutionState.COMPLETED.value
    assert [s["model"] for s in milo_exec["segments"]] == ["sim-milo-b1", "sim-milo-b2"]
    assert [s["route"] for s in milo_exec["segments"]] == ["sim-route-b", "sim-route-b2"]
    assert {s.get("hermes_session_id", session_id) for s in app.executions.segments(execution_id)} == {session_id}

    milo = app.members.by_name("Milo")
    iris = app.members.by_name("Iris")
    assert milo.name == "Milo" and milo.id != iris.id
    assert milo.default_route_id == app.routes.by_label("sim-route-b").id

    directions = {d["kind"]: d for d in milo_exec["directions"]}
    assert directions["steer"]["author"] == HUMAN
    assert directions["interrupt"]["author"] == HUMAN
    assert directions["resume"]["author"] == HUMAN
    assert directions["steer"]["status"] == DirectionStatus.DELIVERED.value
    assert directions["interrupt"]["status"] == DirectionStatus.DELIVERED.value
    assert directions["resume"]["status"] == DirectionStatus.DELIVERED.value
    assert STEER_TEXT in directions["steer"]["text"]
    assert all(d["author"] == HUMAN for d in milo_exec["directions"])

    transcript = app.backend.transcript(session_id)
    assert any("[Verdell direction from human:chris]" in str(row.get("content")) for row in transcript)
    assert not any("iris_" in json.dumps(row) for row in transcript)

    concept = next(a for a in status["artifacts"] if a["by"] == "Iris" and a["kind"] == "svg_concept")
    revision = next(a for a in status["artifacts"] if a["by"] == "Milo" and a["kind"] == "svg_concept")
    note = next(a for a in status["artifacts"] if a["kind"] == "design_note")
    svg = app.ledger.bytes_of(revision["id"]).decode()
    assert ASYMMETRIC_WING in svg
    palette = app.projects.get(status["project_id"]).direction.palette
    assert validate(app.ledger.bytes_of(revision["id"]), lm.CONTRACT.checks, palette=palette).passed
    assert [revision["id"], "derived_from", concept["id"]] in [list(r) for r in revision["relations"]]
    assert [note["id"], "companion_of", concept["id"]] in [list(r) for r in note["relations"]]

    prov = app.ledger.provenance(revision["id"])
    assert prov.member_id == milo.id
    assert prov.execution_id == execution_id
    assert prov.hermes_session_id == session_id
    assert prov.handoff_id == milo_exec["handoff_id"]
    assert prov.input_artifact_ids == (concept["id"],)
    assert prov.executed_tool == "verdell_artifact_submit"
    assert prov.route["model"] == "sim-milo-b2"
    assert prov.segment_seq == 2

    refused = _cli(data_dir, "review", revision["id"], "--decision", "approve", "--reviewer", f"member:{milo.id}")
    assert refused.returncode == 3, refused.stdout + refused.stderr
    assert "refused" in refused.stderr.lower()

    reviewed = _cli(data_dir, "review", revision["id"], "--decision", "approve",
                    "--reviewer", HUMAN, "--rationale", "usable at 64px")
    assert reviewed.returncode == 0, reviewed.stderr
    recorded_review = _tag(reviewed.stdout, "REVIEW_RECORDED")
    assert recorded_review["decision"] == "approve"
    assert recorded_review["status_now"] == ArtifactStatus.ACCEPTED.value

    listed = _cli(data_dir, "status")
    assert listed.returncode == 0, listed.stderr
    payload = json.loads(listed.stdout)
    after_rev = next(a for a in payload["artifacts"] if a["id"] == revision["id"])
    after_concept = next(a for a in payload["artifacts"] if a["id"] == concept["id"])
    assert after_rev["status"] == ArtifactStatus.ACCEPTED.value
    assert after_concept["status"] == ArtifactStatus.SUPERSEDED.value
    assert [revision["id"], "supersedes", concept["id"]] in [list(r) for r in after_rev["relations"]]
    assert iris_exec["state"] == ExecutionState.COMPLETED.value
