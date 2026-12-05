"""Practice Memory: how the project learned to succeed, captured from real moments and handed to the next agent."""

from __future__ import annotations

import json

import pytest

from verdell.artifacts.models import ArtifactContract
from verdell.brain.practice import ACCEPTED, PROOF_BACKED, REPEATED, USER_CONFIRMED

from .test_agent_room import room  # noqa: F401
from .test_lab_api import _git, _turns, lab  # noqa: F401
from .test_materials import PNG, upload
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401

#: What the capable model writes from the accepted migration: the canonical reversible-change technique.
MIGRATION = {"op": "add", "practice": {
    "title": "Schema migrations as one reversible change",
    "situation": "Writing schema migrations for the app's SQLite store.",
    "method": "Write the forward step and its exact reverse together: add the column, backfill it, index it, then "
              "add the constraint; the down step undoes them in the opposite order. Run up, down and up again "
              "against a copy of the real database before handing it over. Keep names and types unchanged unless "
              "changing them is the point, and record the old shape in the migration's comment.",
    "why": "A migration that cannot run backwards cannot be tried safely; the round trip proves both directions.",
    "applies_when": "Any schema change, new column or table split that becomes a migration.",
    "pitfalls": ["Renaming and retyping in one step hides data loss."],
    "avoid": [{"do_not": "write the up and down steps as separate migrations",
               "because": "each step was written alone and the down step no longer matched the up step"}],
    "triggers": ["schema migration", "database migration", "migration", "schema change", "new column"]}}


def migration_accepted(crew, reply=MIGRATION, prompt="Add an email column: one reversible migration, add then "
                                                     "backfill then index, with its exact down step…"):
    artifact = crew.app.ledger.record(
        data=PNG + prompt.encode()[:8], kind="image", title="Email column migration", media_type="image/png",
        provenance={"project_id": crew.id, "member_id": crew.iris.id, "execution_id": "", "hermes_session_id": "",
                    "segment_seq": 0, "route": {}, "executed_tool": "verdell_artifact_submit",
                    "contract": ArtifactContract(purpose="reversible migration adding an email column"),
                    "extra": {"prompt": prompt}})
    crew.runtime.practice_replies.append(reply)
    response = crew.client.post(f"/v1/product/artifacts/{artifact.id}/review", json={"decision": "accept", "note": "yes"})
    assert response.status_code == 200, response.text
    return artifact


def practices(project):
    return project.client.get(f"/v1/projects/{project.id}/practices").json()


def ask(project, text, **body):
    """A turn, answered at once (think), so its prompt shows what the worker is handed before it starts."""
    project.runtime.edits.append(lambda f: "Noted.")
    project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text, "mode": "think", **body})
    return project.runtime.launches[-1]["prompt"]


def test_an_accepted_production_method_becomes_a_practice_with_its_evidence(crew):
    artifact = migration_accepted(crew)
    assert len(crew.runtime.syntheses) == 1 and "adding an email column" in crew.runtime.syntheses[0].lower()
    listed = practices(crew)["practices"]
    method = next(p for p in listed if p["kind"] == "method")
    assert method["title"] == "Schema migrations as one reversible change"
    assert "accepted by Chris" in method["strength"]
    assert method["evidence"][0]["kind"] == "review" and method["materials"][0]["id"] == artifact.id
    # The failed approach is kept too, as its own record pointing at what replaced it.
    avoid = next(p for p in listed if p["kind"] == "avoid")
    assert avoid["related"]["replacement"] == method["id"] and "separate migrations" in avoid["title"]


def test_a_later_migration_task_is_given_the_technique_before_it_starts_and_an_unrelated_one_is_not(crew):
    migration_accepted(crew)
    prompt = ask(crew, "Write a schema migration that adds a phone column to users")
    assert "PROVEN PROJECT PRACTICES" in prompt and "one reversible change" in prompt
    assert "Do not: write the up and down steps as separate migrations" in prompt
    assert "Evidence: accepted by Chris" in prompt and "Relevant because: this task matches" in prompt
    assert "not Canon" in prompt
    assert prompt.count("- Schema migrations") == 1  # the method once; its do-not travels with it
    unrelated = ask(crew, "Change the settings icon tooltip")
    assert "PROVEN PROJECT PRACTICES" not in unrelated and "one reversible change" not in unrelated


def test_members_and_the_collective_get_it_too(crew):
    migration_accepted(crew)
    # A Collective member consulted directly (their own member prompt) …
    iris = ask(crew, "Iris, how should the next schema migration be written?")
    assert "one reversible change" in iris
    # … and any Collective work built from the shared project block, e.g. a specialist's brief.
    project = crew.app.projects.get(crew.id)
    block = crew.app.work._project_block(project, "Write a schema migration for the orders table", "")
    assert "one reversible change" in block


def test_remember_finds_the_technique_not_just_the_conversation(crew):
    migration_accepted(crew)
    found = crew.client.post(f"/v1/projects/{crew.id}/remember",
                             json={"query": "remember how we got those schema migrations working"}).json()
    assert found["practices"][0]["title"] == "Schema migrations as one reversible change"
    assert found["practices"][0]["evidence"] and "accepted by Chris" in found["practices"][0]["strength"]


def test_a_better_method_supersedes_the_old_one_and_keeps_its_history(crew):
    migration_accepted(crew)
    old = next(p for p in practices(crew)["practices"] if p["kind"] == "method")
    better = json.loads(json.dumps(MIGRATION))
    better.update(op="improve", target=old["id"])
    better["practice"]["title"] = "Schema migrations as one reversible change, tried on a copy"
    better["practice"]["method"] += " Try it on a copy of the real database, never on the live one."
    migration_accepted(crew, reply=better)
    current = [p for p in practices(crew)["practices"] if p["kind"] == "method"]
    assert len(current) == 1 and current[0]["replaces"] == old["id"] and "on a copy" in current[0]["title"]
    assert len(current[0]["evidence"]) == 2  # the old one's evidence came along
    detail = crew.client.get(f"/v1/brain/practices/{current[0]['id']}").json()
    assert [h["id"] for h in detail["history"]] == [old["id"]] and detail["history"][0]["status"] == "superseded"
    prompt = ask(crew, "Write a schema migration")
    assert "tried on a copy" in prompt and prompt.count("one reversible change") == 1


def test_set_aside_and_superseded_practices_are_not_current_guidance(crew):
    migration_accepted(crew)
    method = next(p for p in practices(crew)["practices"] if p["kind"] == "method")
    crew.client.patch(f"/v1/brain/practices/{method['id']}", json={"status": "demoted"})
    prompt = ask(crew, "Write a schema migration for the orders table")
    assert "PROVEN PROJECT PRACTICES" not in prompt  # neither the method nor its do-not
    crew.client.patch(f"/v1/brain/practices/{method['id']}", json={"status": "active"})
    assert "one reversible change" in ask(crew, "Write a schema migration for the orders table")


def test_a_pinned_practice_is_never_overwritten_only_offered_a_refinement(crew):
    migration_accepted(crew)
    method = next(p for p in practices(crew)["practices"] if p["kind"] == "method")
    crew.client.patch(f"/v1/brain/practices/{method['id']}", json={"pinned": True})
    better = json.loads(json.dumps(MIGRATION))
    better.update(op="improve", target=method["id"])
    better["practice"]["method"] = "Something else entirely."
    migration_accepted(crew, reply=better)
    now = crew.client.get(f"/v1/brain/practices/{method['id']}").json()
    assert now["status"] == "active" and now["pinned"] and "backfill" in now["body"]["method"]
    assert now["body"]["proposed_refinements"][0]["method"] == "Something else entirely."


def test_a_proven_lab_repair_becomes_a_practice_and_a_trivial_change_does_not(crew):
    # Trivial: a small change that simply passed. No model is asked to write a lesson.
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "add a trailing newline to price.py", "mode": "act"})
    assert _turns(crew)[-1]["state"] == "proven" and crew.runtime.syntheses == []
    # A real lesson: the first attempt failed the proof, the repair made it pass.
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return round(x)\n"))
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # rounding moved to "
                                                                     "the view, the model keeps exact values\n"))
    crew.runtime.practice_replies.append({"op": "add", "practice": {
        "title": "Round prices only at display time", "situation": "Price calculations in the shop model.",
        "method": "Keep exact values in price(); round in the view layer.", "applies_when": "changing price maths",
        "avoid": [{"do_not": "round inside price()", "because": "the price check failed on exact values"}],
        "triggers": ["price rounding", "rounding"]}})
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "round prices", "mode": "act"})
    turn = _turns(crew)[-1]
    assert turn["state"] == "proven" and turn["changes"]["repairs"] == 1
    assert len(crew.runtime.syntheses) == 1 and "Repairs before it passed: 1" in crew.runtime.syntheses[0]
    made = next(p for p in practices(crew)["practices"] if p["title"] == "Round prices only at display time")
    assert "proof passed" in made["strength"] and made["evidence"][0]["kind"] == "proof"
    assert made["source"]["turn_id"] == turn["id"] and made["source"]["checkpoint"] and made["source"]["files"] == ["price.py"]


def test_chris_saying_it_worked_captures_a_technique_without_a_run(crew):
    crew.runtime.practice_replies.append({"op": "add", "practice": {
        "title": "Error messages name the fix", "situation": "Writing user-facing error messages.",
        "method": "State what went wrong in one line, then the one thing the user can do about it.",
        "applies_when": "any error wording", "triggers": ["error message", "error wording"]}})
    crew.client.post(f"/v1/projects/{crew.id}/practices/remember",
                     json={"text": "remember this technique: name the fix in every error"})
    made = next(p for p in practices(crew)["practices"] if p["title"] == "Error messages name the fix")
    assert "Chris confirmed it works" in made["strength"] and made["evidence"][0]["kind"] == "user_statement"
    # And in conversation: "that worked" is heard in either system.
    crew.runtime.practice_replies.append({"op": "none"})
    ask(crew, "That worked — the reversible version finally runs cleanly")
    assert len(crew.runtime.syntheses) == 2


def test_restricted_evidence_is_not_named_to_someone_who_may_not_have_it(crew):
    secret = upload(crew, PNG + b"x", "unreleased_customer_export.png", "image/png")
    crew.client.patch(f"/v1/materials/{secret['id']}", json={"access": {"scope": "private"}})
    crew.app.brain.practices.apply(
        {"project_id": crew.id, "source": "acceptance", "materials": [secret["id"]],
         "evidence": [{"kind": "review", "ref": "", "passed": True}]}, MIGRATION)
    prompt = ask(crew, "Iris, make a schema migration plan")
    assert "one reversible change" in prompt and "unreleased_customer_export.png" not in prompt
    # Chris, in the Brain, sees the file it came from.
    method = next(p for p in practices(crew)["practices"] if p["kind"] == "method")
    assert method["materials"][0]["name"] == "unreleased_customer_export.png"


def test_it_survives_fresh_start_and_never_crosses_projects(crew):
    migration_accepted(crew)
    crew.client.post(f"/v1/projects/{crew.id}/sessions/close")
    assert "one reversible change" in ask(crew, "Write a schema migration")
    other = crew.app.projects.create(title="Moth", brief="", direction=crew.app.projects.get(crew.id).direction)
    assert crew.app.brain.practices.for_task(other.id, "Write a schema migration") == []
    assert crew.client.post(f"/v1/projects/{other.id}/remember", json={"query": "schema migration"}).json()["practices"] == []


def test_a_practice_that_works_again_is_marked_repeated(crew):
    crew.app.brain.practices.apply({"project_id": crew.id, "source": "proof",
                                    "evidence": [{"kind": "proof", "ref": "", "passed": True}]},
                                   {"op": "add", "practice": {"title": "Keep price exact", "method": "Round in the view.",
                                                              "triggers": ["price"], "applies_when": "price work"}})
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # exact\n"))
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "tidy the price function", "mode": "act"})
    assert "Keep price exact" in crew.runtime.launches[-1]["prompt"]
    made = next(p for p in crew.app.brain.practices.store.list(crew.id) if p.title == "Keep price exact")
    assert REPEATED in made.strength and PROOF_BACKED in made.strength


def test_consolidation_can_distil_a_practice_from_a_session(crew):
    crew.runtime.edits.append(lambda f: "We tried separate up and down migrations first; one reversible change fixed it.")
    ask(crew, "Iris, why did the migration finally run cleanly?")
    crew.runtime.consolidation = {"title": "Migrations", "summary": "s", "operations": [
        {"op": "practice", **MIGRATION["practice"]}]}
    crew.client.post(f"/v1/projects/{crew.id}/sessions/close")
    made = [p for p in practices(crew)["practices"] if p["kind"] == "method"]
    assert made and made[0]["evidence"][0]["kind"] == "session"


def test_no_workstation_path_reaches_a_client(crew):
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return round(x)\n"))
    crew.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n"))
    crew.runtime.practice_replies.append({"op": "add", "practice": {"title": "Exact prices", "method": "Round in the view.",
                                                                    "triggers": ["price"]}})
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns", json={"text": "round prices", "mode": "act"})
    migration_accepted(crew)
    text = json.dumps(practices(crew)) + json.dumps(crew.client.post(
        f"/v1/projects/{crew.id}/remember", json={"query": "prices schema migration"}).json()["practices"])
    assert str(crew.folder) not in text and str(crew.app.data_dir) not in text


def test_agents_in_a_room_are_given_the_practice_too(crew):
    migration_accepted(crew)
    for _ in range(4):
        crew.runtime.edits.append(lambda f: "A view.")
    crew.client.post(f"/v1/lab/projects/{crew.id}/turns",
                     json={"text": "get a second opinion on how to write the users schema migration"})
    turn = _turns(crew)[-1]
    assert turn["context"]["team"]["kind"] == "compare" and len(turn["agents"]) == 2
    rooms = {a["id"] for a in turn["agents"]}
    agent_runs = {crew.app.lab.agents.get(a).execution_id for a in rooms}
    launched = [l for l in crew.runtime.launches if l["execution_id"] in agent_runs]
    assert len(launched) == 2 and all("one reversible change" in l["prompt"] for l in launched)
