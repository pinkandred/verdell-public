"""The review loop: validate, grade, accept or send back, and remember why."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from verdell import attention as att
from verdell.app import VerdellApp
from verdell.artifacts.models import ArtifactStatus
from verdell.autonomy import GUIDED
from verdell.executions import ExecutionState
from verdell.grading import pack
from verdell.grading.roster import apply_roster
from verdell.orchestration import ExecutionOutcome
from verdell.projects import AestheticDirection
from verdell.review import NotAuthorized, Decision
from verdell.executions import Author
from verdell.workbench import PIECE_ACTIVE, PIECE_COMPLETE, PIECE_NEEDS_YOU, WorkPieceDraft

PACK = Path(__file__).resolve().parents[2] / "packs" / "example"
TABLE = b"| crate | cell | height |\n| crate-1 | B2 | floating 40 cm |\n"
BAD = {"letter": "C", "why": "the table exists", "holds_back": ["crate-1 floats 40 cm above the ground"],
       "fixes": [{"fix": "rest crate-1 on the ground", "dont": "leave a crate floating", "because": "the player sees it at once",
                  "evidence": "the height column reads 0"}]}
GOOD = {"letter": "A", "why": "every object rests on the ground", "holds_back": ["lantern spacing is a little even"],
        "fixes": [], "worked": "check every height before handing in"}


@pytest.fixture(autouse=True)
def programs(monkeypatch):
    """Routes resolve without the real command line tools (the test home has none signed in)."""
    for name in ("CLAUDE", "CODEX", "AGY"):
        monkeypatch.setenv(f"VERDELL_CLI_{name}", "/bin/true")


class Studio:
    def __init__(self, tmp_path, monkeypatch):
        app = self.app = VerdellApp(tmp_path / "verdell")
        self.project = app.projects.create(title="Crate Yard", brief="a small warehouse level",
                                           direction=AestheticDirection("d", (), ()))
        pack.set_taste(app, self.project.id, PACK / "grading.md")
        self.members = apply_roster(app, self.project.id, PACK / "members.json")
        app.product_settings.put_project_autonomy(self.project.id, GUIDED)
        mara = self.members["Ada Park"]
        self.objective = app.workbench.install(
            project_id=self.project.id, title="Crate yard", intent="a clean level",
            criteria=("Nothing floats", "The route can be walked"),
            pieces=(WorkPieceDraft(key="a", title="Level pass on the yard", description="place the crates",
                                   owner_id=mara, artifact_expectation="an object table"),
                    WorkPieceDraft(key="b", title="Level pass on the dock", description="place the crates",
                                   owner_id=mara, artifact_expectation="an object table")),
            member_ids=frozenset({mara}))
        self.pieces = app.workbench.list_pieces(self.objective.id)
        self.asked, self.resumed, self.grades, self.launched = [], [], [], []
        monkeypatch.setattr(app.work, "_launch", lambda record, **kw: self.launched.append(record.id))
        monkeypatch.setattr(app.work, "_defer", lambda fn, delay=0.0: fn())
        monkeypatch.setattr(app.work, "dispatch", lambda *a, **k: [])
        monkeypatch.setattr(app.work, "resume", lambda record_id, message, author, raw=False:
                            self.resumed.append((record_id, message, author)))
        monkeypatch.setattr(app.runner, "complete_once", self.complete)

    def complete(self, **kw):
        self.asked.append(kw)
        if kw["role"] == "planning":
            return "- Every crate rests on the ground", {"model": "claude-opus-5-5", "execution_id": "x"}
        if kw["role"] == "reviewer":
            return "FAIL: nothing floats. 01-table.md line 2: crate-1 floats 40 cm.", {"execution_id": "val"}
        return json.dumps(self.grades.pop(0)), {"model": "claude-opus-5-5", "execution_id": "gr"}

    def start(self, piece):
        self.app.work.run_piece(piece.id, author="human:chris")
        return self.app.executions.get(self.app.workbench.get_piece(piece.id).execution_id)

    def deliver(self, record, data=TABLE, title="table.md"):
        artifact = self.app.work._record_artifact(record, data=data, kind="document", title=title,
                                                  media_type="text/markdown", source_tool="write")
        self.app.work._finish_work(record, ExecutionOutcome(execution_id=record.id, state=ExecutionState.COMPLETED, segment_seq=0, error="",
                                                            final_text="Success! Everything passes."))
        return self.app.ledger.get(artifact.id)


@pytest.fixture()
def studio(tmp_path, monkeypatch, programs):
    return Studio(tmp_path, monkeypatch)


def test_the_start_item_shows_what_the_work_will_be_graded_against(studio):
    app, piece = studio.app, studio.pieces[0]
    with pytest.raises(Exception, match="asks Chris"):
        app.work.run_piece(piece.id, autonomous=True)
    (item,) = [i for i in app.attention.open_items(studio.project.id) if i.kind == att.START]
    assert "graded against" in item.detail and "Every crate rests on the ground" in item.detail
    assert "It contradicts nothing in accepted Canon" in item.detail
    assert "No dependency outside the standard library" in item.detail  # the member's rubric
    assert studio.launched == []


def test_a_bad_deliverable_is_rejected_with_the_defect_named_whatever_its_maker_says(studio):
    app, piece = studio.app, studio.pieces[0]
    app.canon.add(project_id=studio.project.id, title="Crates", content="Crates rest on the ground.")
    studio.grades = [BAD]
    record = studio.start(piece)
    artifact = studio.deliver(record)
    assert artifact.status is ArtifactStatus.REVISION_REQUESTED
    (decision,) = app.review.decisions(artifact.id)
    assert str(decision.reviewer) == "system:verdell" and "crate-1 floats 40 cm" in decision.rationale
    assert app.workbench.get_piece(piece.id).status != PIECE_COMPLETE
    (note,) = app.review.notes(artifact.id)
    assert note.author_member_id == studio.members["Milo"] and "crate-1" in note.text
    validate, graded = [k for k in studio.asked if k["role"] != "planning"]
    assert validate["member_id"] == studio.members["Milo"] and validate["workspace"].is_dir()
    assert "Crates rest on the ground." in validate["message"]
    assert any(p.name.startswith("01-table") for p in validate["workspace"].iterdir())
    assert "crate-1 floats 40 cm" in graded["message"] and "a claim, not proof" in graded["message"]
    assert "floating 40 cm" in graded["message"]  # the file itself, not only the report
    (record_id, message, author), = studio.resumed
    assert record_id == record.id and author == "system:verdell" and "rest crate-1 on the ground" in message


def test_a_revise_writes_a_dont_because_lesson_the_next_matching_assignment_gets(studio):
    app, project = studio.app, studio.project
    studio.grades = [BAD]
    studio.deliver(studio.start(studio.pieces[0]))
    lessons = [p for p in app.brain.practices.store.list(project.id) if p.kind == "avoid"]
    (lesson,) = [p for p in lessons if p.source.get("by") == "verdell_review"]
    assert lesson.body["avoid"] == [{"do_not": "leave a crate floating", "because": "the player sees it at once"}]
    assert lesson.strength == ("verdell_review",)
    nxt = studio.pieces[1]
    member = app.members.get(studio.members["Ada Park"])
    prompt = app.work.member_prompt(member, project, app.work.autonomy(project.id), workspace=project.workspace,
                                    roots=(), background=True, task=f"{nxt.title}\n{nxt.description}")
    assert "Do not: leave a crate floating — the player sees it at once" in prompt


def test_an_approval_accepts_the_work_and_keeps_what_worked_below_chris_and_proof(studio):
    app, piece = studio.app, studio.pieces[0]
    studio.grades = [GOOD]
    artifact = studio.deliver(studio.start(piece))
    assert artifact.status is ArtifactStatus.ACCEPTED and app.workbench.get_piece(piece.id).status == PIECE_COMPLETE
    (method,) = [p for p in app.brain.practices.store.list(studio.project.id)
                 if p.source.get("by") == "verdell_review"]
    assert method.body["method"] == "check every height before handing in" and studio.resumed == []
    from verdell.brain.practice import STRENGTH_WEIGHT
    weigh = lambda s: STRENGTH_WEIGHT.get(s, 0.5)  # noqa: E731
    assert weigh("observed") < weigh("verdell_review") < weigh("proof_backed") <= weigh("accepted")


def test_three_failed_passes_raise_one_needs_you_with_the_history(studio):
    app, piece = studio.app, studio.pieces[0]
    studio.grades = [BAD, BAD, BAD]
    record = studio.start(piece)
    for n in range(3):
        studio.deliver(record, TABLE + f"pass {n}".encode(), f"table-{n}.md")
    assert len(studio.resumed) == 2 and app.workbench.get_piece(piece.id).status == PIECE_NEEDS_YOU
    (item,) = [i for i in app.attention.open_items(studio.project.id) if i.payload.get("review")]
    assert item.detail.count("Pass ") == 3 and "crate-1 floats" in item.detail
    # Plain answers: an "Approve" button here once meant accepting the failed work.
    assert item.as_product()["options"] == ["try again", "accept", "stop"]
    app.work.respond(item.id, "move the crate to C3")
    assert len(studio.resumed) == 3 and app.workbench.get_piece(piece.id).status == PIECE_ACTIVE


def test_nothing_is_accepted_when_the_review_cannot_happen(studio, monkeypatch):
    app, piece = studio.app, studio.pieces[0]
    monkeypatch.setattr(app.runner, "complete_once", lambda **kw: ("", {"error": "no route", "execution_id": "e"}))
    artifact = studio.deliver(studio.start(piece))
    assert artifact.status is ArtifactStatus.PROPOSED and app.workbench.get_piece(piece.id).status != PIECE_COMPLETE
    assert [i for i in app.attention.open_items(studio.project.id) if i.kind == att.BLOCKED]


def test_a_member_cannot_decide_and_a_project_without_a_taste_is_left_alone(studio):
    app = studio.app
    studio.grades = [BAD]
    artifact = studio.deliver(studio.start(studio.pieces[0]))
    with pytest.raises(NotAuthorized):
        app.review.decide(artifact_id=artifact.id, decision=Decision.APPROVE,
                          reviewer=Author("member", studio.members["Milo"]), rationale="fine")
    other = app.projects.create(title="Other", brief="b", direction=AestheticDirection("d", (), ()))
    assert not app.review_loop.enabled(other.id)


def test_the_roster_is_the_new_one_and_the_retired_keep_their_records(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    from verdell.collective import IdentityKind, ToolPolicy
    old = app.members.create(name="Mara Venn", role="Tactile Puzzle Designer", default_route_id="",
                             identity={IdentityKind.PHILOSOPHY: "felt"}, tool_policy=ToolPolicy("p", frozenset()))
    project = app.projects.create(title="Slugify", brief="b", direction=AestheticDirection("d", (), ()))
    roster = tmp_path / "members.json"
    roster.write_text(json.dumps({**json.loads((PACK / "members.json").read_text()), "archive": ["Mara Venn"]}))
    first = apply_roster(app, project.id, roster)
    assert apply_roster(app, project.id, roster) == first
    assert sorted(m.name for m in app.members.list()) == ["Ada Park", "Milo", "Rowan Hale"]
    assert app.members.get(old.id).name == "Mara Venn" and [m.name for m in app.members.archived()] == ["Mara Venn"]
    models = {}
    for name, member_id in first.items():
        route = app.route_resolver.resolve(app.members.get(member_id), project.id, role="worker")
        models[name] = (route.route.provider, route.route.model)
    assert models == {"Ada Park": ("codex-cli", "gpt-6.2-sol"), "Rowan Hale": ("claude-cli", "claude-sonnet-5-5"),
                      "Milo": ("claude-cli", "claude-sonnet-5-5")}
    for role in ("planning", "deliverable_review", "conversation"):
        assert app.route_resolver.resolve(None, project.id, role=role).route.model == "claude-opus-5-5"
    for member in app.members.list():
        text = member.identity_text().lower()
        assert len(member.identity) == 5 and "cozy" not in text and "felt" not in text.split()


def test_work_that_was_not_redone_is_never_reviewed_again(studio):
    app, piece = studio.app, studio.pieces[0]
    studio.grades = [BAD]
    record = studio.start(piece)
    studio.deliver(record)
    asked = len(studio.asked)
    studio.deliver(record)  # the same bytes, filed again
    assert len(studio.asked) == asked
    assert "not redone" in app.workbench.get_piece(piece.id).result
    assert app.settings.get(f"review:{piece.id}")["failed"] == 1


def test_a_review_waits_for_the_five_hour_reset_and_then_happens_once(studio, monkeypatch):
    app, piece = studio.app, studio.pieces[0]
    full = [True]
    monkeypatch.setattr(app.usage, "five_hour_wait", lambda s: __import__("time").time() + 600
                        if full[0] and s == "claude-cli" else 0.0)
    studio.grades = [BAD]
    record = studio.start(piece)
    asked = len(studio.asked)
    artifact = studio.deliver(record)
    assert artifact.status is ArtifactStatus.PROPOSED and len(studio.asked) == asked
    assert app.usage.waiting()[piece.id]["kind"] == "review"
    full[0] = False
    app.usage.tick(__import__("time").time() + 601)
    assert app.ledger.get(artifact.id).status is ArtifactStatus.REVISION_REQUESTED
    assert app.usage.waiting() == {} and len(studio.resumed) == 1


def test_a_long_assignment_reaches_the_member_whole_and_a_longer_one_is_refused(studio):
    from verdell.workbench import DESCRIPTION_LIMIT, WorkbenchInvalid
    app, mara = studio.app, studio.members["Ada Park"]
    app.workbench.set_objective_status(studio.objective.id, "superseded")

    def install(text):
        return app.workbench.install(
            project_id=studio.project.id, title="Long", intent="i", criteria=("every rock rests on the brook bed", "the sun sits inside the arch"),
            pieces=tuple(WorkPieceDraft(key=k, title=k, description=text, owner_id=mara) for k in "ab"),
            member_ids=frozenset({mara}))
    with pytest.raises(WorkbenchInvalid, match="longer than"):
        install("x" * (DESCRIPTION_LIMIT + 1))
    text = "step " * 400 + "and drop the rocks."
    assert app.workbench.list_pieces(install(text).id)[0].description.endswith("drop the rocks.")
