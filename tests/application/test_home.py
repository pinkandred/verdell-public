"""Slice 13: Verdell Home — what matters right now, across projects, from project facts.

Four realistic projects on real stores (scripted runtime, real git, real Time Machine): Saltmarsh (Collective,
Iris, a decision waiting), Northlight (LAB, launch work), Verdell (LAB, work running) and Lantern Moth (quiet for
weeks). No model is called to build Home.
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from verdell import attention as att
from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.collective import Capability as C
from verdell.collective import IdentityKind, ToolPolicy
from verdell.executions import ExecutionState
from verdell.home.service import worth_showing
from verdell.projects import AestheticDirection
from verdell.workbench import PIECE_BLOCKED, WorkPieceDraft

from .test_adaptive_verdell import Provider
from .test_lab_api import Runtime

WEEKS = 21 * 86400


def _git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


def _repo(folder: Path) -> Path:
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.email", "t@example.com")
    _git(folder, "config", "user.name", "T")
    (folder / "price.py").write_text("def price(x):\n    return x\n")
    (folder / "check.sh").write_text("grep -q 'return x' price.py\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    return folder


def _age(app, table: str, row_id: str, seconds: float, *columns: str) -> None:
    sets = ", ".join(f"{c} = {c} - ?" for c in columns)
    with app.db.transaction() as conn:
        conn.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*([seconds] * len(columns)), row_id))


@pytest.fixture()
def world(tmp_path):
    app = VerdellApp(tmp_path / "verdell")
    elsewhere_folder = _repo(tmp_path / "Projects" / "Northlight")
    verdell_folder = _repo(tmp_path / "Projects" / "verdell-next")
    runtime = Runtime(app, elsewhere_folder)
    client = TestClient(build_app(app.product))

    def lab_project(folder, title):
        made = client.post("/v1/lab/projects", json={"folder": str(folder), "title": title})
        assert made.status_code == 200, made.text
        project_id = made.json()["id"]
        client.put(f"/v1/lab/projects/{project_id}/proof",
                   json={"proof": [{"label": "Check", "command": "bash check.sh", "timeout": 30}]})
        return project_id

    elsewhere = lab_project(elsewhere_folder, "Northlight")
    verdell = lab_project(verdell_folder, "verdell-next")
    poly = app.projects.create(title="Saltmarsh", brief="a rhythm game", direction=AestheticDirection("brass"))
    # Lantern Moth was last worked on three weeks ago; its one idea is as old.
    real = time.time
    time.time = lambda: real() - WEEKS
    try:
        lantern = app.projects.create(title="Lantern Moth", brief="a story", direction=AestheticDirection("dusk"))
        app.brain.store.add_memory(project_id=lantern.id, kind="thread", text="Try a moth-wing shader someday")
    finally:
        time.time = real
    iris = app.members.create(name="Iris Vale", role="concept artist",
                              identity={IdentityKind.PHILOSOPHY: "Silhouette before detail."}, default_route_id="",
                              tool_policy=ToolPolicy("iris", frozenset({C.WORKSPACE_READ})))
    app.members.associate_project(poly.id, iris.id, role="concept artist")
    return SimpleNamespace(app=app, client=client, runtime=runtime, elsewhere=elsewhere, verdell=verdell,
                           poly=poly.id, lantern=lantern.id, iris=iris, folders={"Northlight": elsewhere_folder,
                                                                                  "verdell-next": verdell_folder},
                           tmp=tmp_path)


def home(world, **params):
    response = world.client.get("/v1/home", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def say(world, text):
    response = world.client.post("/v1/home/say", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def card(view, name):
    return next(c for c in view["projects"] if c["name"] == name)


def ask_iris(world, title="Approve Iris's updated character reference"):
    return world.app.attention.raise_item(kind=att.DECISION, title=title, detail="The heavy-attack pose changed.",
                                          needs_user=True, project_id=world.poly)


def run_verdell(world):
    """Work already running in the Verdell project: a LAB turn whose execution is live."""
    app = world.app
    conversation = app.conversations.open(project_id=world.verdell, member_id="verdell")
    turn = app.lab.store.add_turn(project_id=world.verdell, conversation_id=conversation.id, mode="act",
                                  text="Add provider recovery checks", shaped_by="verdell", context={},
                                  state="working", choice={}, parent_id="")
    record = app.lab._new_record(turn, world.folders["verdell-next"], title="LAB conversation")
    app.lab.store.update_turn(turn.id, execution_id=record.id)
    app.executions.set_state(record.id, ExecutionState.RUNNING)
    app.runner.live[record.id] = SimpleNamespace(record=record)
    return turn, record


def elsewhere_work(world):
    """Chris worked in Northlight: a proven change, a launch objective, and a thread that moves it."""
    world.app.focus.set_objective(world.elsewhere, "Launch preparation")
    world.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # launch copy\n"))
    world.client.post(f"/v1/lab/projects/{world.elsewhere}/turns", json={"text": "add the launch copy to price()"})
    world.app.brain.store.add_memory(project_id=world.elsewhere, kind="thread",
                                     text="Record the launch preparation demo video")


# ── 1, 9, 26: compact project state, accurate objectives, nothing invented ──
def test_home_shows_each_project_compactly_with_its_real_objective(world):
    elsewhere_work(world)
    ask_iris(world)
    view = home(world)
    assert [c["name"] for c in view["projects"]][:1] == ["Saltmarsh"]  # it needs Chris
    e = card(view, "Northlight")
    assert e["about"] == "Launch preparation" and e["objective_confirmed"] is True
    assert e["next"] == "Pick up: Record the launch preparation demo video" and e["momentum"] == "active"
    p = card(view, "Saltmarsh")
    assert p["needs_you"] == {"count": 1, "first": "Approve Iris's updated character reference"}
    assert card(view, "Lantern Moth")["momentum"] == "quiet" and card(view, "Lantern Moth")["next"] == ""
    body = json.dumps(view).lower()
    for word in ("urgent", "deadline", "overdue", "asap", "high priority", "%"):
        assert word not in body


# ── A, 2, 3, 8: Needs You beats optional work; stale threads stay quiet ─────
def test_now_is_the_waiting_approval_not_an_old_thread(world):
    ask_iris(world)
    thread = world.app.brain.store.add_memory(project_id=world.elsewhere, kind="thread", text="Tidy the README")
    _age(world.app, "proj_brain_memory", thread.id, WEEKS, "created_at", "updated_at")
    now = home(world)["now"]
    assert now["action"] == "Approve Iris's updated character reference."
    assert now["project"]["name"] == "Saltmarsh" and now["blocking"] is True and now["kind"] == "needs_you"
    assert "README" not in json.dumps(home(world, visit=False))  # the stale idea never surfaces


def test_a_blocked_objective_beats_a_stale_unrelated_thread(world):
    objective = world.app.workbench.install(
        project_id=world.poly, title="Combat animation pipeline", intent="Heavy attacks read at a glance",
        criteria=("Six heavy-attack poses exported as PNG sprites", "Chris approves the heavy-attack silhouette"), member_ids=frozenset({world.iris.id}),
        pieces=(WorkPieceDraft("pose", "Heavy-attack pose sheet", "Draw the heavy attack poses", world.iris.id),
                WorkPieceDraft("anim", "Heavy-attack animation", "Animate the approved poses", world.iris.id,
                               depends_on=("pose",))))
    piece = world.app.workbench.list_pieces(objective.id)[0]
    world.app.workbench.update_piece(piece.id, status=PIECE_BLOCKED, result="waiting on a reference")
    stale = world.app.brain.store.add_memory(project_id=world.elsewhere, kind="thread", text="Rename the CSS tokens")
    _age(world.app, "proj_brain_memory", stale.id, WEEKS, "created_at", "updated_at")
    view = home(world)
    assert view["now"]["action"] == "Unblock: Heavy-attack pose sheet."
    assert view["now"]["why"] == "It holds up Combat animation pipeline."
    assert card(view, "Saltmarsh")["about"] == "Combat animation pipeline"


def test_no_single_blocker_says_so_and_offers_the_resume_point(world):
    elsewhere_work(world)
    now = home(world)["now"]
    assert now["action"] == "" and now["none"] == "No single thing is blocking you right now."
    assert now["resume"]["project"]["name"] == "Northlight"
    assert now["resume"]["line"] == "Likely resume point: Northlight — pick up: Record the launch preparation demo video"


# ── B, 5, 7: running work is in motion, never a chore; finished work leaves ──
def test_running_work_is_in_motion_not_needs_you(world):
    turn, record = run_verdell(world)
    view = home(world)
    (moving,) = view["in_motion"]
    assert moving == {"project": {"id": world.verdell, "name": "verdell-next"}, "system": "lab",
                      "what": "Add provider recovery checks", "state": "running", "turn_id": turn.id}
    assert view["needs_you"] == [] and "continue" not in view["now"].get("action", "").lower()
    assert card(view, "verdell-next")["happening"] == "Add provider recovery checks"
    # Once it finishes it is not in motion any more.
    world.app.runner.live.pop(record.id)
    world.app.lab.store.update_turn(turn.id, state="proven")
    assert home(world, visit=False)["in_motion"] == []


# ── 6: a provider wait is Needs You only when Chris is actually needed ──────
def test_provider_waits_land_where_they_belong(world):
    app = world.app
    conversation = app.conversations.open(project_id=world.verdell, member_id="verdell")
    offer = {"from": {"label": "Claude"}, "options": [], "message": "Claude is out of usage."}
    waiting = app.lab.store.add_turn(project_id=world.verdell, conversation_id=conversation.id, mode="think",
                                     text="Why does routing retry?", shaped_by="verdell",
                                     context={"fallback_offer": offer}, state="waiting_provider", choice={},
                                     parent_id="")
    view = home(world)
    assert [m["state"] for m in view["in_motion"]] == ["waiting for Claude"] and view["needs_you"] == []
    # The same wait where Verdell asked Chris (an attention item for the turn) is his to answer.
    app.attention.raise_item(kind=att.DECISION, needs_user=True, project_id=world.verdell,
                             title="Claude is unavailable — continue with Codex?", detail="",
                             dedupe_key=f"fallback:{waiting.id}", payload={"fallback": "lab", "turn_id": waiting.id})
    view = home(world, visit=False)
    assert view["in_motion"] == [] and [n["question"] for n in view["needs_you"]] == [
        "Claude is unavailable — continue with Codex?"]


# ── 10, 31: boundaries ───────────────────────────────────────────────────────
def test_no_project_brain_leaks_and_no_paths_or_secrets_leave(world):
    world.app.brain.store.add_memory(project_id=world.poly, kind="decision", text="SECRET-POLY-DECISION brass only")
    world.app.brain.store.add_memory(project_id=world.elsewhere, kind="constraint", text="SECRET-ELSEWHERE-RULE")
    elsewhere_work(world)
    ask_iris(world)
    run_verdell(world)
    raw = world.client.get("/v1/home").text
    assert "SECRET-POLY-DECISION" not in raw and "SECRET-ELSEWHERE-RULE" not in raw  # Brain bodies stay home
    assert str(world.tmp) not in raw and "/tmp/" not in raw and "/home/" not in raw
    resumed = world.client.post("/v1/home/resume", json={"project_id": world.elsewhere}).text
    assert "SECRET-POLY" not in resumed and str(world.tmp) not in resumed


# ── 11, 18 (Part 18): Needs You answered from Home is the project's own item ─
def test_needs_you_from_home_routes_to_its_origin_and_resolves_the_same_record(world):
    item = ask_iris(world)
    (need,) = home(world)["needs_you"]
    assert need["project"] == {"id": world.poly, "name": "Saltmarsh"} and need["system"] == "collective"
    assert need["answer"] == {"via": "attention", "item_id": item.id}
    answered = world.client.post("/v1/home/answer", json={"item_id": need["id"], "response": "approve"})
    assert answered.status_code == 200 and answered.json()["project_id"] == world.poly
    assert world.app.attention.get(item.id).status != att.OPEN  # the one record, resolved
    assert home(world, visit=False)["needs_you"] == []


def test_a_waiting_lab_plan_is_needs_you_and_approving_it_starts_the_work(world):
    from .test_lab_api import PROPOSAL
    world.runtime.plan_replies.append(PROPOSAL)
    world.client.post(f"/v1/lab/projects/{world.elsewhere}/turns",
                      json={"text": "add currency formatting across the shop, plan it first"})
    (need,) = [n for n in home(world)["needs_you"] if n["kind"] == "plan"]
    assert need["question"] == "Approve the plan: Add currency formatting?" and need["system"] == "lab"
    launches = len(world.runtime.launches)
    world.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # fmt\n"))
    world.client.post("/v1/home/answer", json={"item_id": need["id"], "response": "approve"})
    assert len(world.runtime.launches) == launches + 1
    assert [n for n in home(world, visit=False)["needs_you"] if n["kind"] == "plan"] == []


# ── 12, 13, 29: Recently comes from the Time Machine, without noise or repeats ─
def test_recently_is_meaningful_time_machine_history_shown_once(world):
    real = time.time
    t0 = real() - 3600  # an hour ago: Chris worked in Northlight, then looked at Home
    time.time = lambda: real() - 2 * 3600
    try:
        elsewhere_work(world)
    finally:
        time.time = real
    first = world.app.home.view(now=t0)["recently"]
    kinds = [r["kind"] for r in first]
    assert "work.proven" in kinds and "objective.set" in kinds
    assert "work.requested" not in kinds and not any(k.startswith("needs_you") for k in kinds)
    ids = {r["id"] for r in first}
    for r in first:
        assert world.app.history.events.get(r["id"]).project_id == r["project"]["id"]  # a real history record
    # Refreshing within the same visit keeps the same list; the next visit shows only what is new.
    assert {r["id"] for r in world.app.home.view(now=t0 + 60)["recently"]} == ids
    world.app.focus.set_objective(world.poly, "Combat animation pipeline")
    later = world.app.home.view()["recently"]  # an hour later: a new visit
    assert later and not ids & {r["id"] for r in later}
    assert [r["kind"] for r in later] == ["objective.set"]


def test_internal_noise_is_not_worth_showing():
    for kind in ("work.requested", "needs_you.raised", "needs_you.resolved", "material.access", "evidence.filed",
                 "member.contributed", "proposal.ready"):
        assert not worth_showing({"kind": kind, "weight": 2})
    assert worth_showing({"kind": "provider.fallback", "weight": 1})
    assert worth_showing({"kind": "practice.captured", "weight": 1})
    assert not worth_showing({"kind": "memory.added", "weight": 1})


# ── C, 14, 15, 28: Resume after time away ────────────────────────────────────
def test_resume_after_a_day_away_is_three_short_lines(world):
    elsewhere_work(world)
    ask_iris(world)  # a decision elsewhere does not change where Chris was
    resumed = world.client.post("/v1/home/resume", json={}).json()
    assert resumed["project"]["name"] == "Northlight" and resumed["system"] == "lab"
    assert resumed["lines"] == ["You were working on Northlight: add the launch copy to price().",
                                "It worked: add the launch copy to price().",
                                "Next: Pick up: Record the launch preparation demo video."]
    assert sum(len(line) for line in resumed["lines"]) < 240
    said = say(world, "Continue what I was doing")
    assert said["kind"] == "resume" and said["project"]["name"] == "Northlight" and said["lines"] == resumed["lines"]


# ── 16, 17: attention mode ───────────────────────────────────────────────────
def test_attention_mode_keeps_one_action_and_hides_quiet_projects(world):
    for n in range(5):
        ask_iris(world, f"Decide on pose variant {n + 1}")
    elsewhere_work(world)
    plain = home(world)
    assert len(plain["needs_you"]) == 5 and plain["quiet"] == 0
    assert "Lantern Moth" in [c["name"] for c in plain["projects"]]
    world.client.put("/v1/interaction", json={"adhd_mode": True})
    focused = home(world, visit=False)
    assert focused["adhd"] is True and focused["now"]["action"]
    assert len(focused["needs_you"]) == 3 and focused["needs_you_more"] == 2
    # Quiet projects (Lantern Moth, and verdell-next with nothing done in it yet) wait behind one line.
    assert [c["name"] for c in focused["projects"]] == ["Saltmarsh", "Northlight"] and focused["quiet"] == 2
    assert len(focused["recently"]) <= 3
    assert "adhd" not in json.dumps(focused["now"]).lower()


# ── E, 18–23, 27: the universal input ────────────────────────────────────────
def test_open_a_project_by_name_needs_no_model(world):
    launches = len(world.runtime.launches)
    assert say(world, "Open Saltmarsh.") == {"kind": "open", "project": {"id": world.poly, "name": "Saltmarsh"},
                                                  "system": "collective", "reply": "Opening Saltmarsh."}
    assert say(world, "go to verdell")["project"]["id"] == world.verdell  # a distinctive first word names it
    assert len(world.runtime.launches) == launches


def test_a_history_question_goes_to_that_projects_time_machine(world):
    elsewhere_work(world)
    world.app.focus.set_objective(world.poly, "Combat animation pipeline")
    said = say(world, "What changed in Saltmarsh?")
    assert said["kind"] == "history" and said["project"]["name"] == "Saltmarsh"
    assert "Combat animation pipeline" in said["reply"] and "launch copy" not in said["reply"]


def test_continue_a_named_project_resumes_it(world):
    elsewhere_work(world)
    run_verdell(world)
    said = say(world, "Continue Verdell.")
    assert said["kind"] == "resume" and said["project"]["id"] == world.verdell
    assert said["lines"][0] == "You were working on verdell-next: add provider recovery checks."


def test_a_member_named_with_a_project_goes_to_the_collective(world, monkeypatch):
    heard = []
    monkeypatch.setattr(world.app.product, "say", lambda project_id, text, file_ids=(): heard.append(
        (project_id, text)) or {"reply": "", "pending": True})
    said = say(world, "Iris, rethink the Saltmarsh character.")
    assert said["kind"] == "work" and said["project"]["id"] == world.poly and said["system"] == "collective"
    assert heard == [(world.poly, "Iris, rethink the Saltmarsh character.")]
    # Iris works on one project only, so her name alone is enough to know where.
    said = say(world, "Iris, rethink the character silhouette")
    assert said["project"]["id"] == world.poly


def test_lab_intent_in_a_named_project_goes_to_lab(world):
    world.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # fixed\n"))
    said = say(world, "Fix the failing check in Northlight")
    assert said["kind"] == "work" and said["system"] == "lab" and said["turn_id"]
    assert world.runtime.launches[-1]["workspace"] == str(world.folders["Northlight"])


def test_ambiguous_work_asks_instead_of_guessing(world):
    shadow = Provider()
    world.app.decisions = shadow
    launches = len(world.runtime.launches)
    said = say(world, "fix the failing test")
    assert said["kind"] == "ask" and said["reply"].startswith("Which project is this for — ")
    assert {c["name"] for c in said["choices"]} <= {"Northlight", "verdell-next", "Saltmarsh", "Lantern Moth"}
    assert len(world.runtime.launches) == launches  # nothing started on a guess
    assert [name for name, _ in shadow.asked] == ["home_project"]  # asked in shadow, for calibration only
    both = say(world, "compare Northlight with Saltmarsh")
    assert both["kind"] == "ask" and {c["name"] for c in both["choices"]} == {"Northlight", "Saltmarsh"}


def test_what_should_i_work_on_answers_from_project_facts(world):
    ask_iris(world)
    elsewhere_work(world)
    launches, plans = len(world.runtime.launches), len(world.runtime.plans)
    said = say(world, "What should I work on?")
    assert said["kind"] == "next"
    assert said["reply"] == ("Next: Approve Iris's updated character reference. (Saltmarsh) It is waiting on you. "
                             "Everything else can wait.")
    assert (len(world.runtime.launches), len(world.runtime.plans)) == (launches, plans)


def test_remember_goes_to_the_named_projects_brain(world):
    said = say(world, "Remember to revisit the portal in Northlight later")
    assert said["kind"] == "remember" and said["project"]["name"] == "Northlight"
    threads = [m.text for m in world.app.brain.memories(world.elsewhere) if m.kind == "thread"]
    assert threads == ["revisit the portal later"]
    assert say(world, "Remember to revisit the portal")["kind"] == "ask"


# ── 24, 25: decision provider failure and no model on load ─────────────────────────────────
def test_home_loads_without_any_model_and_survives_a_failing_decision_provider(world, monkeypatch):
    elsewhere_work(world)
    ask_iris(world)
    world.app.decisions = Provider(fail=True)
    world.app.focus.engine = world.app.decisions

    def no_model(*a, **k):
        raise AssertionError("Home must not call a model")

    monkeypatch.setattr(world.app.runner, "complete_once", no_model)
    monkeypatch.setattr(world.app.work, "_launch", no_model)
    view = home(world)
    assert view["now"]["action"] and view["projects"] and view["recently"]
    assert say(world, "fix the failing test")["kind"] == "ask"


def test_a_named_model_and_project_go_to_lab_with_that_choice(world, monkeypatch):
    from .test_lab_api import _accounts
    _accounts(SimpleNamespace(app=world.app), monkeypatch)
    said = say(world, "Use Claude on the Verdell routing bug")
    assert said["kind"] == "work" and said["system"] == "lab" and said["project"]["id"] == world.verdell
    turn = world.app.lab.store.turn(said["turn_id"])
    assert turn.choice["asked_for"] == "claude" and turn.project_id == world.verdell
