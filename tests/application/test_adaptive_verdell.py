"""Slice 10: Verdell's style and attention mode, and the fast decision layer that steers routing, context and focus.

Everything here runs on scripted runtimes and a fake decision provider: no model is called. What these prove is the
plumbing and the rules; real routing quality is measured over time by the route outcome rows these tests also check.
"""

from __future__ import annotations

import json
import time

from verdell.attention import DECISION
from verdell.collective import Capability as C
from verdell.executions import Author
from verdell.interaction import ATTENTION_BLOCK, DEFAULTS
from verdell.steering import plan as steer
from verdell.steering.engine import DEFER, NO, YES, NullDecisions, Verdict

from .test_agent_room import room  # noqa: F401
from .test_lab_api import PROPOSAL, _turns, lab  # noqa: F401
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

STYLE = "HOW TO TALK WITH CHRIS"


class Provider:
    """A scripted decision provider: answers every question of a named judgment, and records what it was asked."""

    def __init__(self, answers: dict[str, dict[str, str]] | None = None, *, acting: bool = True, fail: bool = False):
        self.answers, self.acting, self.fail = answers or {}, acting, fail
        self.asked: list[tuple[str, dict]] = []
        self.labels: list = []
        self.recorded: list = []

    def judge(self, name, state, *, origin, project_id="", subject="", authority=None, questions=None):
        self.asked.append((name, state))
        if self.fail:
            raise RuntimeError("provider down")
        answers = self.answers.get(name)
        if answers is None:
            return Verdict(name)
        return Verdict(name, answers, self.acting, "provider" if self.acting else "shadow", f"ref-{len(self.asked)}")

    def label(self, verdict, key, value, source):
        self.labels.append((verdict.name, key, value, source))

    def record(self, verdict, key, *, acted, acted_by, authority=None):
        self.recorded.append((verdict.name, key, acted, acted_by, authority))


def send(project, text, **body):
    return project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text, **body})


def style(project, **values):
    response = project.client.put("/v1/interaction", json=values)
    assert response.status_code == 200, response.text
    return response.json()


def edit(text):
    return lambda f: (f / "price.py").write_text(text)


# ── 1–4: personality ─────────────────────────────────────────────────────────
def test_style_changes_how_verdell_talks_and_nothing_about_proof_permission_or_facts(lab):
    lab.runtime.edits.append(edit("def price(x):\n    return x  # a\n"))
    send(lab, "rename x to cents in price()")
    plain = lab.runtime.launches[-1]
    style(lab, preset="straight_talker", instruction="Push back when my idea is weak.")
    lab.runtime.edits.append(edit("def price(x):\n    return x  # b\n"))
    send(lab, "rename x to amount in price()")
    styled = lab.runtime.launches[-1]
    assert STYLE not in plain["prompt"] and STYLE in styled["prompt"]
    assert "Challenge weak ideas" in styled["prompt"] and "Push back when my idea is weak." in styled["prompt"]
    assert "never changes facts, proof, permissions, safety" in styled["prompt"]
    # Same grant, same proof, same verdict.
    assert plain["grant"] == styled["grant"]
    assert "How this project proves work is done: Check: `bash check.sh`" in styled["prompt"]
    assert [t["state"] for t in _turns(lab)[-2:]] == ["proven", "proven"]


def test_collective_members_keep_their_own_voice(crew):
    style(crew, preset="warm_playful", instruction="Call me captain.")
    crew.runtime.edits.append(lambda f: "The silhouette needs a heavier base.")
    send(crew, "Iris, look at this character direction.")
    iris = crew.runtime.launches[-1]
    turn = _turns(crew)[-1]
    assert turn["context"]["specialist"]["name"] == "Iris Vale"
    assert STYLE not in iris["prompt"] and "captain" not in iris["prompt"]
    assert "Silhouette before detail." in iris["prompt"]


def test_the_global_style_applies_to_every_project_and_an_override_inherits_the_rest(lab):
    style(lab, length="concise", tone="playful", adhd_mode=False)
    second = lab.client.post("/v1/lab/projects", json={"folder": str(lab.folder.parent)})
    projects = [lab.id] + ([second.json()["id"]] if second.status_code == 200 else [])
    for project_id in projects:
        effective = lab.client.get(f"/v1/projects/{project_id}/interaction").json()["effective"]
        assert effective["length"] == "concise" and effective["tone"] == "playful"
    # A work project is more restrained; everything it does not say comes from the global profile.
    view = lab.client.put(f"/v1/projects/{lab.id}/interaction", json={"tone": "restrained", "length": "concise"}).json()
    assert view["override"] == {"tone": "restrained"}  # "concise" equals the global value: not duplicated
    assert view["effective"]["tone"] == "restrained" and view["effective"]["length"] == "concise"
    style(lab, length="detailed")
    assert lab.client.get(f"/v1/projects/{lab.id}/interaction").json()["effective"]["length"] == "detailed"
    cleared = lab.client.put(f"/v1/projects/{lab.id}/interaction", json={"clear": ["tone"]}).json()
    assert cleared["override"] == {} and cleared["effective"]["tone"] == "playful"
    assert lab.client.put("/v1/interaction", json={"tone": "loud"}).status_code == 422


def test_defaults_add_nothing_to_a_prompt(lab):
    assert lab.app.interaction.effective(lab.id).values == DEFAULTS
    assert lab.app.interaction.effective(lab.id).style_block() == ""


# ── 5–7: attention mode ──────────────────────────────────────────────────────
def _needs_you(project, title="Approve the new character reference"):
    return project.app.attention.raise_item(kind=DECISION, title=title, detail="d", needs_user=True,
                                           project_id=project.id)


def test_attention_mode_answers_what_next_with_one_action_and_no_model_call(lab):
    style(lab, adhd_mode=True)
    _needs_you(lab)
    memories = lab.app.brain.store
    memories.add_memory(project_id=lab.id, kind="thread", text="Tidy the README headings")
    memories.add_memory(project_id=lab.id, kind="thread", text="Try a darker palette for the shop")
    launches = len(lab.runtime.launches)
    said = send(lab, "Okay what next?").json()["said"]
    assert said == ("Next: Approve the new character reference. It is waiting on you. Everything else can wait.")
    assert len(lab.runtime.launches) == launches and lab.runtime.plans == []
    messages = lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["messages"]
    assert [m["role"] for m in messages[-2:]] == ["user", "assistant"]
    # Without attention mode the same words go to Verdell as usual.
    style(lab, adhd_mode=False)
    lab.runtime.edits.append(lambda f: "Here is where things stand.")
    assert "said" not in send(lab, "Okay what next?").json()
    assert len(lab.runtime.launches) == launches + 1


def test_attention_mode_shapes_verdells_prompt_and_shows_the_objective(lab):
    style(lab, adhd_mode=True)
    assert send(lab, "make fixing the Pulse markdown rendering the current objective").json()["said"] == \
        "Current objective: fixing the Pulse markdown rendering."
    lab.runtime.edits.append(lambda f: "Looked.")
    send(lab, "why is price() so simple?")
    prompt = lab.runtime.launches[-1]["prompt"]
    assert ATTENTION_BLOCK in prompt and "Current objective: fixing the Pulse markdown rendering" in prompt
    pulse = lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()
    assert pulse["focus"]["objective"] == {"text": "fixing the Pulse markdown rendering", "confirmed": True,
                                           "source": "you"}
    assert send(lab, "forget that objective").json()["said"].startswith("Forgotten")
    assert lab.app.focus.objective(lab.id) is None or not lab.app.focus.objective(lab.id)["confirmed"]


def test_an_inferred_objective_is_offered_never_claimed(lab):
    lab.runtime.plan_replies.append({**PROPOSAL, "title": "Pulse markdown rendering"})
    send(lab, "Render markdown in the Pulse state properly across the whole view")
    objective = lab.app.focus.objective(lab.id)
    assert objective == {"text": "Pulse markdown rendering", "confirmed": False, "source": "inferred"}
    style(lab, adhd_mode=True)
    lab.runtime.edits.append(lambda f: "Looked.")
    send(lab, "why is price() so simple?", mode="think")
    assert "Likely objective (not confirmed by Chris" in lab.runtime.launches[-1]["prompt"]


def test_coming_back_after_a_break_says_where_chris_was_in_one_line(lab):
    style(lab, adhd_mode=True)
    lab.runtime.edits.append(edit("def price(x):\n    return 0\n"))  # breaks check.sh
    lab.runtime.edits.append(edit("def price(x):\n    return 1\n"))  # the repair also fails
    lab.runtime.edits.append(edit("def price(x):\n    return 2\n"))
    send(lab, "fix the populated LAB state display in price()")
    assert _turns(lab)[-1]["state"] == "unproven"
    assert lab.app.focus.recovery(lab.id) is None  # he never left
    two_hours_ago = time.time() - 7200
    _age(lab, two_hours_ago)
    reply = send(lab, "where was I?").json()["said"]
    first, rest = reply.split("\n\n")
    assert first == "Last time: fix the populated LAB state display in price()."
    assert rest.startswith("Next: Fix what is making Check fail.")


def _age(project, when):
    with project.app.db.transaction() as conn:
        conn.execute("UPDATE proj_lab_turns SET updated_at = ?, created_at = ?", (when, when))
        conn.execute("UPDATE app_messages SET created_at = ?", (when,))


def test_attention_mode_does_not_keep_raising_old_unrelated_work(lab):
    style(lab, adhd_mode=True)
    store = lab.app.brain.store
    old = store.add_memory(project_id=lab.id, kind="thread", text="Rename the legacy billing export helpers")
    fresh = store.add_memory(project_id=lab.id, kind="thread", text="Wire the cents formatting into the receipt view")
    month_ago = time.time() - 30 * 86400
    with lab.app.db.transaction() as conn:
        conn.execute("UPDATE proj_brain_memory SET updated_at = ? WHERE id = ?", (month_ago, old.id))
    lab.app.focus.set_objective(lab.id, "cents formatting in the receipt view")
    first = lab.app.focus.now(lab.id, speaking=True)
    assert first["next"]["key"] == f"thread:{fresh.id}"
    assert not any("legacy billing" in later for later in first["later"])  # stale and unrelated: never raised
    # Raised once; it is not raised again the same day unless it is the thing that blocks work.
    another = store.add_memory(project_id=lab.id, kind="thread", text="Check the shop header copy")
    second = lab.app.focus.now(lab.id, speaking=True)
    assert second["next"]["key"] == f"thread:{fresh.id}"  # still the top item: blocking work is never hidden
    third = lab.app.focus.now(lab.id, speaking=True)
    assert "Pick up: Check the shop header copy" not in third["later"]
    assert another.id


# ── 8–11, 15: routing, escalation, teams ─────────────────────────────────────
def test_a_simple_change_runs_on_the_fast_route_alone_with_focused_context(room):
    room.app.brain.add(room.id, text="Prices are integer cents.")
    room.runtime.edits.append(lambda f: "Earlier words.")
    send(room, "why is price() so simple?")
    room.runtime.edits.append(edit("def price(x):\n    return x  # Settings\n"))
    send(room, "Change the settings tooltip from Options to Settings")
    launch, turn = room.runtime.launches[-1], _turns(room)[-1]
    assert launch["role"] == "worker" and launch["route_id"] == ""
    assert turn["agents"] == [] and room.runtime.plans == [] and turn["state"] == "proven"
    plan = turn["context"]["route_plan"]
    assert plan["tier"] == "light" and plan["by"] == "rule" and plan["label"] == "Automatic · fast"
    assert plan["reason"] == "Small, specific change; low risk"
    # Focused: the constraint stays, the chatter does not.
    assert "Prices are integer cents." in launch["prompt"] and "This session so far" not in launch["prompt"]
    row = room.app.route_outcomes.get(turn["id"])
    assert row["tier"] == "light" and row["proof"] == "passed" and row["decided_by"] == "rule"


def test_an_architectural_question_plans_first_and_is_never_sent_to_the_fast_route(room):
    room.runtime.plan_replies.append({**PROPOSAL, "title": "Contradiction handling", "size": "large"})
    send(room, "Rethink how project memory should handle contradictory decisions.")
    turn = _turns(room)[-1]
    assert turn["mode"] == "propose" and room.runtime.plans  # Plan First
    room.runtime.edits.append(edit("def price(x):\n    return x  # memory\n"))
    room.client.post(f"/v1/lab/turns/{turn['id']}/approve")
    plan = _turns(room)[-1]["context"]["route_plan"]
    assert plan["tier"] == "standard" and "no deeper route is configured" in plan["reason"]
    assert room.runtime.launches[-1]["role"] == "conversation"
    deep = steer.plan_turn(text="Rethink how project memory should handle contradictory decisions.", mode="propose",
                           deep_available=True)
    assert deep.tier == "deep" and deep.role == "reasoning" and deep.by == "rule"


def test_chris_naming_a_model_wins_over_every_rule_and_the_fast_layer(room):
    room.app.decisions = Provider({"task_tier": {"is_trivial_change": YES, "is_high_risk": NO}})
    room.runtime.edits.append(edit("def price(x):\n    return x  # claude\n"))
    send(room, "Rename x to cents in price(), use Claude for this")
    launch, turn = room.runtime.launches[-1], _turns(room)[-1]
    assert room.app.routes.get(launch["route_id"]).model == "opus" and launch["role"] == ""
    plan = turn["context"]["route_plan"]
    assert plan["tier"] == "chosen" and plan["by"] == "you" and plan["label"] == "Your choice"
    assert not [a for a in room.app.decisions.asked if a[0] == "task_tier"]  # not even asked
    assert room.app.route_outcomes.get(turn["id"])["overridden"] == 1


def test_a_fast_route_that_fails_its_proof_escalates_instead_of_retrying_cheaply(room):
    room.runtime.edits += [edit("def price(x):\n    return 0\n"), edit("def price(x):\n    return x  # cents\n")]
    send(room, "rename the price() argument to cents")
    first, repair = room.runtime.launches[-2:]
    assert first["role"] == "worker" and repair["resume"] and repair["role"] == "conversation"
    turn = _turns(room)[-1]
    assert turn["state"] == "proven"
    plan = turn["context"]["route_plan"]
    assert plan["escalated"] and plan["reason"] == "Proof failed on the fast route, so a stronger model repairs it"
    row = room.app.route_outcomes.get(turn["id"])
    assert row["tier"] == "light" and row["escalated"] == 1 and row["repairs"] == 1 and row["proof"] == "passed"


def test_this_projects_history_can_start_small_work_on_a_stronger_route(room):
    for n in range(3):
        room.app.route_outcomes.planned(subject_id=f"t{n}", project_id=room.id, system="lab", kind="act",
                                        plan={"tier": "light", "role": "worker", "by": "rule", "reason": "r"})
        room.app.route_outcomes.update(f"t{n}", escalated=True)
    room.runtime.edits.append(edit("def price(x):\n    return x  # h\n"))
    send(room, "rename x to cents in price()")
    plan = _turns(room)[-1]["context"]["route_plan"]
    assert plan["tier"] == "standard" and plan["by"] == "history"
    # History is this project's own: another project starts fresh.
    assert room.app.route_outcomes.history("prj_other")["light"] == 0


def test_trivial_work_never_gathers_an_agent_room(room):
    room.runtime.plan_replies.append({**PROPOSAL, "size": "small", "review": True})
    send(room, "Add currency formatting to the shop across the price module", mode="propose")
    room.runtime.edits.append(edit("def price(x):\n    return x  # fmt\n"))
    room.client.post(f"/v1/lab/turns/{_turns(room)[-1]['id']}/approve")
    turn = _turns(room)[-1]
    assert turn["agents"] == [] and not (turn["context"].get("team") or {}).get("kind")
    assert turn["context"]["route_plan"]["tier"] == "light"


# ── 12–14, G: Practice Memory ────────────────────────────────────────────────
def _practice(project, title, method, triggers, about=""):
    return project.app.brain.practices.store.add(
        project_id=project.id, kind="method", title=title, body={"method": method, "situation": about},
        triggers=triggers, evidence=[], strength=["proof-backed"], source={"by": "test"})


def test_retrieval_hands_over_the_practice_that_fits_and_stops_there(lab):
    _practice(lab, "Schema migrations as one reversible change", "Write the up and down steps together.",
              ["schema migration", "backfill"])
    _practice(lab, "Keep migration dumps small", "Dump only the tables a migration touches.", [],
              about="migration dumps table size compression backup files")
    lab.runtime.edits.append(lambda f: "Noted.")
    send(lab, "Write a schema migration that backfills the users phone column", mode="think")
    prompt = lab.runtime.launches[-1]["prompt"]
    assert "one reversible change" in prompt and "Keep migration dumps small" not in prompt
    # With nothing that names the task, a practice about it is still offered.
    lab.runtime.edits.append(lambda f: "Noted.")
    send(lab, "Shrink the backup files dumps for the table size budget", mode="think")
    assert "Keep migration dumps small" in lab.runtime.launches[-1]["prompt"]


def test_a_trivial_success_costs_no_practice_synthesis(lab):
    lab.runtime.edits.append(edit("def price(x):\n    return x  # t\n"))
    send(lab, "Change the settings tooltip from Options to Settings")
    assert _turns(lab)[-1]["state"] == "proven" and lab.runtime.syntheses == []


def test_a_borderline_method_goes_to_synthesis_only_when_the_live_gate_says_so(lab):
    event = {"project_id": lab.id, "source": "keep", "task": "Stabilise the sprite export order",
             "outcome": "kept", "detail": "Kept the new export order."}  # the rule scores it 1: borderline
    lab.app.decisions = Provider({"practice_worth": {"reusable_method": YES}})
    lab.runtime.practice_replies.append({"op": "none"})
    lab.app.brain.practices.consider(event)
    assert len(lab.runtime.syntheses) == 1  # a capable model writes it; the gate only let it through
    assert lab.app.decisions.recorded[-1][:4] == ("practice_worth", "reusable_method", True, "provider")
    # A clear case is the rule's, whatever the fast layer says; Chris's own words always go to synthesis.
    lab.app.decisions = Provider({"practice_worth": {"reusable_method": NO}})
    lab.app.brain.practices.consider({**event, "source": "explicit", "task": "remember this technique"})
    assert len(lab.runtime.syntheses) == 2


# ── 16–19: boundaries, failure, shadow, abstraction ──────────────────────────
def test_permissions_proof_and_undo_never_depend_on_the_fast_layer(room):
    yes_to_all = Provider({name: {k: YES for k in ("is_trivial_change", "needs_deep_reasoning", "is_high_risk",
                                                   "wants_one_step", "wants_full_detail", "reusable_method")}
                           for name in ("task_tier", "response_shape", "practice_worth")})
    room.runtime.edits.append(lambda f: "Looked.")
    send(room, "why is price() so simple?")
    plain_grant = room.runtime.launches[-1]["grant"]
    room.app.decisions = yes_to_all
    room.runtime.edits.append(lambda f: "Looked.")
    send(room, "why is price() so simple?")
    assert room.runtime.launches[-1]["grant"] == plain_grant
    assert C.WORKSPACE_WRITE not in plain_grant  # think stays read-only whatever anyone answers
    room.runtime.edits += [edit("def price(x):\n    return 0\n")] * 3
    send(room, "rename the price() argument to cents")
    assert _turns(room)[-1]["state"] == "unproven"  # the project's own proof decides, run by code
    turn = _turns(room)[-1]
    undone = room.client.post(f"/v1/lab/turns/{turn['id']}/undo")
    assert undone.status_code == 200 and room.app.route_outcomes.get(turn["id"])["accepted"] == "undone"


def test_a_failing_provider_falls_back_to_the_rules(room):
    room.app.decisions = Provider(fail=True)
    room.runtime.edits.append(edit("def price(x):\n    return x  # f\n"))
    send(room, "rename x to cents in price()")
    plan = _turns(room)[-1]["context"]["route_plan"]
    assert plan["tier"] == "light" and plan["by"] == "rule"
    ambiguous = steer.plan_turn(text="Make the receipt page nicer to read on phones", mode="try",
                                engine=Provider(fail=True))
    assert ambiguous.tier == "standard" and ambiguous.by == "default"
    event = {"project_id": room.id, "source": "keep", "task": "t", "outcome": "kept", "detail": "d"}
    room.app.brain.practices.consider(event)  # score 1: the rule says no, and a failure is never a yes
    assert room.runtime.__dict__.get("syntheses", []) == []


def test_undecided_rules_ask_in_the_shadow_and_act_only_when_promoted(lab):
    answers = {"task_tier": {"is_trivial_change": YES, "is_high_risk": NO, "needs_deep_reasoning": NO}}
    shadow = Provider(answers, acting=False)
    lab.app.decisions = shadow
    lab.runtime.edits.append(lambda f: "In the copy.")
    send(lab, "Make the receipt page nicer to read on phones", mode="try")
    plan = _turns(lab)[-1]["context"]["route_plan"]
    assert plan["tier"] == "standard" and plan["by"] == "default"  # shadow: asked, not acted on
    assert "task_tier" in [name for name, _ in shadow.asked]
    live = steer.plan_turn(text="Make the receipt page nicer to read on phones", mode="try",
                           engine=Provider(answers), project_id=lab.id)
    assert live.tier == "light" and live.by == "fast" and live.reason == "Judged a small, low-risk change"


def test_steering_works_with_any_provider_and_with_none():
    other = Provider({"task_tier": {"needs_deep_reasoning": YES, "is_high_risk": NO, "is_trivial_change": NO}})
    assert steer.plan_turn(text="tidy up the receipt module a bit", mode="try", engine=other,
                           deep_available=True).tier == "deep"
    assert steer.plan_turn(text="tidy up the receipt module a bit", mode="try", engine=NullDecisions()).tier == "standard"
    assert steer.plan_turn(text="tidy up the receipt module a bit", mode="try", engine=None).tier == "standard"
    shadow = Provider({"task_tier": {"is_trivial_change": YES, "is_high_risk": NO}}, acting=False)
    assert steer.plan_turn(text="tidy up the receipt module a bit", mode="try", engine=shadow).by == "default"
    assert Verdict("x", {"k": YES}, acting=False).says("k") == DEFER


# ── 20–23: one setting for both systems, inspection, no paths ────────────────
def test_lab_and_the_collective_share_the_same_style_and_attention_mode(team):
    style(team, adhd_mode=True, length="concise")
    _needs_you(team, "Approve the new character reference")
    reply = team.app.product.converse_verdell(session_id=team.id, text="What should I do next?",
                                              project_id=team.id, author=Author("human", "chris"))
    assert reply["reply"].startswith("Next: Approve the new character reference.") and not reply["pending"]
    assert team.client.get(f"/v1/projects/{team.id}/interaction").json()["effective"]["adhd_mode"] is True
    focus = team.client.get(f"/v1/projects/{team.id}/focus").json()
    assert focus["adhd_mode"] and focus["next"]["action"] == "Approve the new character reference"
    # The Collective's own Verdell prompt carries the same style; a member's never does.
    record = team.app.executions.create(project_id=team.id, member_id="verdell", objective_id="", handoff_id="",
                                        tool_policy={}, workspace=str(team.folder), kind="conversation", title="t")
    prompt = team.app.work.verdell_prompt(team.app.projects.get(team.id), team.app.work.autonomy(team.id),
                                          workspace=team.folder, roots=(), background=False, task="hello",
                                          execution_id=record.id)
    assert STYLE in prompt and ATTENTION_BLOCK in prompt


def test_the_route_reason_is_short_bounded_and_carries_no_paths_or_reasoning(room):
    room.runtime.edits.append(edit("def price(x):\n    return x  # r\n"))
    send(room, "rename x to cents in price()")
    plan = _turns(room)[-1]["context"]["route_plan"]
    assert set(plan) >= {"tier", "reason", "by", "label"} and len(plan["reason"]) < 160
    folder = str(room.folder)
    for url in ("/v1/interaction", f"/v1/projects/{room.id}/interaction", f"/v1/projects/{room.id}/focus",
                f"/v1/projects/{room.id}/routing"):
        body = json.dumps(room.client.get(url).json())
        assert folder not in body and str(room.app.data_dir) not in body and "/home/" not in body, url
    assert folder not in json.dumps(plan)


# ── a live provider: the three low-consequence decisions ─────────────────────────────────────────────────
def _live(project, answers):
    provider = Provider(answers)
    project.app.decisions = provider
    project.app.focus.engine = provider
    return provider


def _asked(provider, name):
    return [n for n, _ in provider.asked if n == name]


def test_live_response_shape_chooses_the_reply_shape(lab):
    provider = _live(lab, {"response_shape": {"wants_exploration": YES}})
    lab.runtime.edits.append(lambda f: "Some ideas.")
    send(lab, "how could the receipt feel less like a spreadsheet?", mode="think")
    turn = _turns(lab)[-1]
    assert turn["context"]["route_plan"]["response"] == "explore"
    assert "Offer a few distinct possibilities" in lab.runtime.launches[-1]["prompt"]
    assert ("response_shape", "shape", "explore", "provider", "answer") in provider.recorded
    # Explicit words and attention mode decide first: the provider is not asked at all.
    lab.runtime.edits.append(lambda f: "In full.")
    send(lab, "walk me through price() in detail", mode="think")
    assert _turns(lab)[-1]["context"]["route_plan"]["response"] == "report"
    style(lab, adhd_mode=True)
    lab.runtime.edits.append(lambda f: "One thing.")
    send(lab, "why is price() so simple?", mode="think")
    assert _turns(lab)[-1]["context"]["route_plan"]["response"] == "one_step"
    assert len(_asked(provider, "response_shape")) == 1


def test_live_next_action_only_breaks_a_deterministic_tie(lab):
    provider = _live(lab, {"next_action": {"blocks_1": NO, "blocks_2": YES}})
    store = lab.app.brain.store
    first = store.add_memory(project_id=lab.id, kind="thread", text="Tidy the README headings")
    second = store.add_memory(project_id=lab.id, kind="thread", text="Try a darker palette for the shop")
    ranked = [i.key for i in sorted(lab.app.focus.candidates(lab.id), key=lambda i: (-i.weight, -i.at))]
    view = lab.app.focus.now(lab.id)
    assert view["next"]["key"] == ranked[1] and {ranked[0], ranked[1]} == {f"thread:{first.id}", f"thread:{second.id}"}
    assert ("next_action", "next", ranked[1], "provider", ranked[0]) in provider.recorded
    # A deterministic priority is never put to the provider: Needs You leads, and nothing new is asked.
    asked = len(_asked(provider, "next_action"))
    _needs_you(lab)
    assert lab.app.focus.now(lab.id)["next"]["kind"] == "needs_you"
    assert len(_asked(provider, "next_action")) == asked


def test_live_practice_worth_only_settles_borderline_candidates(lab):
    provider = _live(lab, {"practice_worth": {"reusable_method": NO}})
    practices = lab.app.brain.practices
    borderline = {"project_id": lab.id, "source": "keep", "task": "Stabilise the sprite export order",
                  "outcome": "kept", "detail": "Kept the new export order."}
    practices.consider(borderline)
    assert lab.runtime.syntheses == [] and len(_asked(provider, "practice_worth")) == 1  # one-off: no call spent
    lab.runtime.practice_replies += [{"op": "none"}, {"op": "none"}]
    practices.consider({**borderline, "repairs": 1, "detail": "The root cause was the frame order; the fix was X."})
    practices.consider({**borderline, "source": "explicit", "task": "remember this technique"})
    assert len(lab.runtime.syntheses) == 2  # clear by rule, and Chris's own words: synthesized without asking
    practices.consider({**borderline, "source": "proof", "task": "changed a label", "detail": ""})  # clear no
    assert len(_asked(provider, "practice_worth")) == 1


def test_a_failing_or_unsure_provider_always_falls_back_to_the_rules(lab):
    failing = Provider(fail=True)
    lab.app.decisions = lab.app.focus.engine = failing
    lab.runtime.edits.append(lambda f: "Answer.")
    send(lab, "how could the receipt feel less like a spreadsheet?", mode="think")
    assert _turns(lab)[-1]["context"]["route_plan"]["response"] == "answer"
    lab.app.brain.practices.consider({"project_id": lab.id, "source": "keep", "task": "t", "outcome": "kept",
                                      "detail": "d"})
    assert lab.runtime.syntheses == []  # borderline score 1, provider failed: the rule's "no" stands
    store = lab.app.brain.store
    store.add_memory(project_id=lab.id, kind="thread", text="Tidy the README headings")
    store.add_memory(project_id=lab.id, kind="thread", text="Try a darker palette for the shop")
    ranked = sorted(lab.app.focus.candidates(lab.id), key=lambda i: (-i.weight, -i.at))
    assert lab.app.focus.now(lab.id)["next"]["key"] == ranked[0].key
    assert failing.asked and failing.recorded == []
    # Unsure (nothing answered yes or no) is also the rule's answer.
    unsure = Provider({"response_shape": {"wants_exploration": DEFER}})
    assert steer.plan_turn(text="how could it feel calmer?", mode="think", engine=unsure,
                           project_id=lab.id).response == "answer"


def test_a_live_provider_cannot_touch_permissions_proof_undo_canon_files_or_route_configuration(room):
    room.runtime.edits.append(lambda f: "Looked.")
    send(room, "why is price() so simple?", mode="think")
    plain_grant = room.runtime.launches[-1]["grant"]
    policies = [(p.scope, p.role, p.account, p.model) for p in room.app.routes.list_policies()]
    canon = room.app.canon.list(room.id)
    keys = ("wants_full_detail", "wants_exploration", "is_trivial_change", "needs_deep_reasoning", "is_high_risk",
            "reusable_method", "blocks_1", "blocks_2")
    _live(room, {name: {k: YES for k in keys}  # yes to everything, and acting on it
                 for name in ("response_shape", "task_tier", "practice_worth", "next_action")})
    room.runtime.edits.append(lambda f: "Looked.")
    send(room, "why is price() so simple?", mode="think")
    assert room.runtime.launches[-1]["grant"] == plain_grant
    room.runtime.edits += [edit("def price(x):\n    return 0\n")] * 3
    send(room, "rename the price() argument to cents")
    turn = _turns(room)[-1]
    assert turn["state"] == "unproven"  # the project's proof, run by code, decides
    assert (room.folder / "price.py").read_text() == "def price(x):\n    return 0\n"
    assert room.client.post(f"/v1/lab/turns/{turn['id']}/undo").status_code == 200
    assert "return x" in (room.folder / "price.py").read_text()
    assert [(p.scope, p.role, p.account, p.model) for p in room.app.routes.list_policies()] == policies
    assert room.app.canon.list(room.id) == canon
    # A task-tier answer of "yes" to everything does not displace what the rule decided.
    assert _turns(room)[-1]["context"]["route_plan"]["by"] == "rule"
    # Chris's named model still wins over everything.
    room.runtime.edits.append(edit("def price(x):\n    return x  # c\n"))
    send(room, "Rename x to cents in price(), use Claude for this")
    assert room.app.routes.get(room.runtime.launches[-1]["route_id"]).model == "opus"
