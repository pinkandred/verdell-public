"""Slice 14: the Practice Library — transferable craft across projects, without project facts crossing over.

Real stores, real git folders, a scripted runtime: the "capable model" answers (practice synthesis and library
generalization) are fixtures, and no model is called.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from verdell.brain.library import LIBRARY_MARKER, REUSED_ACROSS
from verdell.brain.practice import ACCEPTED, PROOF_BACKED, REPEATED  # noqa: F401

from .test_adaptive_verdell import Provider
from .test_agent_room import room  # noqa: F401
from .test_lab_api import _turns, lab  # noqa: F401
from .test_member_direct import crew  # noqa: F401
from .test_mixed_teams import team  # noqa: F401
from .test_practice_memory import MIGRATION, ask, migration_accepted

#: The general version a capable model writes from the migration practice: no project, table, column, member or
#: data size.
GENERAL = {"op": "add", "practice": {
    "title": "Schema changes as reversible round trips",
    "situation": "Changing a relational database schema through migrations.",
    "method": "Write the forward step and its exact reverse together, ordered so each undoes the other: add, "
              "backfill, index, constrain; reverse in the opposite order. Run forward, back and forward again against "
              "a copy of real data before handing it over. Keep existing names and types unless changing them is the "
              "point.",
    "why": "A change that cannot run backwards cannot be tried safely; the round trip proves both directions.",
    "applies_when": "Schema changes: new columns, table splits, renames, index changes.",
    "not_when": "One-off data fixes with no schema change.",
    "pitfalls": ["Renaming and retyping in one step hides data loss."],
    "avoid": [{"do_not": "write the forward and reverse steps as separate changes",
               "because": "steps written apart stop matching"}],
    "triggers": ["schema migration", "database migration", "migration", "schema change", "new column"],
    "families": ["database schema", "migrations"]}}


def _git(path, *args):
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True)


def second_project(base, name):
    """Another LAB project in the same Verdell, with the same proof rule as the first."""
    folder = Path(base.folder).parent / name
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.email", "t@example.com")
    _git(folder, "config", "user.name", "T")
    (folder / "price.py").write_text("def price(x):\n    return x\n")
    (folder / "check.sh").write_text("grep -q 'return x' price.py\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    made = base.client.post("/v1/lab/projects", json={"folder": str(folder), "title": name})
    assert made.status_code == 200, made.text
    project_id = made.json()["id"]
    base.client.put(f"/v1/lab/projects/{project_id}/proof",
                    json={"proof": [{"label": "Check", "command": "bash check.sh", "timeout": 30}]})
    from types import SimpleNamespace
    return SimpleNamespace(app=base.app, client=base.client, runtime=base.runtime, folder=folder, id=project_id)


@pytest.fixture()
def lib(crew):
    """The migration project (the crew's LAB project, with Iris), plus the library's model answers as fixtures."""
    crew.general, crew.generalizations = [], []
    original = crew.app.runner.complete_once

    def complete_once(*, scope_key, system_prompt, message, **kw):
        if LIBRARY_MARKER in system_prompt:
            crew.generalizations.append(message)
            return json.dumps(crew.general.pop(0) if crew.general else {"op": "none"}), {"model": "gpt-5.6-luna"}
        return original(scope_key=scope_key, system_prompt=system_prompt, message=message, **kw)

    crew.app.runner.complete_once = complete_once
    crew.library = crew.app.brain.practices.library
    return crew


def say(project, text):
    response = project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text})
    assert response.status_code == 200, response.text
    return response.json()


def method_of(project):
    return next(p for p in project.app.brain.practices.store.list(project.id) if p.kind == "method")


def promote_practice(lib):
    migration_accepted(lib)
    lib.general.append(GENERAL)
    return say(lib, "Make this a general technique.")


def entries(project):
    return project.library.store.list()


# ── 1: project Practice Memory is unchanged ──────────────────────────────────
def test_a_project_practice_is_captured_and_used_exactly_as_before(lib):
    migration_accepted(lib)
    prompt = ask(lib, "Write a schema migration that adds a phone column to users")
    assert "PROVEN PROJECT PRACTICES" in prompt and "TRANSFERABLE PRACTICES" not in prompt
    assert entries(lib) == [] and lib.generalizations == []  # nothing crossed over on its own


# ── 2, 6, 7, A: explicit promotion, generalized, with provenance, without project facts ─
def test_make_this_a_general_technique_promotes_it_with_provenance(lib):
    said = promote_practice(lib)
    (entry,) = entries(lib)
    assert said["said"] == ("“Schema changes as reversible round trips” is now a reusable technique; other "
                            "projects can use it when a task fits.")
    source = method_of(lib)
    assert entry.sources[0]["practice_id"] == source.id and entry.sources[0]["project_id"] == lib.id
    assert source.related["library_id"] == entry.id
    view = lib.client.get(f"/v1/practice-library/{entry.id}").json()
    assert view["learned_from"] == ["shop"] and "accepted by Chris" in view["strength"]
    # The model was told what may not cross, and nothing of the project is in the record.
    assert "Names that belong to this project alone" in lib.generalizations[0] and "Iris Vale" in lib.generalizations[0]
    record = json.dumps({"body": entry.body, "title": entry.title, "triggers": entry.triggers})
    for word in ("shop", "Iris", "email", "users", "materials", "art_"):
        assert word.lower() not in record.lower()
    assert "materials" not in json.dumps(view)


def test_a_generalization_that_still_names_project_facts_is_refused(lib):
    lib.app.canon.add(project_id=lib.id, title="Orders Ledger", content="The shop's billing table.")
    migration_accepted(lib)
    leaky = json.loads(json.dumps(GENERAL))
    leaky["practice"]["method"] += " Keep Orders Ledger rows under 64 bytes."
    lib.general.append(leaky)
    said = say(lib, "Make this a general technique.")
    assert entries(lib) == [] and "could not be put" not in said["said"]
    assert said["said"].startswith("I kept “Schema migrations as one reversible change” in this project")


# ── 3, 4, 18, 19, E: explicit control and the conservative gate ──────────────
def test_keep_it_here_then_make_it_general(lib):
    migration_accepted(lib, reply={**MIGRATION, "practice": {**MIGRATION["practice"], "reusable": True}})
    assert say(lib, "Keep this technique inside this project.")["said"].startswith("Kept in this project")
    practice = method_of(lib)
    assert practice.scope == "project_only"
    # Strong evidence later does not publish it on its own.
    lib.app.brain.practices.store.update(practice.id, strength=set(practice.strength) | {PROOF_BACKED, REPEATED})
    lib.library.consider(practice.id)
    assert entries(lib) == [] and lib.generalizations == []
    # Chris changes his mind: his latest word wins, and the provenance is kept.
    lib.general.append(GENERAL)
    say(lib, "Actually, make this a general technique.")
    (entry,) = entries(lib)
    assert entry.sources[0]["practice_id"] == practice.id and entry.sources[0]["by"] == "chris"


def test_a_project_specific_practice_is_not_auto_promoted_and_a_general_one_is(lib):
    store = lib.app.brain.practices.store
    specific = store.add(project_id=lib.id, kind="method", title="Iris's users table naming rule",
                         body={"method": "Name columns as Iris Vale set them: snake_case, email first."},
                         triggers=["users table naming"], evidence=[], strength={PROOF_BACKED, ACCEPTED, REPEATED},
                         source={"by": "proof"}, scope="reusable_candidate")
    lib.library.consider(specific.id)
    assert entries(lib) == [] and lib.generalizations == []
    general = store.add(project_id=lib.id, kind="method", title="Round-trip schema changes",
                        body={"method": "Write each schema change with its exact reverse."},
                        triggers=["schema migration", "database migration"], evidence=[{"kind": "proof", "ref": "evd_1"}],
                        strength={PROOF_BACKED, ACCEPTED}, source={"by": "proof"}, scope="reusable_candidate")
    lib.general.append(GENERAL)
    lib.library.consider(general.id)
    (entry,) = entries(lib)
    assert entry.sources[0]["by"] == "verdell"


def test_explicit_promotion_skips_the_evidence_bar_but_never_the_privacy_check(lib):
    thin = lib.app.brain.practices.store.add(
        project_id=lib.id, kind="method", title="Test migrations on a copy", body={"method": "Copy the data "
        "first; then migrate."}, triggers=["schema migration"], evidence=[], strength={"observed"}, source={"by": "consolidation"})
    assert lib.library.gate(thin)[0] is False
    lib.general.append(GENERAL)
    assert lib.client.post(f"/v1/brain/practices/{thin.id}/promote").json()["promoted"] is True


def test_keeping_the_only_source_local_retires_its_reusable_version(lib):
    promote_practice(lib)
    (entry,) = entries(lib)
    lib.client.post(f"/v1/brain/practices/{method_of(lib).id}/keep-local")
    assert lib.library.store.get(entry.id).status == "retired" and entries(lib) == []


# ── 8, 9, 23, 24, 28, A, B: retrieval into other projects ─────────────────────
def test_a_new_project_gets_the_technique_for_a_similar_task_and_nothing_for_an_unrelated_one(lib):
    promote_practice(lib)
    lib.app.canon.add(project_id=lib.id, title="Orders Ledger", content="Billing table, cents only.")
    lib.app.brain.store.add_memory(project_id=lib.id, kind="decision", text="SHOP-ONLY billing runs at midnight")
    other = second_project(lib, "Northlight")
    prompt = ask(other, "Write a database migration that splits the orders table into orders and order_items")
    assert "TRANSFERABLE PRACTICES" in prompt and "ordered so each undoes the other" in prompt
    assert "advice, not this project's knowledge" in prompt and "Adapt the principle to this task" in prompt
    for leak in ("shop", "Iris", "Orders Ledger", "SHOP-ONLY", "Email column migration", "PROVEN PROJECT PRACTICES"):
        assert leak not in prompt
    styling = second_project(lib, "Palette")
    assert "TRANSFERABLE PRACTICES" not in ask(styling, "Add a dark mode toggle to the settings page")
    # Retrieval is not learning: the receiving project has no practice of its own yet.
    assert lib.app.brain.practices.store.list(other.id) == []


def test_a_fresh_project_gets_a_small_set_never_the_library(lib):
    store = lib.library.store
    for n in range(5):
        store.add(title=f"Migration technique {n}", body={"method": f"Method {n} for schema migrations."},
                  triggers=["schema migration"], families=["migrations"], applicability={}, evidence=[],
                  strength={"proof_backed"}, sources=[{"project_id": lib.id, "practice_id": f"prc_{n}"}])
    other = second_project(lib, "Northlight")
    prompt = ask(other, "Write a schema migration for the courier table")
    assert prompt.count("Migration technique") == 2


# ── 10, C: the project's own practice wins ───────────────────────────────────
def test_a_local_practice_for_the_same_task_wins(lib):
    promote_practice(lib)
    other = second_project(lib, "Northlight")
    lib.app.brain.practices.store.add(
        project_id=other.id, kind="method", title="Expand-then-contract migrations for couriers",
        body={"method": "Add new columns first; remove old ones in a later release.", "applies_when": "any schema migration"},
        triggers=["schema migration"], evidence=[{"kind": "proof", "ref": "evd_x"}],
        strength={PROOF_BACKED, ACCEPTED, REPEATED}, source={"by": "proof"})
    prompt = ask(other, "Write a schema migration that renames the courier column")
    assert "Expand-then-contract migrations" in prompt and "TRANSFERABLE PRACTICES" not in prompt


# ── 11, 12, 13, 14, 15, D: reuse outcomes, adoption and narrowing ────────────
def test_reuse_that_works_becomes_local_knowledge_and_a_failure_narrows_where_it_applies(lib):
    promote_practice(lib)
    (entry,) = entries(lib)
    other = second_project(lib, "Northlight")
    lib.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # split orders\n"))
    say(other, "Add the schema migration that splits the orders table")
    assert _turns(other)[-1]["state"] == "proven"
    entry = lib.library.store.get(entry.id)
    assert REUSED_ACROSS in entry.strength
    adopted = [p for p in lib.app.brain.practices.store.list(other.id) if p.related.get("library_id") == entry.id]
    assert len(adopted) == 1 and PROOF_BACKED in adopted[0].strength  # now Northlight's own, proven here
    # A different kind of store where it does not work: recorded, the practice kept, its limits learned.
    third = second_project(lib, "Graphstore")
    broken = lambda f: (f / "price.py").write_text("broken\n")  # noqa: E731
    lib.runtime.edits += [broken, broken]
    say(third, "Add the graph vertex edge schema migration for the warehouse")
    assert _turns(third)[-1]["state"] == "unproven"
    entry = lib.library.store.get(entry.id)
    assert entry.status == "active" and any(e["kind"] == "reuse_failed" for e in entry.evidence)
    (limit,) = entry.applicability["not_for"][-1:]
    assert {"graph", "vertex"} <= set(limit["terms"]) and limit["note"].startswith("evidence suggests")
    assert "TRANSFERABLE PRACTICES" not in ask(third, "Add the graph vertex index schema migration")
    fourth = second_project(lib, "Moth")
    assert "TRANSFERABLE PRACTICES" in ask(fourth, "Write a schema migration for the moth lantern log")
    view = lib.client.get(f"/v1/practice-library/{entry.id}").json()
    assert view["reused_in"] == ["Northlight"] and view["failed_in"] == ["Graphstore"]


# ── 16, 17: duplicates and superseded entries ────────────────────────────────
def test_the_same_technique_from_another_project_is_linked_not_duplicated(lib):
    promote_practice(lib)
    other = second_project(lib, "Northlight")
    theirs = lib.app.brain.practices.store.add(
        project_id=other.id, kind="method", title="Round-trip migration testing",
        body={"method": "Run each migration forward and back before shipping it."},
        triggers=["schema migration"], evidence=[{"kind": "proof", "ref": "evd_2"}], strength={PROOF_BACKED, ACCEPTED},
        source={"by": "proof"})
    reworded = json.loads(json.dumps(GENERAL))
    reworded["practice"]["title"] = "Round-trip schema change testing"
    lib.general.append(reworded)
    lib.library.promote(theirs.id, by="chris")
    (entry,) = entries(lib)
    assert {s["project_id"] for s in entry.sources} == {lib.id, other.id}


def test_superseded_and_retired_entries_are_never_current_advice(lib):
    promote_practice(lib)
    (entry,) = entries(lib)
    other = second_project(lib, "Northlight")
    lib.library.store.update(entry.id, status="superseded", replaced_by="lib_newer")
    assert "TRANSFERABLE PRACTICES" not in ask(other, "Write a schema migration for the courier crates table")
    lib.library.store.update(entry.id, status="active")
    lib.client.patch(f"/v1/practice-library/{entry.id}", json={"status": "retired"})
    assert "TRANSFERABLE PRACTICES" not in ask(other, "Write a schema migration for the courier crates table")


# ── 20, 21, 22: a decision provider and the model never own storage ──────────────────────────
def test_a_failing_provider_changes_nothing_and_a_provider_never_promotes(lib):
    lib.app.decisions = Provider(fail=True)
    store = lib.app.brain.practices.store
    general = store.add(project_id=lib.id, kind="method", title="Round-trip schema changes",
                        body={"method": "Write each schema change with its exact reverse."},
                        triggers=["schema migration"], evidence=[], strength={PROOF_BACKED, ACCEPTED},
                        source={"by": "proof"}, scope="reusable_candidate")
    lib.general.append(GENERAL)
    lib.library.consider(general.id)
    assert len(entries(lib)) == 1
    # A provider "sure it is transferable" does not move a practice the gate keeps local.
    lib.app.decisions = Provider({"practice_transferability": {"transferable": "yes"}})
    thin = store.add(project_id=lib.id, kind="method", title="A thin idea", body={"method": "Try it."},
                     triggers=["schema migration"], evidence=[], strength={"observed"}, source={"by": "consolidation"},
                     scope="reusable_candidate")
    lib.library.consider(thin.id)
    assert len(entries(lib)) == 1


def test_the_model_cannot_invent_evidence_or_status(lib):
    migration_accepted(lib)
    forged = json.loads(json.dumps(GENERAL))
    forged["practice"].update(evidence=[{"kind": "proof", "ref": "evd_fake"}], status="pinned", strength=["repeated"])
    forged.update(sources=[{"project_id": "prj_other"}])
    lib.general.append(forged)
    say(lib, "Make this a general technique.")
    (entry,) = entries(lib)
    assert "evd_fake" not in json.dumps(entry.evidence) and REPEATED not in entry.strength
    assert [s["project_id"] for s in entry.sources] == [lib.id]


# ── 25: "do we know how to do this?" ─────────────────────────────────────────
def test_do_we_know_searches_this_project_and_the_library_with_provenance(lib):
    promote_practice(lib)
    other = second_project(lib, "Northlight")
    launches = len(lib.runtime.launches)
    reply = say(other, "Do we know a good way to write schema migrations?")["said"]
    assert reply.startswith("Yes:") and "Reusable: Schema changes as reversible round trips" in reply
    assert "learned on shop" in reply and len(lib.runtime.launches) == launches  # no model
    here = say(lib, "Do we know a good way to write schema migrations?")["said"]
    assert "In this project: Schema migrations as one reversible change" in here
    nothing = say(other, "Have we learned anything about colour palettes?")["said"]
    assert nothing.startswith("Not yet")
    shown = say(lib, "Show me the reusable techniques we learned from this project")["said"]
    assert "Schema changes as reversible round trips" in shown


def test_use_what_we_learned_here_adopts_it(lib):
    promote_practice(lib)
    other = second_project(lib, "Northlight")
    assert say(other, "Use what we learned about schema migrations here.")["said"].startswith("Using the reusable")
    adopted = lib.app.brain.practices.store.list(other.id)
    assert len(adopted) == 1 and adopted[0].source["by"] == "library"


# ── 26, 27: Time Machine and Home ────────────────────────────────────────────
def test_promotion_is_project_history_and_rarely_home_news(lib):
    promote_practice(lib)
    kinds = [e.kind for e in lib.app.history.events.list(lib.id)]
    assert "practice.promoted" in kinds
    answer = lib.app.history.ask(lib.id, "What changed about the reversible change practice?")
    assert "reusable technique" in answer["answer"] or any("reusable" in e["summary"] for e in answer["events"])
    recent = lib.app.home.recently(since=0)
    assert any(r["kind"] == "practice.promoted" for r in recent)
    other = second_project(lib, "Northlight")
    ask(other, "Write a schema migration for the courier crates table")
    assert not any(r["kind"].startswith("practice.re") for r in lib.app.home.recently(since=0))


# ── 30: nothing private leaves in a response ─────────────────────────────────
def test_no_paths_or_secrets_in_library_responses(lib):
    promote_practice(lib)
    other = second_project(lib, "Northlight")
    for body in (lib.client.get("/v1/practice-library").text,
                 lib.client.post(f"/v1/projects/{other.id}/practices/know",
                                 json={"text": "schema migrations"}).text):
        assert "/tmp/" not in body and "/home/" not in body and str(lib.folder) not in body and "sk-" not in body


def test_a_flagged_practice_that_keeps_working_is_promoted_automatically(lib):
    migration_accepted(lib, reply={**MIGRATION, "practice": {**MIGRATION["practice"], "reusable": True}})
    assert method_of(lib).scope == "reusable_candidate" and entries(lib) == []  # one kind of evidence: stays local
    lib.general.append(GENERAL)
    lib.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # phone\n"))
    say(lib, "Add the phone column schema migration for the shop")
    assert REPEATED in method_of(lib).strength
    (entry,) = entries(lib)
    assert entry.sources[0]["by"] == "verdell" and len(lib.generalizations) == 1
