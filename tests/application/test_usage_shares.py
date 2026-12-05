"""Subscription shares: charged per job, member and week; an overspend pauses cleanly with one question."""

from __future__ import annotations

import json
import time

import pytest

from verdell import attention as att
from verdell.app import VerdellApp
from verdell.autonomy import GUIDED
from verdell.collective import IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection
from verdell.usage import codex_meter, parse_agy
from verdell.workbench import PIECE_BLOCKED, PIECE_NEEDS_YOU, PIECE_QUEUED, WorkPieceDraft

WEEK = time.time() + 5 * 86400


@pytest.fixture()
def job(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_CLI_CODEX", "/bin/true")
    app = VerdellApp(tmp_path / "verdell")
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", (), ()))
    route = app.routes.upsert_labeled(label="codex:x", provider="codex-cli", model="x", api_mode="cli",
                                      account="codex-cli")
    member = app.members.create(name="Mara", role="builder", identity={IdentityKind.DIRECTIVES: "build"},
                                default_route_id=route.id, tool_policy=ToolPolicy("p", frozenset()))
    app.members.associate_project(project.id, member.id, role="builder")
    app.product_settings.put_project_autonomy(project.id, GUIDED)
    objective = app.workbench.install(
        project_id=project.id, title="Job", intent="build", criteria=("each piece registers the file it was asked for", "no piece goes past its usage share"), member_ids=frozenset({member.id}),
        pieces=tuple(WorkPieceDraft(key=k, title=f"Piece {k}", description="d", owner_id=member.id,
                                    artifact_expectation="a file") for k in "ab"))
    launched = []
    monkeypatch.setattr(app.work, "_launch", lambda record, **kw: launched.append(record.id))
    pieces = app.workbench.list_pieces(objective.id)
    return app, project, member, objective, pieces, launched


def spend(app, record_id, used, tokens=1000):
    app.usage.record(record_id, {"provider": "codex-cli", "total_tokens": tokens,
                                 "meter": {"used": used, "resets_at": WEEK, "as_of": time.time()}})


def test_usage_is_charged_to_the_job_the_member_and_the_week(job):
    app, project, member, objective, pieces, _ = job
    record = app.work.run_piece(pieces[0].id)
    spend(app, record.id, 3.0)
    spend(app, record.id, 7.0)
    row = app.usage.job(objective.id)["codex-cli"]
    assert row["points"] == 4.0 and row["tokens"] == 2000 and row["members"][member.id]["runs"] == 2
    codex = next(r for r in app.usage.overview(refresh=False)["subscriptions"] if r["subscription"] == "codex-cli")
    assert codex["left_percent"] == 93.0 and codex["verdell_percent"] == 4.0
    assert codex["members"] == [{"name": "Mara", "percent": 4.0, "tokens": 2000}]


def test_a_planted_overspend_pauses_the_job_once_and_continue_gives_one_more_share(job):
    app, project, member, objective, pieces, launched = job
    record = app.work.run_piece(pieces[0].id)
    spend(app, record.id, 1.0)
    spend(app, record.id, 16.0)  # 15 points on a 10 point share
    for _ in range(2):
        with pytest.raises(Exception, match="its share is 10%"):
            app.work.run_piece(pieces[1].id)
    assert len(launched) == 1 and app.workbench.get_piece(pieces[1].id).status == PIECE_NEEDS_YOU
    (item,) = [i for i in app.attention.open_items(project.id) if i.payload.get("share")]
    assert item.kind == att.DECISION and "15%" in item.detail
    app.work.respond(item.id, "continue")
    assert len(launched) == 2
    assert not [i for i in app.attention.open_items(project.id) if i.payload.get("share")]


def test_stop_leaves_the_job_stopped_and_the_weekly_share_holds_too(job):
    app, project, member, objective, pieces, launched = job
    app.usage.set_caps(job=100, week=5)
    record = app.work.run_piece(pieces[0].id)
    spend(app, record.id, 1.0)
    spend(app, record.id, 9.0)
    with pytest.raises(Exception, match="share is 5%"):
        app.work.run_piece(pieces[1].id)
    (item,) = [i for i in app.attention.open_items(project.id) if i.payload.get("share")]
    app.work.respond(item.id, "stop")
    assert len(launched) == 1 and app.workbench.get_piece(pieces[1].id).status == PIECE_BLOCKED


def test_a_review_run_counts_against_the_job_it_reviews(job):
    app, _, _, objective, _, _ = job
    app.usage.for_job("grade-x", objective.id)
    record = app.executions.create(project_id="eval:grade-x", member_id="verdell", objective_id="", handoff_id="",
                                   tool_policy=ToolPolicy("r", frozenset()).as_dict(), workspace="/tmp",
                                   kind="structured")
    spend(app, record.id, 2.0, tokens=500)
    assert app.usage.job(objective.id)["codex-cli"]["tokens"] == 500


def test_the_three_programs_meters_are_read(tmp_path):
    sessions = tmp_path / "2026" / "12" / "02"
    sessions.mkdir(parents=True)
    limit = {"primary": {"used_percent": 9}, "secondary": {"used_percent": 4.0, "resets_at": WEEK}}
    later = {**limit, "secondary": {"used_percent": 6.0, "resets_at": WEEK}}
    (sessions / "rollout-abc123.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": limit}}) + "\n" + json.dumps({"payload": {"rate_limits": later}}) + "\n")
    found = codex_meter("abc123", root=tmp_path)
    assert found["used"] == 6.0 and found["first"] == 4.0
    agy = parse_agy("Gemini Models\tWeekly Limit Remaining\t91%\t2026-12-08T07:20:43Z\n"
                    "Claude and GPT models\tWeekly Limit Remaining\t100%\t1970-01-01T00:00:00Z\n")
    assert agy["used"] == 9 and agy["resets_at"] > 0
    from verdell.usage import claude_meter
    assert claude_meter({"rate_limit_info": {"unifiedWindows": {"seven_day": {"utilization": 0.06,
                                                                              "resetsAt": WEEK}}}})["used"] == 6.0


# ── the five-hour window ─────────────────────────────────────────────────────
def five(app, used, resets_in=3600.0):
    app.settings.put("usage:meter:codex-cli", {"used": 5.0, "resets_at": WEEK, "as_of": time.time(),
                                               "five": {"used": used, "resets_at": time.time() + resets_in}})


@pytest.fixture()
def quiet_meters(monkeypatch):
    """No real meter on this machine is read; deferred work runs at once."""
    monkeypatch.setattr("verdell.usage.codex_meter", lambda *a, **k: {})


def test_a_nearly_full_five_hour_window_waits_without_asking_and_goes_on_after_the_reset(job, quiet_meters,
                                                                                        monkeypatch):
    app, project, _, objective, pieces, launched = job
    monkeypatch.setattr(app.work, "_defer", lambda fn, delay=0.0: fn())
    five(app, 93.0)
    for _ in range(2):
        with pytest.raises(Exception, match="five-hour limit"):
            app.work.run_piece(pieces[0].id)
    assert not launched and app.workbench.get_piece(pieces[0].id).status == PIECE_QUEUED
    assert not [i for i in app.attention.open_items(project.id) if i.payload.get("share")]
    assert app.usage.tick() == [] and not launched
    five(app, 93.0, resets_in=-1)  # the window has reset
    assert app.usage.tick(time.time() + 3601) == [pieces[0].id]
    assert len(launched) == 1 and app.usage.waiting() == {}


def test_a_send_back_that_waits_is_resumed_with_its_fix_list_not_started_over(job, quiet_meters, monkeypatch):
    app, _, _, _, pieces, launched = job
    resumed = []
    monkeypatch.setattr(app.work, "_defer", lambda fn, delay=0.0: fn())
    monkeypatch.setattr(app.work, "resume", lambda *a, **k: resumed.append(a[:2]))
    record = app.work.run_piece(pieces[0].id)
    five(app, 95.0)
    piece = app.workbench.get_piece(pieces[0].id)
    assert app.usage.pause(piece, ("codex-cli",), "resume", record.id, "Fix these.")
    with pytest.raises(Exception):
        app.work.run_piece(pieces[0].id)
    assert app.usage.waiting()[pieces[0].id]["kind"] == "resume"
    app.work.recover()
    assert app.workbench.get_piece(pieces[0].id).status == "active"
    five(app, 0.0, resets_in=-1)
    app.usage.tick(time.time() + 3601)
    assert resumed == [(record.id, "Fix these.")] and len(launched) == 1


def test_the_five_hour_meters_are_read(tmp_path):
    limit = {"primary": {"used_percent": 91, "resets_at": WEEK}, "secondary": {"used_percent": 4, "resets_at": WEEK}}
    (tmp_path / "rollout-a.jsonl").write_text(json.dumps({"rate_limits": limit}) + "\n")
    assert codex_meter(root=tmp_path)["five"] == {"used": 91.0, "resets_at": WEEK}
    agy = parse_agy("Gemini Models\tWeekly Limit Remaining\t90%\t2026-12-08T07:20:43Z\n"
                    "Gemini Models\tFive Hour Limit Remaining\t4%\t2026-12-03T13:10:48Z\n")
    assert agy["used"] == 10 and agy["five"]["used"] == 96
    from verdell.usage import claude_meter
    seen = claude_meter({"rate_limit_info": {"unifiedWindows": {
        "seven_day": {"utilization": 0.06, "resetsAt": WEEK}, "five_hour": {"utilization": 0.97, "resetsAt": WEEK}}}})
    assert seen["five"]["used"] == 97.0
