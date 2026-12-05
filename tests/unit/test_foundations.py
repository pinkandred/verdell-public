from __future__ import annotations

import sqlite3

import pytest

from verdell.app import VerdellApp
from verdell.artifacts.models import ArtifactStatus, RelationKind
from verdell.artifacts.validation import validate
from verdell.collective import MemberStore
from verdell.context import ContextScope, ScopeViolation
from verdell.executions import Author
from verdell.review import Decision, NotAuthorized
from verdell.routing import RouteResolver, RouteUnavailable
from verdell.storage import Database, SchemaTooNew

from .conftest import BAD_SVG, CONTRACT, GOOD_SVG, HUMAN, PALETTE


# ── storage ──────────────────────────────────────────────────────────────────

def test_migrations_must_be_exactly_one_per_version(tmp_path):
    db = Database(tmp_path / "x.db")
    with pytest.raises(ValueError):
        db.migrate("demo", 2, ((1, "CREATE TABLE IF NOT EXISTS coll_a (x INT)"),))


def test_database_written_by_newer_build_is_refused(tmp_path):
    path = tmp_path / "v.db"
    VerdellApp(tmp_path / "app")  # creates schema elsewhere; use a direct store for this db
    db = Database(path)
    MemberStore(db)
    with db.transaction() as conn:
        conn.execute("UPDATE verdell_schema SET version = 99 WHERE store = 'collective'")
    with pytest.raises(SchemaTooNew):
        MemberStore(Database(path))


def test_reopening_an_app_preserves_state(tmp_path, world):
    member_id = world.iris.id
    reopened = VerdellApp(world.app.data_dir)
    assert reopened.members.get(member_id).identity == world.iris.identity


# ── routing ──────────────────────────────────────────────────────────────────

def test_route_resolution_prefers_project_assignment_and_never_falls_back(world):
    env = {"U_A": "http://a", "K_A": "ka", "U_B": "http://b", "K_B": "kb"}
    resolver = RouteResolver(world.app.routes, environ=env)
    assert resolver.resolve(world.iris, world.project.id).route.model == "m-a"
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=world.route_b.id)
    resolved = resolver.resolve(world.iris, world.project.id)
    assert (resolved.route.model, resolved.source) == ("m-b", "project-assignment")
    assert "kb" not in str(resolved.snapshot())
    with pytest.raises(RouteUnavailable, match="K_B"):
        RouteResolver(world.app.routes, environ={"U_B": "http://b"}).resolve(world.iris, world.project.id)


def test_runtime_can_veto_a_route_by_name(world):
    resolver = RouteResolver(world.app.routes, runtime_supports=lambda r: "sdk missing",
                             environ={"U_A": "x", "K_A": "y"})
    with pytest.raises(RouteUnavailable, match="sdk missing"):
        resolver.resolve(world.iris, world.project.id)


# ── artifacts ────────────────────────────────────────────────────────────────

def test_artifact_exists_outside_any_transcript_with_full_provenance(world):
    artifact = world.record()
    assert artifact.status is ArtifactStatus.PROPOSED
    assert world.app.ledger.bytes_of(artifact.id) == GOOD_SVG
    prov = world.app.ledger.provenance(artifact.id)
    assert (prov.member_id, prov.execution_id, prov.executed_tool) == (world.iris.id, world.iris_exec.id, "verdell_artifact_submit")
    assert prov.content_hash == artifact.content_hash and prov.contract == CONTRACT


def test_content_store_detects_corruption(world):
    artifact = world.record()
    path = world.app.ledger.content._path(artifact.content_hash.split(":")[1])
    path.write_bytes(b"tampered")
    with pytest.raises(IOError):
        world.app.ledger.bytes_of(artifact.id)


def test_validation_is_deterministic_and_fails_closed():
    assert validate(GOOD_SVG, CONTRACT.checks, palette=PALETTE).passed
    bad = validate(BAD_SVG, CONTRACT.checks, palette=PALETTE)
    assert not bad.passed and "outside palette" in bad.summary()
    assert not validate(b"<not-xml", CONTRACT.checks, palette=PALETTE).passed
    assert not validate(GOOD_SVG, ("svg.no_such_check",)).passed
    assert not validate(GOOD_SVG, ()).passed  # nothing checked is not a pass


# ── review ───────────────────────────────────────────────────────────────────

def test_members_cannot_make_review_decisions(world):
    artifact = world.record()
    with pytest.raises(NotAuthorized):
        world.app.review.decide(artifact_id=artifact.id, decision=Decision.APPROVE,
                                reviewer=Author("member", world.iris.id), rationale="looks great")
    assert world.app.ledger.get(artifact.id).status is ArtifactStatus.PROPOSED


def test_member_notes_move_no_status(world):
    artifact = world.record()
    world.app.review.add_note(artifact_id=artifact.id, author_member_id=world.milo.id, execution_id="exe_x", text="fix palette")
    assert world.app.ledger.get(artifact.id).status is ArtifactStatus.PROPOSED


def test_approving_a_derivative_supersedes_its_parent(world):
    parent = world.record(BAD_SVG)
    child = world.record(GOOD_SVG, member=world.milo, relations=[(RelationKind.DERIVED_FROM, parent.id)])
    world.app.review.decide(artifact_id=child.id, decision=Decision.APPROVE, reviewer=HUMAN, rationale="usable")
    assert world.app.ledger.get(child.id).status is ArtifactStatus.ACCEPTED
    assert world.app.ledger.get(parent.id).status is ArtifactStatus.SUPERSEDED
    kinds = {(r["from_artifact_id"], r["kind"], r["to_artifact_id"]) for r in world.app.ledger.relations(child.id)}
    assert (child.id, "supersedes", parent.id) in kinds and (child.id, "derived_from", parent.id) in kinds
    with pytest.raises(ValueError):
        world.app.review.decide(artifact_id=parent.id, decision=Decision.APPROVE, reviewer=HUMAN, rationale="")
    history = [e["to_status"] for e in world.app.ledger.status_history(parent.id)]
    assert history == ["proposed", "superseded"]


def test_uncertain_changes_nothing(world):
    artifact = world.record()
    world.app.review.decide(artifact_id=artifact.id, decision=Decision.UNCERTAIN, reviewer=HUMAN, rationale="can't tell")
    assert world.app.ledger.get(artifact.id).status is ArtifactStatus.PROPOSED


# ── handoff & context ────────────────────────────────────────────────────────

def test_handoff_facts_come_from_verdell_not_the_producer(world):
    concept = world.record(BAD_SVG)
    note = world.record(b"# note", kind="design_note", relations=[(RelationKind.COMPANION_OF, concept.id)])
    handoff = world.app.handoffs.create(from_execution_id=world.iris_exec.id, to_member_id=world.milo.id,
                                        objective_id=world.milo_obj.id, artifact_ids=(concept.id,), created_by=HUMAN)
    text = handoff.render()
    assert f"{concept.id} deterministic checks: 3/4" in text and "outside palette" in text
    assert f"{note.id} is a design_note describing {concept.id}" in text
    assert "avoid: white" in text
    with pytest.raises(ValueError):
        world.app.handoffs.create(from_execution_id=world.iris_exec.id, to_member_id=world.iris.id,
                                  objective_id=world.milo_obj.id, artifact_ids=(), created_by=HUMAN)


def test_context_is_member_scoped_and_has_no_transcript_scope(world):
    concept = world.record()
    handoff = world.app.handoffs.create(from_execution_id=world.iris_exec.id, to_member_id=world.milo.id,
                                        objective_id=world.milo_obj.id, artifact_ids=(concept.id,), created_by=HUMAN)
    ctx = world.app.context.resolve(member_id=world.milo.id, objective_id=world.milo_obj.id, handoff_id=handoff.id)
    rendered = ctx.system_prompt() + ctx.task_message()
    assert "MILO-PHILOSOPHY" in rendered and "BRIEF" in rendered and concept.id in rendered
    assert "IRIS-PHILOSOPHY" not in rendered
    assert set(ctx.scopes_used) == {f"member:{world.milo.id}", f"project:{world.project.id}",
                                    f"artifact:{concept.id}", f"handoff:{handoff.id}"}
    with pytest.raises(ScopeViolation):
        ContextScope("execution", world.iris_exec.id)
    with pytest.raises(ScopeViolation):  # Iris cannot be resolved into Milo's objective
        world.app.context.resolve(member_id=world.iris.id, objective_id=world.milo_obj.id)
    with pytest.raises(ScopeViolation):  # a handoff addressed to Milo is not Iris's
        world.app.context.resolve(member_id=world.iris.id, objective_id=world.iris_obj.id, handoff_id=handoff.id)


def test_directions_record_plane_and_author(world):
    from verdell.executions import DirectionKind
    steer = world.app.executions.add_direction(world.iris_exec.id, DirectionKind.STEER, HUMAN, "bigger wings")
    stop = world.app.executions.add_direction(world.iris_exec.id, DirectionKind.INTERRUPT, HUMAN, "stop")
    assert (steer.plane, stop.plane) == ("data", "control")
    assert str(world.app.executions.direction(steer.id).author) == "human:chris"
