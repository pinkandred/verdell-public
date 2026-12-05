"""Project Time Machine: history answered from the project's own records, and code put back safely.

Every test runs on a sandbox: a temporary git repository shaped like a small Godot game, a scripted runtime in place
of Hermes, and the real stores, checkpoints and proof. Nothing here touches a real project.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.artifacts.models import ArtifactContract
from verdell.identity import VERDELL_ID

from .test_lab_api import Runtime, _git

PLAYER = """extends CharacterBody2D

const RUN_SPEED := 180.0
const JUMP_VELOCITY := -320.0
const LANDING_SQUASH := 0.6

func _physics_process(delta):
    move_and_slide()
"""


class HistoryRuntime(Runtime):
    """The LAB test runtime, plus the one structured call the Time Machine makes: phrasing a "why"."""

    def __init__(self, app, folder):
        super().__init__(app, folder)
        self.why_replies: list = []
        self.why_calls: list[str] = []

    def complete_once(self, *, scope_key, system_prompt, message, project_id="", **kw):
        if "HISTORY EXPLANATION" in system_prompt:
            self.why_calls.append(message)
            reply = self.why_replies.pop(0) if self.why_replies else {"answer": "", "cites": []}
            return json.dumps(reply(message) if callable(reply) else reply), {"model": "gpt-5.6-luna"}
        return super().complete_once(scope_key=scope_key, system_prompt=system_prompt, message=message,
                                     project_id=project_id, **kw)


def _make_game(root: Path, name: str) -> Path:
    folder = root / "Projects" / name
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.email", "t@example.com")
    _git(folder, "config", "user.name", "T")
    (folder / "player.gd").write_text(PLAYER)
    (folder / "title.gd").write_text('const TITLE_FONT := "Pixel"\n')
    (folder / "check.sh").write_text("grep -q 'func _physics_process' player.gd\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    return folder


@pytest.fixture()
def game(tmp_path):
    folder = _make_game(tmp_path, "platformer")
    app = VerdellApp(tmp_path / "verdell")
    runtime = HistoryRuntime(app, folder)
    app.work._launch = runtime.launch
    app.runner.complete_once = runtime.complete_once
    client = TestClient(build_app(app.product))
    project_id = client.post("/v1/lab/projects", json={"folder": str(folder)}).json()["id"]
    client.put(f"/v1/lab/projects/{project_id}/proof",
               json={"proof": [{"label": "Game check", "command": "bash check.sh", "timeout": 30}]})
    return SimpleNamespace(app=app, client=client, runtime=runtime, folder=folder, id=project_id, root=tmp_path)


def act(game, text, edit):
    """A change Chris asks for, done by the scripted worker and proven by the project's own check."""
    game.runtime.edits.append(edit)
    sent = game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": text, "mode": "act"})
    assert sent.status_code == 200, sent.text
    turn = game.app.lab.store.turns(game.id)[-1]
    assert turn.state == "proven", turn.state
    return turn


def replace(old, new):
    def edit(folder):
        path = folder / "player.gd" if "SQUASH" in old or "SPEED" in old or "VELOCITY" in old else folder / "title.gd"
        path.write_text(path.read_text().replace(old, new))
        return "Done."
    return edit


def ask(game, question, **body):
    response = game.client.post(f"/v1/projects/{game.id}/history/ask", json={"question": question, **body})
    assert response.status_code == 200, response.text
    return response.json()


def history_of_player_work(game):
    run = act(game, "Tune player movement: raise the run speed", replace("RUN_SPEED := 180.0", "RUN_SPEED := 210.0"))
    landing = act(game, "Soften the landing squash because it clips the feet into the floor",
                  replace("LANDING_SQUASH := 0.6", "LANDING_SQUASH := 0.85"))
    title = act(game, "Change the title font to Alagard", replace('"Pixel"', '"Alagard"'))
    return run, landing, title


def no_paths(game, payload) -> None:
    text = json.dumps(payload)
    assert str(game.root) not in text and "/home/" not in text and "/tmp/" not in text, text[:400]


# ── 1, 23: what changed, without dumping unrelated history ───────────────────
def test_what_changed_with_x_is_a_meaningful_sequence_not_a_log(game):
    run, landing, _title = history_of_player_work(game)
    answer = ask(game, "What changed with player movement?")
    assert answer["intent"] == "changed"
    summaries = [e["summary"] for e in answer["events"]]
    # One line per piece of work, with its result: not "requested", "working", "proving", "proof recorded" separately.
    assert summaries == ["Proven: Tune player movement: raise the run speed",
                         "Proven: Soften the landing squash because it clips the feet into the floor"]
    assert all(e["steps"] >= 2 for e in answer["events"]) and "title font" not in json.dumps(answer)
    assert answer["events"][1]["files"] == ["player.gd"] and answer["events"][1]["restorable"]
    no_paths(game, answer)


def test_what_changed_yesterday_reads_the_window_from_durable_records(game):
    history_of_player_work(game)
    tomorrow = time.time() + 86400
    machine = game.app.history
    answer = machine.ask(game.id, "What changed with player movement yesterday?", now=tomorrow)
    assert answer["window"] == "yesterday" and len(answer["events"]) == 2
    nothing = machine.ask(game.id, "What changed with player movement yesterday?")
    assert nothing["events"] == [] and "Nothing" in nothing["answer"]


def test_an_unrelated_question_does_not_dump_history(game):
    history_of_player_work(game)
    answer = ask(game, "What changed with the inventory screen?")
    assert answer["events"] == [] and answer["answer"].startswith("Nothing in this project's history mentions")


# ── 2, 3, 9, 22: why, with provenance; missing reasons are said plainly ──────
def show_me_story(game):
    """How Show Me came to run off-screen, as the project's records would hold it."""
    brain = game.app.brain.store
    game.runtime.edits.append(lambda f: "Shown: the jump arc is captured.")
    game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": "show me the jump working", "mode": "show"})
    problem = brain.add_memory(project_id=game.id, kind="discovery",
                               text="Show Me opened a visible Godot window on Chris's monitor and stole focus.",
                               why="Seen during the jump Show Me", source={"by": "consolidation"})
    decision = brain.add_memory(project_id=game.id, kind="decision",
                                text="Show Me runs off-screen by default: headless Godot and a headless browser.",
                                why="A visible window interrupted Chris's work and took keyboard focus",
                                source={"by": "consolidation"})
    act(game, "Make Show Me run Godot headless, off-screen", replace("RUN_SPEED := 180.0", "RUN_SPEED := 180.0 # headless"))
    later = brain.add_memory(project_id=game.id, kind="decision",
                             text="Show Me runs off-screen by default; a game that needs a window goes to Verdell's "
                                  "own off-screen display.", why="Some games only render with a window",
                             source={"by": "consolidation"}, replaces=decision.id)
    return problem, decision, later


def test_why_connects_requirement_decision_implementation_proof_and_correction(game):
    problem, decision, later = show_me_story(game)
    answer = ask(game, "Why does Show Me run off-screen?")
    assert answer["intent"] == "why" and answer["reason_recorded"]
    assert "interrupted Chris's work" in answer["answer"] and "only render with a window" in answer["answer"]
    roles = [e["role"] for e in answer["events"]]
    for role in ("request", "problem", "knowledge", "implementation", "correction"):
        assert role in roles, roles
    assert roles.index("problem") < roles.index("knowledge")  # the visible-window problem led to the decision
    assert roles.index("request") < roles.index("implementation") < roles.index("correction")
    ids = {p["id"] for p in answer["provenance"]}
    assert {problem.id, decision.id, later.id} <= ids
    assert any(p["kind"] == "checkpoint" for p in answer["provenance"])  # the code before/after is traceable too
    # The capable model phrased it from the records it was given, citing only those.
    assert answer.get("synthesized") is None  # no reply scripted: the deterministic answer stands
    no_paths(game, answer)


def test_a_synthesized_why_is_used_only_when_it_cites_the_given_records(game):
    show_me_story(game)

    def good(message):
        cited = [line.split("]")[0].strip("[") for line in message.splitlines() if line.startswith("[pev_")][:2]
        return {"answer": "A visible window interrupted Chris, so Show Me went headless; later a window-only game "
                          "moved to Verdell's off-screen display.", "cites": cited}
    game.runtime.why_replies += [good, {"answer": "Because the GPU was slow.", "cites": ["pev_madeup"]}]
    phrased = ask(game, "Why does Show Me run off-screen?")
    assert phrased["synthesized"] and "went headless" in phrased["answer"]
    assert "Project records" in game.runtime.why_calls[0] and "PROJECT SESSION" not in game.runtime.why_calls[0]
    invented = ask(game, "Why does Show Me run off-screen?")
    assert not invented.get("synthesized") and "GPU" not in invented["answer"]


def test_when_the_reason_was_never_recorded_it_says_so(game):
    act(game, "Change the title font to Alagard", replace('"Pixel"', '"Alagard"'))
    answer = ask(game, "Why did we change the title font?")
    assert not answer["reason_recorded"]
    assert answer["answer"].startswith("The reason was not recorded.") and "Alagard" in answer["answer"]


def test_an_archived_session_supplies_a_missing_reason_without_becoming_chat_history(game):
    act(game, "Change the HUD colour to amber", replace('"Pixel"', '"Pixel" # hud amber'))
    conversation = game.app.conversations.for_member(game.id, VERDELL_ID)
    game.app.conversations.add_message(conversation.id, "user", "The teal HUD colour vanished against the night sky, "
                                       "so make the HUD colour warmer because players lost track of their health.")
    game.client.post(f"/v1/projects/{game.id}/sessions/close")  # Fresh Start: the session is archived
    answer = ask(game, "Why did we change the HUD colour?")
    assert answer["reason_recorded"] and "players lost track of their health" in answer["answer"]
    archived = [p for p in answer["provenance"] if p["kind"] == "archived_session"]
    assert len(archived) == 1 and "night sky" in archived[0]["excerpt"]
    # A cited passage, not a transcript: no message list, no session browser.
    assert "results" not in answer and "messages" not in answer and len(json.dumps(archived)) < 1200


def test_fresh_start_keeps_temporal_history(game):
    history_of_player_work(game)
    before = game.client.get(f"/v1/projects/{game.id}/history").json()["events"]
    game.client.post(f"/v1/projects/{game.id}/sessions/close")
    after = game.client.get(f"/v1/projects/{game.id}/history").json()["events"]
    assert [e["id"] for e in before] == [e["id"] for e in after if e["kind"] != "session.archived"]
    assert any(e["kind"] == "session.archived" for e in after)
    assert len(ask(game, "What changed with player movement?")["events"]) == 2


def test_how_do_you_know_shows_the_record_behind_an_event(game):
    _run, landing, _title = history_of_player_work(game)
    event = next(e for e in ask(game, "What changed with the landing squash?")["events"])
    detail = game.client.get(f"/v1/history/events/{event['id']}").json()
    assert detail["record"]["asked"].startswith("Soften the landing squash") and detail["record"]["files"] == ["player.gd"]
    kinds = {p["kind"] for p in detail["provenance"]}
    assert {"turn", "checkpoint", "execution"} <= kinds
    assert {r["which"] for r in detail["restorable"]} == {"before", "after"}
    no_paths(game, detail)


# ── 4, 5, 6: Practice Memory through time ────────────────────────────────────
V1 = {"op": "add", "practice": {
    "title": "Schema migrations as separate up and down scripts",
    "situation": "Changing the users table schema.",
    "method": "Write the up step as one migration, then the down step later as a migration of its own.",
    "why": "Each step can be reviewed on its own.", "triggers": ["schema migration", "database migration", "migration"]}}
V2 = {"op": "improve", "practice": {
    "title": "Schema migrations as one reversible change",
    "situation": "Changing the users table schema.",
    "method": "Write the up step and its exact reverse together, ordered so each undoes the other; run up, down and "
              "up again before handing it over.",
    "why": "A round trip proves both directions.",
    "avoid": [{"do_not": "write the up and down steps as separate migrations",
               "because": "the down step was written later and no longer matched what the up step did"}],
    "triggers": ["schema migration", "database migration", "migration"]}}
V3 = {"op": "improve", "practice": {
    "title": "Schema migrations as one reversible change, tried on a copy",
    "situation": "Changing the users table schema.",
    "method": "Write the up step and its exact reverse together, and run the round trip on a copy of the real "
              "database before the live one.",
    "why": "A copy holds the data the test fixtures never had.",
    "triggers": ["schema migration", "database migration", "migration"]}}


def practice_history(game):
    practices = game.app.brain.practices
    event = {"project_id": game.id, "source": "acceptance", "evidence": [{"kind": "review", "ref": "", "note": "v"}]}
    v1 = practices.apply({**event, "evidence": [{"kind": "session", "ref": "pss_1", "note": "first migrations"}],
                          "source": "consolidation"}, V1)[0]
    t1 = time.time()
    time.sleep(0.02)
    accepted = game.app.evidence.record(project_id=game.id, system="collective", kind="review",
                                        title="Email column migration", verdict="Accepted by Chris", passed=True)
    v2 = practices.apply({**event, "evidence": [{"kind": "review", "ref": accepted.id, "passed": True,
                                                 "note": "accepted"}]}, {**V2, "target": v1.id})[0]
    t2 = time.time()
    time.sleep(0.02)
    v3 = practices.apply({"project_id": game.id, "source": "user_statement",
                          "evidence": [{"kind": "user_statement", "ref": "cnv", "note": "that round trip runs cleanly now"}]},
                         {**V3, "target": v2.id})[0]
    return v1, v2, v3, t1, t2


def test_what_came_before_the_current_technique(game):
    v1, v2, v3, *_ = practice_history(game)
    answer = ask(game, "What did we do before the current schema-migration technique?")
    assert answer["intent"] == "before"
    assert [v["id"] for v in answer["versions"]] == [v1.id, v2.id, v3.id]
    assert [v["status"] for v in answer["versions"]] == ["superseded", "superseded", "active"]
    assert answer["rejected"][0]["do_not"] == "write the up and down steps as separate migrations"
    assert "no longer matched" in answer["answer"] and "separate up and down scripts" in answer["answer"]
    assert answer["versions"][1]["evidence"] == ["Accepted by Chris"]
    assert answer["versions"][2]["evidence"] == ["Chris said: “that round trip runs cleanly now”"]


def test_when_the_reversible_method_replaced_the_old_one(game):
    v1, v2, v3, *_ = practice_history(game)
    answer = ask(game, "When did the reversible schema-migration method replace the old approach?")
    assert answer["intent"] == "when"
    assert "“Schema migrations as one reversible change” became current" in answer["answer"]
    assert "replacing “Schema migrations as separate up and down scripts”" in answer["answer"]
    assert "Accepted by Chris" in answer["answer"]


def test_what_was_current_at_a_time_is_historical_not_todays(game):
    v1, v2, v3, t1, t2 = practice_history(game)
    brain = game.app.brain.store
    early = brain.add_memory(project_id=game.id, kind="decision", text="Sprites are 64 px tall.")
    time.sleep(0.02)
    t_mid = time.time()
    time.sleep(0.02)
    brain.add_memory(project_id=game.id, kind="decision", text="Sprites are 96 px tall.", replaces=early.id)
    brain.add_memory(project_id=game.id, kind="constraint", text="No column drops without a backup.")
    machine = game.app.history
    at_1 = machine.snapshot(game.id, t1)
    assert [p["id"] for p in at_1["practices"]] == [v1.id]
    assert [p["id"] for p in machine.snapshot(game.id, t2)["practices"]] == [v2.id]
    middle = machine.snapshot(game.id, t_mid)
    assert [d["text"] for d in middle["decisions"]] == ["Sprites are 64 px tall."]
    now = machine.snapshot(game.id, time.time())
    assert [p["id"] for p in now["practices"]] == [v3.id]
    assert {d["text"] for d in now["decisions"]} == {"Sprites are 96 px tall.", "No column drops without a backup."}
    # Asked in words, with a day: the end of that day, rebuilt the same way.
    tomorrow = time.time() + 86400
    said = machine.ask(game.id, "What was true yesterday?", now=tomorrow)
    assert said["intent"] == "state_at" and said["snapshot"]["practices"][0]["id"] == v3.id


def test_a_set_aside_decision_is_current_before_and_not_after(game):
    brain = game.app.brain
    memory = brain.store.add_memory(project_id=game.id, kind="decision", text="Use coyote time of 0.1 s.")
    time.sleep(0.02)
    before = time.time()
    time.sleep(0.02)
    brain.edit(memory.id, status="demoted")
    machine = game.app.history
    assert [d["id"] for d in machine.snapshot(game.id, before)["decisions"]] == [memory.id]
    assert machine.snapshot(game.id, time.time())["decisions"] == []


# ── 7, 11, 12: materials and evidence through time, permissions, boundaries ──
def capture(title):
    def run(folder, record):
        game_app = run.app
        game_app.ledger.record(
            data=b"\x89PNG\r\n\x1a\nfake" + title.encode(), kind="image", title=title, media_type="image/png",
            relations=[], provenance={"project_id": record.project_id, "member_id": VERDELL_ID,
                                      "execution_id": record.id, "hermes_session_id": record.hermes_session_id,
                                      "segment_seq": 1, "route": {}, "executed_tool": "verdell_artifact_submit",
                                      "contract": ArtifactContract(purpose="evidence")})
        return "Shown: the landing squash reads on the capture."
    return run


def shown_screenshot(game):
    history_of_player_work(game)
    edit = capture("landing squash capture")
    edit.app = game.app
    game.runtime.edits.append(edit)
    game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": "show me the landing squash", "mode": "show"})
    turn = game.app.lab.store.turns(game.id)[-1]
    assert turn.state == "shown"
    return turn, turn.evidence["artifacts"][0]["id"]


def test_a_screenshot_traces_back_to_the_work_that_produced_it(game):
    v1, v2, v3, *_ = practice_history(game)
    turn, material = shown_screenshot(game)
    answer = ask(game, "What was happening when this was created?", material_id=material)
    assert answer["intent"] == "material"
    assert answer["work"]["turn_id"] == turn.id and answer["work"]["asked"] == "show me the landing squash"
    assert answer["execution"]["id"] == turn.execution_id
    assert answer["snapshot"]["practices"][0]["id"] == v3.id
    assert answer["work"]["verdict"].startswith("Shown:") and "its verdict: Shown:" in answer["answer"]
    assert "landing squash capture" in answer["answer"] and "Verdell" in answer["answer"]
    also = game.client.get(f"/v1/materials/{material}/history").json()
    assert also["work"]["turn_id"] == turn.id
    current = ask(game, "What decisions were current when this screenshot was produced?", material_id=material)
    assert current["intent"] == "state_at" and current["snapshot"]["at"] == pytest.approx(answer["material"]["created_at"])
    no_paths(game, answer)


def test_history_never_grants_a_material_the_asker_may_not_read(game):
    _turn, material = shown_screenshot(game)
    game.app.materials.store.update(material, access={"scope": "private"})
    machine = game.app.history
    member = "mem_iris"  # any member: a private material is Chris's alone
    as_member = machine.trace(game.id, material, actor=member, system="lab")
    assert as_member.get("refused") and "landing squash capture" not in json.dumps(as_member)
    timeline = machine.timeline(game.id, actor=member, system="lab", min_weight=0)
    assert all(e["ref"]["id"] != material for e in timeline["events"])
    assert all(material not in (e.get("materials") or []) for e in timeline["events"])
    # Chris sees his own private file.
    assert not machine.trace(game.id, material).get("refused")


def test_no_history_crosses_projects(game):
    other_folder = _make_game(game.root, "other")
    other = game.client.post("/v1/lab/projects", json={"folder": str(other_folder)}).json()["id"]
    _turn, material = shown_screenshot(game)
    assert ask(game, "What changed with the landing squash?")["events"]
    elsewhere = game.client.post(f"/v1/projects/{other}/history/ask",
                                 json={"question": "What changed with the landing squash?"}).json()
    assert elsewhere["events"] == []
    refused = game.app.history.trace(other, material)
    assert refused.get("refused")
    plan = game.client.post(f"/v1/projects/{other}/history/restore",
                            json={"text": "put the code back to before the landing change"}).json()
    assert "restore" not in plan


# ── 10: one history, both systems ────────────────────────────────────────────
def test_lab_and_the_collective_read_the_same_history(game):
    game.client.post(f"/v1/projects/{game.id}/systems", json={"system": "collective"})
    history_of_player_work(game)
    artifact = game.app.ledger.record(
        data=b"\x89PNG\r\n\x1a\nsheet", kind="image", title="Hero landing sheet", media_type="image/png",
        relations=[], provenance={"project_id": game.id, "member_id": VERDELL_ID, "execution_id": "",
                                  "hermes_session_id": "", "segment_seq": 0, "route": {}, "executed_tool": "t",
                                  "contract": ArtifactContract(purpose="landing sheet")})
    game.client.post(f"/v1/product/artifacts/{artifact.id}/review", json={"decision": "accept", "note": "lands well"})
    via_api = ask(game, "What changed with the landing squash?")
    kinds = [e["kind"] for e in via_api["events"]]
    assert "work.proven" in kinds and "review.accepted" in kinds  # LAB work and a Collective judgement, one history
    before = len(game.runtime.launches)
    said = game.client.post(f"/v1/lab/projects/{game.id}/turns",
                            json={"text": "What changed with the landing squash?"}).json()
    assert len(game.runtime.launches) == before  # answered from records: no agent run
    assert [e["id"] for e in said["history"]["events"]] == [e["id"] for e in via_api["events"]]
    thread = game.client.get(f"/v1/lab/projects/{game.id}/thread").json()["messages"]
    assert thread[-1]["role"] == "assistant" and "landing squash" in thread[-1]["content"]


# ── 14–21: natural-language restore ──────────────────────────────────────────
def brain_state(game):
    view = game.app.brain.view(game.id)
    return (sorted(m["id"] for m in view["active"]), sorted(p["id"] for p in view["practices"]),
            sorted(e["id"] for e in view["canon"]))


def test_restore_before_the_landing_change_end_to_end(game):
    practice_history(game)
    game.app.brain.store.add_memory(project_id=game.id, kind="decision", text="Landing squash stays under 0.9.")
    game.app.canon.add(project_id=game.id, title="Tone", content="Warm storybook.", decided_by="human:chris")
    _run, landing, title = history_of_player_work(game)
    knowledge = brain_state(game)
    plan = game.client.post(f"/v1/projects/{game.id}/history/restore",
                            json={"text": "Put the code back to before the landing change."}).json()
    restore = plan["restore"]
    assert restore["target"]["checkpoint"] == landing.checkpoint[:10]  # the checkpoint taken just before that change
    assert {f["path"] for f in restore["files"]} == {"player.gd", "title.gd"}  # exactly what will change
    assert "LANDING_SQUASH := 0.85" in restore["diff"] and restore["proof"] == ["Game check"]
    assert "Brain, Canon, decisions and practices stay as they are" in plan["answer"]
    assert restore["at_risk"] == []
    assert "0.85" in (game.folder / "player.gd").read_text()  # nothing changed yet
    before_restore = (game.folder / "player.gd").read_text()

    done = game.client.post(f"/v1/history/restore/{restore['plan_id']}/confirm", json={}).json()
    assert "LANDING_SQUASH := 0.6" in (game.folder / "player.gd").read_text()
    assert "RUN_SPEED := 210.0" in (game.folder / "player.gd").read_text()  # the change before it stays
    assert '"Pixel"' in (game.folder / "title.gd").read_text()
    # The present adopted an old state; the past is untouched and the restore is a new event.
    assert done["event"]["kind"] == "restore.performed" and done["proof"]["passed"] is True
    events = game.client.get(f"/v1/projects/{game.id}/history").json()["events"]
    assert events[-1]["kind"] == "restore.performed"
    assert any(e["kind"] == "work.proven" and "landing squash" in e["summary"] for e in events)
    proof = [e for e in game.app.evidence.for_project(game.id) if e.source == done["event"]["id"]]
    assert proof and proof[0].passed
    assert brain_state(game) == knowledge  # Brain, Canon, practices: unchanged
    # The state before the restore was preserved, and the restore can be undone.
    undo_checkpoint = game.app.history.events.get(done["event"]["id"]).refs["undo_checkpoint"]
    assert _git(game.folder, "show", f"{undo_checkpoint}:player.gd") == before_restore
    undone = game.client.post(f"/v1/history/events/{done['event']['id']}/undo").json()
    assert undone["event"]["kind"] == "restore.undone"
    assert (game.folder / "player.gd").read_text() == before_restore
    assert game.client.post(f"/v1/history/events/{done['event']['id']}/undo").status_code == 409
    assert brain_state(game) == knowledge
    no_paths(game, [plan, done, undone])


def test_an_ambiguous_restore_asks_instead_of_guessing(game):
    act(game, "Soften the landing squash", replace("LANDING_SQUASH := 0.6", "LANDING_SQUASH := 0.7"))
    second = act(game, "Soften the landing squash more", replace("LANDING_SQUASH := 0.7", "LANDING_SQUASH := 0.8"))
    plan = game.client.post(f"/v1/projects/{game.id}/history/restore",
                            json={"text": "put the code back to before the landing squash change"}).json()
    assert "restore" not in plan and len(plan["clarify"]["options"]) == 2
    item = game.app.attention.get(plan["clarify"]["item_id"])
    assert item.needs_user and item.status == "open"
    assert "0.8" in (game.folder / "player.gd").read_text()  # nothing was guessed or changed
    picked = game.client.post(f"/v1/product/attention/{item.id}", json={"response": "the second"}).json()
    assert picked["restore"]["target"]["checkpoint"] == second.checkpoint[:10]
    assert game.app.attention.get(item.id).status != "open"


def test_restore_protects_work_no_checkpoint_has_seen(game):
    _run, landing, _title = history_of_player_work(game)
    plan = game.client.post(f"/v1/projects/{game.id}/history/restore",
                            json={"text": "put the code back to before the landing change"}).json()["restore"]
    # The folder changed after the plan was made: the plan no longer says what would happen.
    (game.folder / "player.gd").write_text((game.folder / "player.gd").read_text() + "# hand edit\n")
    stale = game.client.post(f"/v1/history/restore/{plan['plan_id']}/confirm", json={})
    assert stale.status_code == 409 and "changed since" in stale.json()["detail"]
    fresh = game.client.post(f"/v1/projects/{game.id}/history/restore",
                             json={"text": "put the code back to before the landing change"}).json()["restore"]
    assert fresh["at_risk"] == ["player.gd"] and "player.gd" in fresh["unrecorded"]
    refused = game.client.post(f"/v1/history/restore/{fresh['plan_id']}/confirm", json={})
    assert refused.status_code == 409 and "restore anyway" in refused.json()["detail"]
    assert "# hand edit" in (game.folder / "player.gd").read_text()
    done = game.client.post(f"/v1/history/restore/{fresh['plan_id']}/confirm", json={"accept_risk": True}).json()
    undo = game.app.history.events.get(done["event"]["id"]).refs["undo_checkpoint"]
    assert "# hand edit" in _git(game.folder, "show", f"{undo}:player.gd")  # kept, not lost


def test_restore_refuses_while_work_is_running(game, monkeypatch):
    history_of_player_work(game)
    plan = game.client.post(f"/v1/projects/{game.id}/history/restore",
                            json={"text": "put the code back to before the landing change"}).json()["restore"]
    monkeypatch.setattr(game.app.lab, "_running", lambda project_id: object())
    refused = game.client.post(f"/v1/history/restore/{plan['plan_id']}/confirm", json={})
    assert refused.status_code == 409 and "Work is running" in refused.json()["detail"]


def test_restore_in_words_from_the_lab_composer(game):
    _run, landing, _title = history_of_player_work(game)
    launches = len(game.runtime.launches)
    said = game.client.post(f"/v1/lab/projects/{game.id}/turns",
                            json={"text": "Put the code back to before the landing change"}).json()
    assert said["history"]["restore"]["target"]["checkpoint"] == landing.checkpoint[:10]
    assert "0.85" in (game.folder / "player.gd").read_text()
    game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": "go ahead"})
    assert "LANDING_SQUASH := 0.6" in (game.folder / "player.gd").read_text()
    assert len(game.runtime.launches) == launches  # no agent was involved
    messages = game.client.get(f"/v1/lab/projects/{game.id}/thread").json()["messages"]
    assert any("Put the code back to" in m["content"] for m in messages if m["role"] == "assistant")


def test_the_version_that_produced_a_screenshot(game):
    turn, material = shown_screenshot(game)
    act(game, "Speed up the jump", replace("JUMP_VELOCITY := -320.0", "JUMP_VELOCITY := -360.0"))
    plan = game.client.post(f"/v1/projects/{game.id}/history/restore",
                            json={"text": "restore the version that produced this screenshot",
                                  "material_id": material}).json()["restore"]
    assert plan["target"]["checkpoint"] == turn.checkpoint[:10]
    assert [f["path"] for f in plan["files"]] == ["player.gd"]


# ── 24: attention mode ───────────────────────────────────────────────────────
def test_attention_mode_gives_a_short_meaningful_summary(game):
    history_of_player_work(game)
    act(game, "Speed up the jump", replace("JUMP_VELOCITY := -320.0", "JUMP_VELOCITY := -360.0"))
    game.app.brain.store.add_memory(project_id=game.id, kind="decision", text="Jump stays under 400 px/s.")
    game.app.brain.store.add_memory(project_id=game.id, kind="discovery", text="The landing check needs one frame.")
    full = game.app.history.ask(game.id, "What happened since yesterday?", now=time.time() + 3600)
    game.app.interaction.put_global({"adhd_mode": True})
    short = game.app.history.ask(game.id, "What happened since yesterday?", now=time.time() + 3600)
    assert short["compact"] and not full["compact"]
    assert len(short["events"]) == 3 and short["more"] >= 3 and len(full["events"]) > 3
    assert all(e["weight"] == 2 for e in short["events"])  # the most important first, not the latest noise
    assert len([s for s in short["answer"].split(". ") if s]) <= 2


# ── the index itself ─────────────────────────────────────────────────────────
def test_history_is_append_only(game):
    history_of_player_work(game)
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        with game.app.db.transaction() as conn:
            conn.execute("UPDATE proj_events SET summary = 'rewritten'")
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        with game.app.db.transaction() as conn:
            conn.execute("DELETE FROM proj_events")


def test_records_older_than_the_index_are_backfilled_honestly(game):
    old = time.time() - 10 * 86400
    with game.app.db.transaction() as conn:
        conn.execute("INSERT INTO proj_brain_memory VALUES ('bmm_old', ?, 'decision', 'Use tiles of 16 px.', '', "
                     "'demoted', 0, '{}', '', ?, ?)", (game.id, old, old + 86400))
    machine = game.app.history
    events = machine.events.for_ref("memory", "bmm_old")
    assert [e.kind for e in events] == []
    machine.events.set_meta(f"backfilled:{game.id}", "")
    assert [(e.kind, e.precision) for e in machine.events.for_ref("memory", "bmm_old")] == []
    snap = machine.snapshot(game.id, old + 3600)
    assert [(e.kind, e.precision) for e in machine.events.for_ref("memory", "bmm_old")] == [
        ("memory.added", "exact"), ("memory.set_aside", "approximate")]
    assert [d["id"] for d in snap["decisions"]] == ["bmm_old"]
    assert machine.snapshot(game.id, old + 2 * 86400)["decisions"] == []
    machine.ensure_backfilled(game.id)
    assert len(machine.events.for_ref("memory", "bmm_old")) == 2  # indexing again never duplicates


# ── who said what, and what the composer hands to the Time Machine ───────────
def test_what_a_member_said_before_chris_approved(game):
    lab = game.app.lab
    conversation = game.app.conversations.open(project_id=game.id, member_id=VERDELL_ID)
    turn = lab.store.add_turn(project_id=game.id, conversation_id=conversation.id, mode="propose",
                              text="Redesign the title screen", shaped_by="you", state="planning")
    iris = lab.agents.add(turn_id=turn.id, project_id=game.id, role="designer", label="Iris",
                          choice={"member_id": "mem_iris", "name": "Iris"})
    lab.agents.update(iris.id, state="done", report="Settled direction: warm paper title, hand-lettered.\nMore.")
    lab.store.update_turn(turn.id, state="proposed", proposal={"title": "Warm paper title screen"})
    lab.store.update_turn(turn.id, state="working", mode="act")  # Chris approved
    lab.agents.update(iris.id, report="Design check: the lettering reads well.")  # after approval
    answer = ask(game, "What did Iris say before I approved this?")
    assert answer["intent"] == "said"
    assert [e["summary"] for e in answer["events"]] == ["Iris (designer): Settled direction: warm paper title, hand-lettered."]
    assert "warm paper title" in answer["answer"] and "lettering reads well" not in answer["answer"]


def test_only_unmistakable_history_questions_skip_the_agent(game):
    history_of_player_work(game)
    launches = len(game.runtime.launches)
    game.runtime.edits.append(lambda f: "The tests were never run.")
    game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": "What happened to the tests?"})
    assert len(game.runtime.launches) == launches + 1  # a question about the code: someone reads the folder
    game.client.post(f"/v1/lab/projects/{game.id}/turns", json={"text": "What happened since yesterday?"})
    assert len(game.runtime.launches) == launches + 1  # history: answered from records


def test_put_back_and_brought_back_are_history_and_their_states_are_restorable(game):
    _run, landing, _title = history_of_player_work(game)
    after_all = (game.folder / "player.gd").read_text()
    game.client.post(f"/v1/lab/turns/{landing.id}/undo")
    game.client.post(f"/v1/lab/turns/{landing.id}/redo")
    kinds = [e["kind"] for e in game.client.get(f"/v1/projects/{game.id}/history").json()["events"]]
    assert kinds[-2:] == ["change.undone", "change.redone"]
    undone = next(e for e in game.app.history.events.list(game.id) if e.kind == "change.undone")
    # "before it was put back" is exactly the folder with every change in it.
    assert _git(game.folder, "show", f"{undone.refs['undo_checkpoint']}:player.gd") == after_all
    assert "0.6" in _git(game.folder, "show", f"{undone.refs['target']}:player.gd")
