"""Verdell's grading: what a review's prompt carries, what counts as a grade, and the starter lessons."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from verdell.app import VerdellApp
from verdell.artifacts.ledger import MARK_PRIME
from verdell.grading import METHOD, NotAGrade, parse_grade, pack
from verdell.grading.reviewer import ReviewRequest
from verdell.projects import AestheticDirection
from verdell.review import Decision

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "packs" / "example"
TASTE = (PACK / "grading.md").read_text(encoding="utf-8")
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
REFERENCES = ["style-guide.md"]


@pytest.fixture()
def studio(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    project = app.projects.create(title="Slugify", brief="a tiny Python library",
                                  direction=AestheticDirection("d", (), ()))
    pack.set_taste(app, project.id, PACK / "grading.md")
    pack.import_lessons(app, project.id, TASTE)
    folder = tmp_path / "references"
    folder.mkdir()
    for name in REFERENCES:
        (folder / name).write_bytes(PNG + name.encode())  # stand-ins, so a review carries an image of each
    pack.register_references(app, project.id, folder, TASTE)
    return app, project, tmp_path


def test_the_method_is_the_handbooks_part_a_and_the_taste_is_the_packs():
    assert "## Part A: the method" in METHOD and "A4. The revise loop" in METHOD
    assert "## Part B" not in METHOD and "## Part A" not in TASTE.replace("(Part A)", "")


def test_every_starter_lesson_becomes_one_observed_record_ranked_as_a_note(studio):
    app, project, _ = studio
    items = pack.lessons(TASTE)
    part_c = TASTE.split("## Part C: starter lessons", 1)[1].split("\n## ", 1)[0]
    assert len(items) == sum(1 for line in part_c.splitlines() if line.startswith("- **")) and len(items) == 5
    records = app.db.read("SELECT id FROM proj_practices WHERE project_id = ?", (project.id,))
    assert len(records) == len(items)
    for row in records:
        practice = app.brain.practices.store.get(row["id"])
        assert practice.strength == ("observed",) and practice.source["provenance"] == pack.PROVENANCE
    assert pack.import_lessons(app, project.id, TASTE) == 0


def test_the_locked_references_are_prime_artifacts_and_missing_ones_are_named(studio, tmp_path):
    app, project, _ = studio
    titles = [a.title for a in app.ledger.marked(project.id, MARK_PRIME)]
    assert len(titles) == len(REFERENCES) and any("style-guide.md" in t for t in titles)
    empty = tmp_path / "nothing"
    empty.mkdir()
    result = pack.register_references(app, project.id, empty, TASTE)
    assert result["found"] == [] and sorted(result["missing"]) == sorted(REFERENCES)


def test_a_review_prompt_carries_method_taste_lessons_canon_references_and_the_work(studio):
    app, project, tmp_path = studio
    app.canon.add(project_id=project.id, title="Hyphens", content="A slug never holds two hyphens in a row.",
                  category="Rules")
    shot = tmp_path / "shot.png"
    shot.write_bytes(PNG)
    prompt = app.grading.assemble(ReviewRequest(
        project_id=project.id, task="Write slugify() and its unit tests",
        criteria=("Every Canon rule has its own test",), member_report="I think this is an A.",
        evidence="Milo: the empty-string test is missing.", images=(("the test run", str(shot)),)))
    assert "## Part A: the method" in prompt.system                                   # the method
    assert "## Part B: Slugify taste" in prompt.system                                # the project's taste
    assert "Correct before clever." in prompt.system
    assert "LESSONS FROM PAST WORK" in prompt.system and "test the empty string" in prompt.system
    assert "A slug never holds two hyphens in a row." in prompt.system                # Canon
    assert "Prime reference Style guide: style-guide.md" in prompt.message            # Prime references
    assert prompt.images[0] == str(shot)                                               # the work comes first
    assert all(Path(p).is_file() for p in prompt.images)
    assert "a claim, not proof" in prompt.message and "Milo: the empty-string test is missing." in prompt.message


def test_a_review_runs_with_no_tools_and_reads_the_grade_back(studio, monkeypatch):
    app, project, _ = studio
    asked = []
    answer = {"letter": "B", "why": "good bones", "holds_back": ["no test for an accented letter"],
              "fixes": [{"fix": "add the test", "because": "a Canon rule is unproven", "evidence": "the pytest output"}]}

    def complete(**kw):
        asked.append(kw)
        return ("not a grade" if len(asked) == 1 else "Here:\n" + json.dumps(answer)), {"model": "claude-opus-5-5"}

    monkeypatch.setattr(app.runner, "complete_once", complete)
    grade, route = app.grading.grade(ReviewRequest(project_id=project.id, task="Write slugify() and its unit tests"))
    assert grade.letter == "B" and grade.decision is Decision.REVISE and route["model"] == "claude-opus-5-5"
    assert asked[0]["role"] == "deliverable_review" and not asked[0]["policy"].capabilities
    assert "was not a grade" in asked[1]["message"]


@pytest.mark.parametrize("broken", [
    {"why": "w", "holds_back": ["x"]},
    {"letter": "B", "holds_back": ["x"]},
    {"letter": "B", "why": "w"},
    {"letter": "B", "why": "w", "holds_back": ["x"], "fixes": []},
    {"letter": "B", "why": "w", "holds_back": ["x"], "fixes": [{"fix": "do it"}]},
])
def test_an_incomplete_grade_is_refused(broken):
    with pytest.raises(NotAGrade):
        parse_grade(json.dumps(broken))


def test_letters_decide_and_fixes_stop_at_five():
    fixes = [{"fix": f"f{n}", "evidence": "e"} for n in range(7)]
    for letter, decision in (("A+", Decision.APPROVE), ("A-", Decision.APPROVE), ("B+", Decision.REVISE),
                             ("C", Decision.REVISE), ("D", Decision.REJECT), ("F", Decision.REJECT)):
        grade = parse_grade(json.dumps({"letter": letter, "why": "w", "holds_back": ["x"], "fixes": fixes}))
        assert grade.decision is decision and len(grade.fixes) == 5


@pytest.mark.skipif(not all((PACK / "references" / n).is_file() for n in REFERENCES),
                    reason="the example pack's reference files are missing")
def test_the_real_locked_references_register(studio):
    app, project, _ = studio
    result = pack.register_references(app, project.id, PACK / "references", TASTE)
    assert result["missing"] == []
