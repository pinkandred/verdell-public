"""Slice 15: unattended and scheduled project work — said in words, fired by a fake clock, run by a scripted runtime.

No test waits in real time and no model is called: checks and summaries are deterministic, LAB work runs on the
scripted runtime, and provider failures are scripted Slice 12 shapes.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from verdell import attention as att
from verdell.app import VerdellApp
from verdell.unattended import timing
from verdell.unattended.service import CHECK, FAILURE_CAP, RESUME, SUMMARY, WORK

from .test_adaptive_verdell import Provider
from .test_lab_api import PROPOSAL, _git, _turns, lab  # noqa: F401
from .test_provider_resilience import STANDARD, Scripted, configure, quota, res  # noqa: F401


def at(day_offset: int, hour: int, minute: int = 0) -> float:
    """A moment relative to today, local time."""
    base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day_offset)
    return base.replace(hour=hour, minute=minute).timestamp()


@pytest.fixture()
def sched(lab):  # noqa: F811
    lab.now = [at(0, 15)]  # today, 3 PM
    lab.app.unattended.clock = lambda: lab.now[0]
    lab.unattended = lab.app.unattended
    return lab


def say(project, text):
    response = project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def tick(project, when: float):
    project.now[0] = when
    return project.unattended.tick(when)


def intents(project, states=None):
    return project.unattended.store.list(project_id=project.id, **({"states": states} if states else {}))


def needs(project):
    return [i for i in project.app.attention.open_items(project.id) if i.needs_user]


def events(project, prefix="scheduled."):
    return [e for e in project.app.history.events.list(project.id) if e.kind.startswith(prefix)]


def folder_state(folder: Path) -> str:
    return (folder / "price.py").read_text() + _git(folder, "status", "--porcelain")


def breaks(project):
    (project.folder / "price.py").write_text("def price(x):\n    return round(x)\n")


# ── time, deterministically ──────────────────────────────────────────────────
def test_times_are_read_without_a_model():
    now = datetime(2026, 9, 23, 15, 0).timestamp()  # a Wednesday afternoon
    assert datetime.fromtimestamp(timing.read("tomorrow morning", now).at) == datetime(2026, 9, 24, 8, 0)
    assert datetime.fromtimestamp(timing.read("tonight", now).at) == datetime(2026, 9, 23, 22, 0)
    friday = timing.read("every Friday", now)
    assert datetime.fromtimestamp(friday.at) == datetime(2026, 9, 25, 9, 0) and friday.every == "weekday"
    after = timing.next_after(friday.as_dict(), friday.at, datetime(2026, 9, 25, 9, 1).timestamp())
    assert datetime.fromtimestamp(after) == datetime(2026, 10, 2, 9, 0)
    assert datetime.fromtimestamp(timing.read("at 8 PM", now).at) == datetime(2026, 9, 23, 20, 0)
    with pytest.raises(timing.Ambiguous):
        timing.read("at 8", now)
    assert timing.read("run the tests", now) is None


# ── A, 1, 2, 15, 34: the overnight test is a check, fired by the clock, and changes nothing ──
def test_run_the_tests_tonight_is_one_quiet_check_that_changes_nothing(sched):
    launches = len(sched.runtime.launches)
    reply = say(sched, "Run the tests tonight and tell me if anything broke.")["said"]
    assert reply.startswith("Scheduled — tonight at 10 PM: Run the tests") and "only tell you if something breaks" \
        in reply
    (intent,) = intents(sched)
    assert (intent.action, intent.scope) == (CHECK, "read")
    assert tick(sched, at(0, 21, 59)) == []  # not yet: nothing asked, nothing run
    breaks(sched)
    before = folder_state(sched.folder)
    assert tick(sched, at(0, 22, 1)) == [intent.id]
    assert folder_state(sched.folder) == before  # check-only: not even the failure was touched
    assert len(sched.runtime.launches) == launches and sched.runtime.plans == []  # no model at all
    (item,) = needs(sched)
    assert item.detail == "Overnight tests found 1 failing: Check." and item.payload["options"] == ["fix it", "dismiss"]
    assert intents(sched) == [] and sched.unattended.store.get(intent.id).state == "done"


def test_a_passing_check_is_quiet_history_not_a_question(sched):
    say(sched, "Run the tests tonight")
    tick(sched, at(0, 22, 5))
    assert needs(sched) == []
    assert [e.summary for e in events(sched) if e.kind == "scheduled.ran"] == ["Overnight tests passed."]
    assert any(r["kind"] == "scheduled.ran" for r in sched.app.home.recently(since=0))


# ── 3, 13, 14: a repair only when the words allowed one, as an ordinary proven LAB change ──
def test_run_and_fix_simple_failures_repairs_only_what_failed_with_a_checkpointed_proven_change(sched):
    say(sched, "Run the tests and fix simple failures tonight")
    breaks(sched)
    sched.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n"))
    tick(sched, at(0, 22, 1))
    turn = _turns(sched)[-1]
    assert turn["text"].startswith("Fix what is making Check fail") and turn["mode"] == "act"
    assert turn["context"]["scheduled"]
    assert turn["state"] == "proven" and turn["checkpoint"] and turn["proof"]["results"][0]["passed"]
    (intent,) = sched.unattended.store.list(project_id=sched.id, states=None)
    assert intent.state == "done"
    # Without "fix" in the words, the same failure is only reported.
    say(sched, "Run the tests tonight")
    breaks(sched)
    launches = len(sched.runtime.launches)
    tick(sched, at(0, 22, 30))
    assert len(sched.runtime.launches) == launches


def test_a_check_cannot_become_a_change(sched):
    say(sched, "Run the tests tonight")
    (intent,) = intents(sched)
    sched.unattended._run_work(intent, sched.now[0], text="rewrite everything")
    assert _turns(sched) == [] and sched.unattended.store.get(intent.id).state == "waiting_you"


# ── 4, 5, 6, 7: persistence ──────────────────────────────────────────────────
def test_schedules_and_watches_survive_a_restart(sched):
    say(sched, "Tomorrow morning, run the tests")
    say(sched, "Every Friday, summarize what changed in this project.")
    say(sched, "When Claude is available again, continue this.")
    before = {i.id: (i.next_at, i.trigger, i.action) for i in intents(sched)}
    again = VerdellApp(sched.app.data_dir)
    after = {i.id: (i.next_at, i.trigger, i.action) for i in again.unattended.store.list(project_id=sched.id)}
    assert after == before and len(after) == 3
    morning = next(v for v in after.values() if v[2] == CHECK)
    assert datetime.fromtimestamp(morning[0]) == datetime.fromtimestamp(at(1, 8))
    friday = next(v for v in after.values() if v[2] == SUMMARY)
    assert datetime.fromtimestamp(friday[0]).weekday() == 4 and datetime.fromtimestamp(friday[0]).hour == 9


# ── B, 8, 9, 10, 18: continue when a provider recovers, from provider health ──
def test_continue_when_claude_is_back_waits_on_health_then_resumes(res, monkeypatch):  # noqa: F811
    configure(res, monkeypatch, conversation=("claude-code", "opus"))
    res.app.unattended.clock = time.time
    res.runtime.results += [quota(hours=2)]
    res.client.post(f"/v1/lab/projects/{res.id}/turns", json={"text": "use Claude only: why is price() so simple?"})
    turn = _turns(res)[-1]
    assert turn["state"] == "waiting_provider"
    reply = res.client.post(f"/v1/lab/projects/{res.id}/turns",
                            json={"text": "When Claude is available again, continue this."}).json()["said"]
    assert "waiting for Claude to recover" in reply or "when claude is available again" in reply.lower()
    (intent,) = res.app.unattended.store.list(project_id=res.id)
    assert intent.action == RESUME and intent.target["turn_id"] == turn["id"]
    launches = len(res.runtime.launches)
    res.app.unattended.tick(time.time())
    intent = res.app.unattended.store.get(intent.id)
    assert len(res.runtime.launches) == launches  # still down: nothing called, no model asked
    assert intent.waiting_on == "waiting for Claude to recover"
    assert intent.next_at >= res.app.resilience.health.state("claude-code").until - 1  # the provider's own reset
    assert [e for e in events(res) if e.kind == "scheduled.ran"] == []  # a poll is not history
    res.app.resilience.health.record_success("claude-code")  # recovered
    res.runtime.results += [None]
    res.app.unattended.tick(time.time() + 3 * 3600)
    assert len(res.runtime.launches) == launches + 1
    assert _turns(res)[-1]["state"] == "answered" and res.app.unattended.store.get(intent.id).state == "done"
    assert "scheduled.resumed" in [e.kind for e in events(res)]


def test_work_a_fallback_already_finished_is_not_resumed(res, monkeypatch):  # noqa: F811
    configure(res, monkeypatch, **STANDARD)
    res.app.unattended.clock = time.time
    res.runtime.results += [quota(), None]
    res.client.post(f"/v1/lab/projects/{res.id}/turns", json={"text": "why is price() so simple?"})
    assert _turns(res)[-1]["context"]["fallback"]["label"] == "Sol" and _turns(res)[-1]["state"] == "answered"
    res.client.post(f"/v1/lab/projects/{res.id}/turns", json={"text": "When Claude is available again, continue this."})
    res.app.resilience.health.record_success("claude-code")
    launches = len(res.runtime.launches)
    res.app.unattended.tick(time.time() + 60)
    assert len(res.runtime.launches) == launches
    (intent,) = res.app.unattended.store.list(project_id=res.id, states=None)
    assert intent.state == "done" and intent.last_result == "Already finished another way."


def test_scheduled_work_that_hits_a_dead_provider_waits_for_it(res, monkeypatch):  # noqa: F811
    configure(res, monkeypatch, conversation=("claude-code", "opus"))
    res.app.unattended.clock = time.time
    res.runtime.results += [quota(hours=1)]
    res.client.post(f"/v1/lab/projects/{res.id}/turns", json={"text": "Tonight, add a comment to price()"})
    (intent,) = res.app.unattended.store.list(project_id=res.id)
    res.app.unattended.tick(intent.next_at + 1)
    intent = res.app.unattended.store.get(intent.id)
    assert intent.state == "active" and intent.target.get("resume_turn") and "Claude" in intent.waiting_on
    assert _turns(res)[-1]["state"] == "waiting_provider"  # Slice 12 decided; the schedule waits on health


# ── D, 16, 17: a human decision stops the branch and asks once ───────────────
def test_overnight_work_stops_at_a_plan_and_continues_once_approved(sched):
    sched.runtime.plan_replies.append(PROPOSAL)
    say(sched, "Tonight, work on the checkout redesign")
    (intent,) = intents(sched)
    assert (intent.action, intent.scope) == (WORK, "change")
    tick(sched, at(0, 22, 1))
    turn = _turns(sched)[-1]
    assert turn["state"] == "proposed" and len(sched.runtime.launches) == 0  # nothing built without a decision
    # One Needs You: the plan itself (not a second item about the same decision).
    (need,) = sched.app.home.view(visit=False)["needs_you"]
    assert need["kind"] == "plan" and need["question"] == "Approve the plan: Add currency formatting?"
    assert [i for i in needs(sched) if i.payload.get("unattended")] == []
    assert sched.unattended.store.get(intent.id).state == "waiting_you"
    tick(sched, at(1, 3))
    assert sched.unattended.store.get(intent.id).state == "waiting_you"  # still his decision: nothing retried
    # Chris approves in the morning; the scheduled work follows it to the end.
    sched.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # fmt\n"))
    sched.client.post("/v1/home/answer", json={"item_id": need["id"], "response": "approve"})
    tick(sched, at(1, 8, 5))
    assert sched.unattended.store.get(intent.id).state == "done"
    assert any(e.kind == "scheduled.ran" and e.summary.startswith("Scheduled work finished") for e in events(sched))


def test_an_approval_gate_inside_scheduled_work_waits_for_chris(sched):
    say(sched, "Tonight, add a comment to price()")

    def gated(folder, record):
        sched.app.attention.raise_item(kind=att.APPROVAL, needs_user=True, project_id=sched.id,
                                       title="Run rm -rf build?", detail="rm -rf build", execution_id=record.id)
        (folder / "price.py").write_text("def price(x):\n    return x  # c\n")

    sched.runtime.edits.append(gated)
    tick(sched, at(0, 22, 1))
    (intent,) = intents(sched)
    assert intent.state == "waiting_you"


# ── 19, 20: caps ─────────────────────────────────────────────────────────────
def test_recurring_work_that_keeps_failing_pauses_and_asks(sched):
    say(sched, "Every night, add a comment to price()")
    broken = lambda f: (f / "price.py").write_text("broken\n")  # noqa: E731
    for night in range(FAILURE_CAP):
        sched.runtime.edits += [broken, broken]
        tick(sched, at(night, 22, 1) if at(night, 22, 1) > sched.now[0] else at(night + 1, 22, 1))
        _git(sched.folder, "checkout", "--", "price.py")
    (intent,) = sched.unattended.store.list(project_id=sched.id, states=None)
    assert intent.state == "paused" and intent.failures == FAILURE_CAP
    (item,) = [i for i in needs(sched) if i.payload.get("unattended")]
    assert "keeps failing" in item.detail
    launches = len(sched.runtime.launches)
    tick(sched, at(10, 22, 1))
    assert len(sched.runtime.launches) == launches  # paused: nothing more is spent


# ── 21, 22, 23: cancel, pause, archive ───────────────────────────────────────
def test_stop_pause_and_resume_in_words(sched):
    say(sched, "Every Friday, summarize what changed in this project.")
    say(sched, "Tomorrow morning, run the tests")
    listed = say(sched, "What do I have scheduled?")["said"]
    assert listed.startswith("Scheduled:") and "summarize" in listed and "run the tests" in listed.lower()
    assert say(sched, "Pause the Friday summary.")["said"].startswith("Paused:")
    summary = next(i for i in sched.unattended.store.list(project_id=sched.id) if i.action == SUMMARY)
    assert summary.state == "paused"
    assert say(sched, "Stop checking the tests.")["said"].startswith("Cancelled:")
    check = next(i for i in sched.unattended.store.list(project_id=sched.id, states=None) if i.action == CHECK)
    assert check.state == "cancelled"
    tick(sched, at(9, 9, 30))
    assert sched.unattended.store.get(summary.id).runs == 0 and sched.unattended.store.get(check.id).runs == 0
    say(sched, "Resume the Friday summary")
    assert sched.unattended.store.get(summary.id).state == "active"


def test_a_project_that_is_gone_gets_no_more_work(sched):
    say(sched, "Tomorrow morning, run the tests")
    import shutil
    shutil.rmtree(sched.folder)
    tick(sched, at(1, 8, 5))
    (intent,) = sched.unattended.store.list(project_id=sched.id, states=None)
    assert intent.state == "expired"


# ── 24, 25, 26: concurrency ──────────────────────────────────────────────────
def test_changes_wait_for_a_busy_project_while_checks_run_side_by_side(sched, monkeypatch):
    say(sched, "Tonight, add a comment to price()")
    say(sched, "Tonight, run the tests")
    say(sched, "Tonight, check whether the tests still pass")
    monkeypatch.setattr(sched.app.lab, "_running", lambda project_id: object())  # Chris is working in LAB
    tick(sched, at(0, 22, 1))
    rows = {i.action: i for i in sched.unattended.store.list(project_id=sched.id, states=None)
            if i.words.lower().startswith("tonight, add")}
    work = rows[WORK]
    assert work.state == "active" and work.waiting_on == "waiting for the project to be free"
    assert sched.app.lab.store.turns(sched.id) == []
    checks = [i for i in sched.unattended.store.list(project_id=sched.id, states=None) if i.action == CHECK]
    assert [c.state for c in checks] == ["done", "done"]  # read-only checks ran side by side


def test_two_changes_never_touch_one_project_at_once(sched):
    say(sched, "Tonight, add a comment to price()")
    say(sched, "Tonight, add a docstring to price()")
    first, second = intents(sched)
    conversation = sched.app.conversations.open(project_id=sched.id, member_id="verdell")
    held = sched.app.lab.store.add_turn(project_id=sched.id, conversation_id=conversation.id, mode="act",
                                        text="(Scheduled) add a comment", shaped_by="verdell", context={},
                                        state="working", choice={}, parent_id="")
    sched.unattended.store.update(first.id, state="running", target={"running_turn": held.id})
    tick(sched, at(0, 22, 1))
    assert sched.unattended.store.get(second.id).waiting_on == "waiting for the project to be free"
    assert _turns(sched)[-1]["id"] == held.id


# ── E, 27, 28: missed runs ───────────────────────────────────────────────────
def test_a_missed_one_time_check_runs_once_when_verdell_returns(sched):
    say(sched, "Run the tests at 2 AM")
    (intent,) = intents(sched)
    assert tick(sched, at(1, 8)) == [intent.id]  # Verdell was off at 2 AM; back at 8
    assert tick(sched, at(1, 8, 1)) == [] and tick(sched, at(2, 8)) == []
    assert len(sched.unattended.store.runs(intent_id=intent.id)) == 1


def test_a_missed_daily_check_runs_once_not_once_per_missed_day(sched):
    say(sched, "Every morning run the tests")
    (intent,) = intents(sched)
    assert tick(sched, at(6, 12)) == [intent.id]  # six days offline
    assert tick(sched, at(6, 12, 5)) == []
    intent = sched.unattended.store.get(intent.id)
    assert len(sched.unattended.store.runs(intent_id=intent.id)) == 1
    assert datetime.fromtimestamp(intent.next_at) == datetime.fromtimestamp(at(7, 8))


def test_check_until_it_passes_stops_when_it_passes(sched):
    say(sched, "Check the tests every morning until they pass")
    breaks(sched)
    tick(sched, at(1, 8, 1))
    (intent,) = intents(sched)
    assert intent.state == "active" and len(needs(sched)) == 1  # told once
    tick(sched, at(2, 8, 1))
    assert len(needs(sched)) == 1  # the same failure is not reported again
    _git(sched.folder, "checkout", "--", "price.py")
    tick(sched, at(3, 8, 1))
    assert sched.unattended.store.get(intent.id).state == "done"


# ── C, 29, 30, 40: the Friday summary, from history, once ────────────────────
def test_the_friday_summary_is_facts_from_this_project_and_never_repeated(sched):
    other = sched.app.projects.create(title="Northlight", brief="b",
                                      direction=__import__("verdell.projects", fromlist=["x"]).AestheticDirection("d"))
    sched.app.focus.set_objective(other.id, "SECRET-ELSEWHERE launch plan")
    sched.app.focus.set_objective(sched.id, "Price formatting")
    sched.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # money\n"))
    say(sched, "add a comment to price()")
    say(sched, "Every Friday, summarize what changed in this project.")
    (intent,) = intents(sched)
    tick(sched, intent.next_at + 60)
    conversation = sched.app.conversations.for_member(sched.id, "verdell")
    summary = [m.content for m in sched.app.conversations.messages(conversation.id)
               if m.role == "assistant" and m.content.startswith("**Every Friday")]
    assert len(summary) == 1 and "Objective: Price formatting" in summary[0] and "Proven:" in summary[0]
    assert "SECRET-ELSEWHERE" not in summary[0] and "Scheduled" not in summary[0].split("\n", 1)[1]
    polls = len(events(sched))
    tick(sched, sched.unattended.store.get(intent.id).next_at + 60)  # next Friday: nothing new
    assert len([m for m in sched.app.conversations.messages(conversation.id)
                if m.role == "assistant" and m.content.startswith("**Every Friday")]) == 1
    assert len(events(sched)) == polls  # nothing to say is not history either


# ── 31: Home ─────────────────────────────────────────────────────────────────
def test_home_shows_near_scheduled_work_in_motion_and_not_as_now(sched):
    # A fixed Monday: from the real calendar, "every Friday" falls inside the 24-hour window every Thursday.
    sched.now[0] = datetime(2026, 9, 21, 15, 0).timestamp()
    say(sched, "Run the tests tonight")
    say(sched, "Every Friday, summarize what changed in this project.")
    view = sched.app.home.view()
    moving = [m for m in view["in_motion"] if m.get("scheduled_id")]
    assert [m["what"] for m in moving] == ["Run the tests tonight"] and moving[0]["state"] == "tonight at 10 PM"
    assert view["now"].get("action", "") == "" or "test" not in view["now"]["action"].lower()


# ── 32, 33: while I was away ─────────────────────────────────────────────────
def test_what_did_you_do_while_i_was_away(sched):
    sched.app.settings.put("home:state", {"seen_at": at(0, 14), "visit_since": at(0, 14)})
    say(sched, "Run the tests tonight")
    say(sched, "Tomorrow morning, check the tests again")
    tick(sched, at(0, 22, 1))
    breaks(sched)
    tick(sched, at(1, 8, 1))
    reply = say(sched, "What did you do while I was away?")["said"]
    assert reply.startswith("While you were away:")
    assert "Overnight tests passed." in reply and "found 1 failing: Check" in reply and "need" in reply
    sched.client.put("/v1/interaction", json={"adhd_mode": True})
    for n in range(4):
        sched.unattended.store.add_run(intents(sched, states=("done",))[0], started=at(1, 9), outcome="passed",
                                       summary=f"Extra result {n}.")
    compact = say(sched, "What did you do while I was away?")["said"]
    assert compact.count("\n- ") <= 3


# ── 35, 36: a decision provider never schedules ──────────────────────────────────────────────
def test_explicit_timing_wins_and_a_decision_provider_is_only_a_shadow(sched):
    sched.app.decisions = Provider({"schedule_intent": {"is_for_later": "no"}})
    say(sched, "Run the tests tonight")
    assert len(intents(sched)) == 1  # the words said tonight; nothing asked the provider
    shadow = Provider({"schedule_intent": {"is_for_later": "yes"}})
    sched.app.decisions = shadow
    sched.runtime.edits.append(lambda f: "Looked.")
    say(sched, "why is price() simple, look later maybe")
    assert len(intents(sched)) == 1 and [n for n, _ in shadow.asked if n == "schedule_intent"] == ["schedule_intent"]
    sched.app.decisions = Provider(fail=True)
    say(sched, "Every Friday, summarize what changed in this project.")
    assert len(intents(sched)) == 2


def test_an_unclear_time_is_asked_once(sched):
    assert say(sched, "Run the tests at 8")["said"] == "At 8 in the morning or 8 in the evening?"
    assert intents(sched) == []


# ── 11, 12, 38, 39: fresh context; no bogus practices ────────────────────────
def test_scheduled_work_rebuilds_context_even_after_a_fresh_start(sched):
    sched.app.brain.store.add_memory(project_id=sched.id, kind="decision", text="Prices stay integers in cents")
    sched.app.brain.practices.store.add(
        project_id=sched.id, kind="method", title="Comment style for price helpers",
        body={"method": "One-line comments above the return."}, triggers=["comment"],
        evidence=[{"kind": "proof", "ref": "evd_1"}], strength={"proof_backed"}, source={"by": "proof"})
    say(sched, "Tonight, add a comment to price()")
    sched.client.post(f"/v1/lab/projects/{sched.id}/session/close")  # the old chat is gone
    sched.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # c\n"))
    tick(sched, at(0, 22, 1))
    prompt = sched.runtime.launches[-1]["prompt"]
    assert "Prices stay integers in cents" in prompt and "Comment style for price helpers" in prompt


def test_nightly_checks_do_not_become_practices(sched):
    say(sched, "Every morning run the tests")
    for day in range(1, 6):
        tick(sched, at(day, 8, 1))
    assert sched.app.brain.practices.store.list(sched.id) == [] and sched.runtime.syntheses == []


# ── 41: nothing private leaves ───────────────────────────────────────────────
def test_api_lists_and_changes_scheduled_work_without_paths(sched):
    made = sched.client.post("/v1/unattended", json={"project_id": sched.id, "text": "Run the tests tonight"})
    assert made.status_code == 200, made.text
    listed = sched.client.get("/v1/unattended", params={"project_id": sched.id})
    body = listed.json()
    (row,) = body["scheduled"]
    assert row["scope"] == "Check and report only; nothing is changed" and row["if_it_fails"] == "Tell you"
    assert str(sched.folder) not in listed.text and "/tmp/" not in listed.text
    assert sched.client.patch(f"/v1/unattended/{row['id']}", json={"action": "pause"}).json()["state"] == "paused"
    assert sched.client.patch(f"/v1/unattended/{row['id']}", json={"action": "cancel"}).json()["state"] == "cancelled"
    assert sched.client.post("/v1/unattended", json={"project_id": sched.id, "text": "run the tests"}).status_code == 409
    assert json.dumps(sched.client.put("/v1/unattended/settings", json={"enabled": False}).json()) == \
        '{"enabled": false, "continue_approved": true}'
    say(sched, "Tomorrow morning, run the tests")
    assert tick(sched, at(1, 8, 5)) == []  # unattended work switched off: nothing fires


def test_a_restart_repeats_an_interrupted_check_but_never_a_blind_change(sched):
    say(sched, "Tonight, run the tests")
    say(sched, "Tonight, add a comment to price()")
    check, work = sorted(intents(sched), key=lambda i: i.action)
    sched.unattended.store.update(check.id, state="running", lock="old-process")
    sched.unattended.store.update(work.id, state="running", lock="old-process")
    again = VerdellApp(sched.app.data_dir)
    again.unattended.recover()
    assert again.unattended.store.get(check.id).state == "active"
    assert again.unattended.store.get(work.id).state == "waiting_you"
    (item,) = [i for i in again.attention.open_items(sched.id) if i.payload.get("unattended") == work.id]
    assert "interrupted by a restart" in item.detail


# ── one truthful read of what is scheduled (Hermes cron and project intents) ──
def cron(project, title="Morning brief", project_id=None, status="active", instructions="Summarize the news."):
    """A Hermes-cron schedule record as the verdell_schedule tool makes it (no Hermes process in tests)."""
    from verdell.ids import new_id
    from verdell.schedules import Schedule
    now = time.time()
    record = project.app.schedules.store.add(Schedule(
        id=new_id("schedule"), hermes_job_id=f"job-{title}", project_id=project.id if project_id is None else project_id,
        member_id="verdell", title=title, instructions=instructions, when_text="Every day at 8 AM",
        schedule_expr="0 8 * * *", status=status, created_by="human:chris", created_at=now, updated_at=now))
    return record


@pytest.fixture()
def hermes(sched, monkeypatch):
    """Hermes answers for its own jobs, as it does when the served app is running."""
    jobs = {}

    def cron_get(job_id):
        return jobs.get(job_id, {"state": "scheduled", "next_run_at": "2030-01-01T08:00:00"})

    monkeypatch.setattr(sched.app.backend, "cron_get", cron_get)
    sched.jobs = jobs
    return sched


def listed(project, project_id=""):
    body = project.client.get("/v1/unattended", params={"project_id": project_id} if project_id else {}).json()
    return body["scheduled"]


def test_only_a_hermes_schedule_is_shown(hermes):
    record = cron(hermes)
    (row,) = listed(hermes)
    assert row["id"] == record.id and row["kind"] == "cron" and row["words"] == "Morning brief"
    assert row["controls"] == ["pause", "cancel"] and row["state"] == "active"
    assert "Morning brief" in say(hermes, "What do I have scheduled?")["said"]


def test_only_an_unattended_intent_is_shown(hermes):
    say(hermes, "Run the tests tonight")
    (row,) = listed(hermes)
    assert row["kind"] == "unattended" and row["words"] == "Run the tests tonight"


def test_both_are_shown_exactly_once_with_their_own_controls(hermes):
    record = cron(hermes)
    say(hermes, "Run the tests tonight")
    rows = listed(hermes)
    assert sorted(r["kind"] for r in rows) == ["cron", "unattended"] and len({r["id"] for r in rows}) == 2
    reply = say(hermes, "What do I have scheduled?")["said"]
    assert reply.count("Morning brief") == 1 and reply.lower().count("run the tests tonight") == 1
    # A paused Hermes job offers only what Hermes can do; finished and deleted ones are not "scheduled".
    hermes.jobs[record.hermes_job_id] = {"state": "paused"}
    assert next(r for r in listed(hermes) if r["kind"] == "cron")["controls"] == ["resume", "cancel"]
    cron(hermes, title="Old brief", status="deleted")
    hermes.jobs["job-Done brief"] = {"state": "completed"}
    cron(hermes, title="Done brief")
    assert sorted(r["words"] for r in listed(hermes)) == ["Morning brief", "Run the tests tonight"]
    assert hermes.app.schedules.store.get(record.id).status == "active"  # reading changed nothing


def test_project_filtering_covers_both(hermes):
    other = hermes.app.projects.create(title="Northlight", brief="b",
                                       direction=__import__("verdell.projects", fromlist=["x"]).AestheticDirection("d"))
    cron(hermes, title="Shop brief")
    cron(hermes, title="Northlight brief", project_id=other.id)
    say(hermes, "Run the tests tonight")
    assert sorted(r["words"] for r in listed(hermes, hermes.id)) == ["Run the tests tonight", "Shop brief"]
    assert [r["words"] for r in listed(hermes, other.id)] == ["Northlight brief"]
    assert "Northlight brief" not in say(hermes, "What do I have scheduled?")["said"]


def test_home_counts_each_once_and_in_motion_does_not_repeat_them(hermes):
    cron(hermes)
    say(hermes, "Run the tests tonight")
    view = hermes.app.home.view(visit=False)
    assert view["scheduled"] == 2
    moving = [m for m in view["in_motion"] if m.get("scheduled_id")]
    assert [m["what"] for m in moving] == ["Run the tests tonight"]  # the Hermes job is listed once, in Scheduled
    assert json.dumps(view).count("Morning brief") == 0


def test_the_schedule_list_leaks_no_paths_or_secrets(hermes):
    cron(hermes, title="Nightly export", instructions=f"Copy {hermes.folder}/out to /home/user/exports with key "
                                                      "sk-live-abcdef1234567890")
    body = hermes.client.get("/v1/unattended").text
    assert "Nightly export" in body
    for leak in (str(hermes.folder), "/home/user", "sk-live", "/tmp/"):
        assert leak not in body


# ── time words inside names and ordinary sentences are not times ─────────────
def test_overnight_means_now_and_morning_or_night_as_nouns_are_not_times():
    now = datetime(2026, 12, 3, 23, 0).timestamp()
    for words in ("Overnight, Verdell runs the work", "run the tests overnight", "Write the morning report",
                  "Rules for the night: no spend", "save shots to ~/work/nightly-log/verdell-night1/",
                  "update tonight.md", "read nightly-log.md"):
        assert timing.read(words, now) is None, words
    assert datetime.fromtimestamp(timing.read("tomorrow overnight", now).at).day == 4


def test_only_the_words_read_as_time_leave_the_task():
    from verdell.unattended import language
    now = datetime(2026, 12, 3, 15, 0).timestamp()
    asked = language.read("Tonight, build each job and save to ~/work/nightly-log/tonight/ for every shot", now)
    assert asked.work_text == "Build each job and save to ~/work/nightly-log/tonight/ for every shot"
    daily = language.read("Every morning, write the morning report into daily-notes.md", now)
    assert daily.work_text == "Write the morning report into daily-notes.md"
