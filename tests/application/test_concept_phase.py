"""Concept Phase: after proposal approval, before production. No Hermes, no GPU."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.concept_production import (
    FALLBACK_SVG, GODOT_PROTOTYPE, NATIVE_TEXT, ConceptCapability, GAMEPLAY, VISUAL, WRITING,
)
from verdell.application.concepting import MAKE_MARKER, PLAN_MARKER
from verdell.application.http import build_app
from verdell.application.planning import PLANNING_MARKER
from verdell.application.proposals import ProposedMember
from verdell.artifacts.ledger import MARK_EXPLORATORY, MARK_PRIME
from verdell.artifacts.models import ArtifactStatus, RelationKind
from verdell.autonomy import NEEDS_YOU, classify_failure, next_step, policy_for
from verdell.collective import IdentityKind, ToolPolicy
from verdell.identity import VERDELL_ID
from verdell.projects import AestheticDirection
from verdell.workbench import WorkPieceDraft

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\xf8\x0f"
    b"\x00\x00\x01\x01\x01\x00\x18\xdd\x8d\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
CODEX_IMAGE = ConceptCapability(
    "runtime.image.openai-codex", VISUAL, "image", "Codex image generation", "high", 8, True,
    "image", supports_edit=True, backend="openai-codex")
NATIVE_WRITE = ConceptCapability(NATIVE_TEXT, WRITING, "text", "native writing", "native", 1, True, "text")
SVG_FALLBACK = ConceptCapability(FALLBACK_SVG, VISUAL, "svg", "SVG study", "low", 90, True, "svg")
PROTO_CAP = ConceptCapability(
    GODOT_PROTOTYPE, GAMEPLAY, "prototype", "Godot prototype", "high", 30, True, "prototype",
    craft="godot_2d_gameplay_engineer", backend="mem_ivo")
DOWN_IMAGE = ConceptCapability(
    "runtime.image.openai-codex", VISUAL, "image", "Codex image generation", "high", 8, False,
    "image", unavailable_reason="provider quota exhausted", supports_edit=True, backend="openai-codex")
GAMEPLAY_PLAN = {
    "exploring": "Whether the jump feels right is still only a sentence.",
    "rationale": "A tiny playable proof is the cheapest way to feel the mechanic.",
    "artifacts": [{
        "key": "jump", "title": "Jump feel",
        "purpose": "Whether the jump and coyote feel are the ones we want",
        "kind": "interaction proof", "medium": "gameplay", "owner": "Ivo Mercer",
        "experience": "play", "uncertainty": "the feel of the jump",
    }],
}


VISUAL_PLAN = {
    "exploring": "The machine is still only a description.",
    "rationale": "One found-object study lets you feel the melancholy before production.",
    "artifacts": [{
        "key": "machine", "title": "The roadside machine",
        "purpose": "Whether the found-object direction actually holds",
        "kind": "form study", "medium": "visual", "owner": "Lumen Vale", "form": "svg",
    }],
}
VISUAL_MAKE = {
    "title": "The roadside machine",
    "body": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" fill="#3d2c1e"/></svg>',
    "media": "image/svg+xml",
}
WRITING_PLAN = {
    "exploring": "The station's voice is still only a brief.",
    "rationale": "A sample observation is the cheapest way to hear whether the loneliness holds.",
    "artifacts": [{
        "key": "voice", "title": "First vanished-place reading",
        "purpose": "Whether the observational voice is scientific and lonely, not horror",
        "kind": "sample passage", "medium": "writing", "owner": "Reed Hollow", "form": "text",
    }],
}
WRITING_MAKE = {
    "title": "First vanished-place reading",
    "body": "Station 14. The rain that fell on the drowned valley still ticks the drum, though the valley is a reservoir now.",
    "media": "text/plain",
}
PLAN = {
    "objective": {
        "title": "Establish the Memory Vendor as a found object",
        "intent": "Make the roadside machine feel real enough to stand in front of.",
        "completion_criteria": [
            "the machine's visual identity is defined",
            "one dispensed memory exists as a representative artifact",
        ],
    },
    "work_pieces": [
        {
            "key": "identity", "title": "Define the machine's visual identity",
            "description": "Settle palette, materials, and the face of the machine.",
            "owner": "Lumen Vale", "artifact_expectation": "a written visual direction", "depends_on": [],
        },
        {
            "key": "memory", "title": "Write the first dispensed memory",
            "description": "One memory slip the machine might give away.",
            "owner": "Reed Hollow", "artifact_expectation": "one representative memory slip",
            "depends_on": ["identity"],
        },
    ],
}


def _app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


def _proposal(app, session="idea-x", title="Memory Vendor"):
    conversation = app.conversations.open(project_id=session, member_id=VERDELL_ID)
    app.conversations.add_message(conversation.id, "user", "a mysterious vending machine of memories")
    record = app.proposals.record(
        conversation_id=conversation.id, session_id=session, title=title,
        summary="A roadside machine that dispenses memories.",
        direction="Melancholy and inviting, like an abandoned attraction.",
        members=(
            ProposedMember("Lumen Vale", "art director", "Hushed and exacting", "Holds the visual melancholy."),
            ProposedMember("Reed Hollow", "narrative designer", "Warm, slightly haunted", "Writes the dispensed memories."),
        ),
        approach=("Settle the roadside mood and palette.", "Describe the machine as a found object."),
    )
    return conversation, record


def _script(app, *, concept=VISUAL_PLAN, make=VISUAL_MAKE, plan=PLAN, fail_concept=False):
    seen = []

    def complete_once(*, scope_key, system_prompt, message, project_id="", role="conversation", **_kwargs):
        seen.append({"role": role, "prompt": system_prompt, "message": message,
                     "project_id": project_id, "scope_key": scope_key})
        if PLAN_MARKER in system_prompt:
            if fail_concept:
                return "I cannot shape this {{{", {}
            return json.dumps(concept), {}
        if MAKE_MARKER in system_prompt:
            return json.dumps(make), {}
        if PLANNING_MARKER in system_prompt:
            return json.dumps(plan), {}
        return json.dumps({"kind": "chat"}), {}

    app.runner.complete_once = complete_once
    app.product.concepting.run_inline = True
    return seen


def _approve(client, record, session="idea-x"):
    return client.post("/v1/product/approve", json={"session_id": session, "proposal_id": record.id})


def test_approving_a_proposal_enters_concept_phase_not_production(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    seen = _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    project_id = body["project_id"]
    assert body.get("objective") is None
    assert body["concept"]["status"] == "presenting"
    assert body["concept"]["candidates"][0]["title"] == "The roadside machine"
    assert body["concept"]["candidates"][0]["kind"] == "form study"
    assert body["concept"]["candidates"][0]["medium"] == "visual"
    assert not any(PLANNING_MARKER in row["prompt"] for row in seen)
    assert app.workbench.current_objective(project_id) is None
    assert app.workbench.list_project_pieces(project_id) == []
    assert app.workbench.planning_status(project_id) == "none"
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["concept"]["status"] == "presenting"
    assert snapshot["current_objective"] is None
    assert snapshot["workbench"] == []
    asking = [i for i in snapshot["needs_you"] if i.get("needs_user")]
    assert asking and asking[0]["kind"] == "concept"
    artifact = app.ledger.get(snapshot["concept"]["candidates"][0]["artifact_id"])
    assert MARK_EXPLORATORY in app.ledger.marks(artifact.id)
    assert MARK_PRIME not in app.ledger.marks(artifact.id)


def test_writing_proposal_gets_a_written_concept_artifact(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _script(app, concept=WRITING_PLAN, make=WRITING_MAKE)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    candidate = body["concept"]["candidates"][0]
    assert candidate["medium"] == "writing"
    assert candidate["kind"] == "sample passage"
    artifact = app.ledger.get(candidate["artifact_id"])
    assert artifact.media_type == "text/plain"
    assert b"drowned valley" in app.ledger.bytes_of(artifact.id)


def test_concept_state_survives_restart(tmp_path):
    root = tmp_path / "verdell"
    app = VerdellApp(root)
    _conversation, record = _proposal(app)
    _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    candidate_id = app.concepts.current_candidates(app.concepts.for_project(project_id).id)[0].id
    restarted = VerdellApp(root)
    phase = restarted.concepts.for_project(project_id)
    assert phase is not None and phase.status == "presenting"
    current = restarted.concepts.current_candidates(phase.id)
    assert current and current[0].id == candidate_id
    assert not restarted.concepts.production_eligible(project_id)


def test_approved_concept_becomes_prime_rejected_does_not(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    two = {
        "exploring": "Two directions are still abstract.",
        "rationale": "Comparison is the point.",
        "artifacts": [
            {**VISUAL_PLAN["artifacts"][0], "key": "a", "title": "Concept A — found object"},
            {**VISUAL_PLAN["artifacts"][0], "key": "b", "title": "Concept B — neon kiosk",
             "kind": "style frame", "purpose": "Whether a brighter take is better"},
        ],
    }
    _script(app, concept=two)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    phase = app.concepts.for_project(project_id)
    a, b = app.concepts.current_candidates(phase.id)
    decided = client.post(f"/v1/product/projects/{project_id}/concept", json={
        "action": "approve", "candidate_ids": [a.id],
    })
    assert decided.status_code == 200, decided.text
    assert decided.json()["concept"]["status"] == "established"
    assert decided.json()["objective"]["title"] == PLAN["objective"]["title"]
    assert app.concepts.production_eligible(project_id)
    assert app.ledger.marks(a.artifact_id).get(MARK_PRIME)
    assert app.ledger.get(a.artifact_id).status is ArtifactStatus.ACCEPTED
    assert MARK_PRIME not in app.ledger.marks(b.artifact_id)
    assert app.ledger.get(b.artifact_id).status is ArtifactStatus.REJECTED
    canon = [e for e in app.canon.list(project_id) if e.status == "accepted"]
    assert any("concept" in e.title.lower() or "direction" in e.title.lower() for e in canon)
    creative = app.projects.creative(project_id)
    assert creative["concept"]["established"] is True
    assert a.artifact_id in creative["concept"]["artifact_ids"]
    assert b.artifact_id not in creative["concept"]["artifact_ids"]
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["current_objective"]["title"] == PLAN["objective"]["title"]
    assert snapshot["workbench"]
    primes = {p.id for p in app.ledger.marked(project_id, MARK_PRIME)}
    assert a.artifact_id in primes and b.artifact_id not in primes


def test_reroll_with_direction_preserves_requested_qualities(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    seen = _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    first = app.concepts.current_candidates(app.concepts.for_project(project_id).id)[0]
    rolled = client.post(f"/v1/product/projects/{project_id}/concept", json={
        "action": "reroll", "direction": "keep the silhouette, change the palette",
        "retain": "the silhouette",
    })
    assert rolled.status_code == 200, rolled.text
    assert app.concepts.get_candidate(first.id).status == "superseded"
    assert MARK_PRIME not in app.ledger.marks(first.artifact_id)
    phase = app.concepts.for_project(project_id)
    assert phase.status == "presenting"
    assert any("keep the silhouette" in d.get("text", "") for d in phase.direction)
    later = [row["message"] for row in seen if PLAN_MARKER in row["prompt"] or MAKE_MARKER in row["prompt"]]
    blob = "\n".join(later)
    assert "keep the silhouette" in blob.lower() or "silhouette" in blob.lower()
    assert "change the palette" in blob.lower() or "palette" in blob.lower()
    assert not app.concepts.production_eligible(project_id)


def test_existing_mature_projects_are_not_reset_into_concept_phase(tmp_path):
    app = _app(tmp_path)
    lumen = app.members.create(
        name="Lumen Vale", role="art director", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Hushed"}, tool_policy=ToolPolicy("inherit", frozenset()),
    )
    reed = app.members.create(
        name="Reed Hollow", role="writer", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Warm"}, tool_policy=ToolPolicy("inherit", frozenset()),
    )
    project = app.projects.create(
        title="Saltmarsh", brief="a tidal mystery",
        direction=AestheticDirection("strange", ("#24151c",), ()),
    )
    app.members.associate_project(project.id, lumen.id, role="art director", rationale="already here")
    app.members.associate_project(project.id, reed.id, role="writer", rationale="already here")
    assert app.concepts.for_project(project.id) is None
    assert app.concepts.production_eligible(project.id)
    client = TestClient(build_app(app.product))
    listed = client.get("/v1/product/projects").json()["projects"][0]
    assert listed["concept"] is None
    assert listed["current_objective"] is None
    _script(app)
    planned = client.post(f"/v1/product/projects/{project.id}/plan")
    assert planned.status_code == 200, planned.text
    assert planned.json()["objective"]["title"] == PLAN["objective"]["title"]
    assert app.concepts.for_project(project.id) is None


def test_explicit_plan_is_refused_while_concepting(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    planned = client.post(f"/v1/product/projects/{project_id}/plan").json()
    assert planned["objective"] is None
    assert planned.get("concept", {}).get("status") == "presenting" or app.workbench.current_objective(project_id) is None
    assert app.workbench.current_objective(project_id) is None


def test_running_a_work_piece_is_refused_until_concept_is_established(tmp_path):
    app = _app(tmp_path)
    lumen = app.members.create(
        name="Lumen Vale", role="art director", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Hushed"}, tool_policy=ToolPolicy("inherit", frozenset()),
    )
    reed = app.members.create(
        name="Reed Hollow", role="writer", default_route_id="",
        identity={IdentityKind.TEMPERAMENT: "Warm"}, tool_policy=ToolPolicy("inherit", frozenset()),
    )
    project = app.projects.create(
        title="Memory Vendor", brief="memories",
        direction=AestheticDirection("Melancholy.", (), ()),
    )
    app.members.associate_project(project.id, lumen.id, role="art director", rationale="mood")
    app.members.associate_project(project.id, reed.id, role="writer", rationale="slips")
    app.concepts.start(project_id=project.id, proposal_id="")
    app.workbench.install(
        project_id=project.id, title="Establish the Memory Vendor",
        intent="Make the machine feel real.",
        criteria=("the machine's visual identity is defined", "one memory exists"),
        pieces=(
            WorkPieceDraft(key="identity", title="Define the look", description="Face of the machine.",
                           owner_id=lumen.id, artifact_expectation="visual direction"),
            WorkPieceDraft(key="memory", title="Write a slip", description="One memory.",
                           owner_id=reed.id, artifact_expectation="a slip"),
        ),
        member_ids=frozenset({lumen.id, reed.id}),
    )
    client = TestClient(build_app(app.product))
    piece = app.workbench.list_project_pieces(project.id)[0]
    refused = client.post(f"/v1/product/projects/{project.id}/pieces/{piece.id}/run")
    assert refused.status_code == 409
    assert "concept" in refused.json()["detail"].lower()


def test_concept_generation_failure_is_not_needs_you(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _script(app, fail_concept=True)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    project_id = body["project_id"]
    assert app.projects.get(project_id)
    phase = app.concepts.for_project(project_id)
    assert phase.status == "failed"
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    asking = [i for i in snapshot["needs_you"] if i.get("needs_user")]
    assert asking == []
    assert app.workbench.current_objective(project_id) is None
    policy = policy_for("balanced")
    step = next_step(policy, attempts=1, failure=classify_failure("the model's answers kept coming back unusable"),
                     handoff_available=False)
    assert step != NEEDS_YOU


def test_approve_does_not_ask_a_second_permission_to_concept(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    kinds = {i["kind"] for i in snapshot["needs_you"] if i.get("needs_user")}
    assert "start" not in kinds
    assert body["concept"]["status"] == "presenting"
    assert "concept" in kinds


def test_natural_language_reroll_on_the_project_conversation(tmp_path):
    app = _app(tmp_path)
    conversation, record = _proposal(app)
    seen = _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    reply = client.post("/v1/product/messages", json={
        "session_id": project_id, "project_id": project_id,
        "text": "re-roll with: keep the silhouette, change the palette",
    })
    assert reply.status_code == 200, reply.text
    assert reply.json()["concept"]["status"] == "presenting"
    blob = "\n".join(row["message"] for row in seen)
    assert "silhouette" in blob.lower()
    assert app.conversations.get(conversation.id).project_id == project_id


def _image_studio(app, *, inventory=None, produce=None):
    calls = []
    app.product.concepting._inventory = list(inventory or (NATIVE_WRITE, CODEX_IMAGE, SVG_FALLBACK))

    def produce_image(*, prompt, references, capability, edit=False):
        calls.append({"prompt": prompt, "references": list(references), "capability": capability.id, "edit": edit})
        if produce is not None:
            return produce(prompt=prompt, references=references, capability=capability, edit=edit)
        return {"data": TINY_PNG, "media_type": "image/png",
                "extra": {"runtime_provider": capability.backend or "openai-codex"}}

    app.product.concepting._produce_image = produce_image
    return calls


def test_visual_concept_uses_image_capable_craft_not_svg(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    calls = _image_studio(app)
    _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    candidate = body["concept"]["candidates"][0]
    artifact = app.ledger.get(candidate["artifact_id"])
    assert artifact.media_type == "image/png"
    assert artifact.kind == "image"
    assert MARK_EXPLORATORY in app.ledger.marks(artifact.id)
    extra = app.ledger.provenance(artifact.id).extra
    assert extra["capability"] == CODEX_IMAGE.id
    assert extra["producer"] == CODEX_IMAGE.id
    assert extra.get("fidelity_drop") is not True
    assert calls and "openai-codex" in calls[0]["capability"]
    assert candidate.get("file", {}).get("kind") == "image"
    assert not app.concepts.production_eligible(body["project_id"])


def test_writing_concept_is_not_routed_through_image_tooling(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    calls = _image_studio(app)
    _script(app, concept=WRITING_PLAN, make=WRITING_MAKE)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    candidate = body["concept"]["candidates"][0]
    artifact = app.ledger.get(candidate["artifact_id"])
    assert candidate["medium"] == "writing"
    assert artifact.media_type == "text/plain"
    assert calls == []
    extra = app.ledger.provenance(artifact.id).extra
    assert extra["capability"] == NATIVE_TEXT


def test_gameplay_interaction_selects_prototype_path(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    made = []
    app.product.concepting._inventory = [NATIVE_WRITE, CODEX_IMAGE, SVG_FALLBACK, PROTO_CAP]

    def produce_prototype(*, item, capability, retain, direction):
        made.append({"item": item["title"], "capability": capability.id})
        return {"data": b"extends Node2D\n", "media_type": "text/plain", "kind": "scene",
                "title": item["title"], "extra": {"craft": capability.craft}}

    app.product.concepting._produce_prototype = produce_prototype
    _script(app, concept=GAMEPLAY_PLAN)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    candidate = body["concept"]["candidates"][0]
    artifact = app.ledger.get(candidate["artifact_id"])
    assert made and made[0]["capability"] == GODOT_PROTOTYPE
    assert candidate["kind"] == "interaction proof"
    extra = app.ledger.provenance(artifact.id).extra
    assert extra["capability"] == GODOT_PROTOTYPE
    assert extra["craft"] == "godot_2d_gameplay_engineer"
    assert not app.concepts.production_eligible(body["project_id"])


def test_external_image_is_registered_as_a_normal_concept_candidate(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _image_studio(app)
    _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    project_id = body["project_id"]
    candidate = body["concept"]["candidates"][0]
    artifact = app.ledger.get(candidate["artifact_id"])
    assert artifact.project_id == project_id
    assert artifact.status is ArtifactStatus.PROPOSED
    assert MARK_PRIME not in app.ledger.marks(artifact.id)
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    assert snapshot["concept"]["candidates"][0]["artifact_id"] == artifact.id
    assert snapshot["concept"]["candidates"][0]["producer"] == CODEX_IMAGE.id


def test_directed_reroll_passes_prior_artifact_and_direction_to_image_craft(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    calls = _image_studio(app)
    _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    first = app.concepts.current_candidates(app.concepts.for_project(project_id).id)[0]
    rolled = client.post(f"/v1/product/projects/{project_id}/concept", json={
        "action": "reroll", "direction": "make the costume less futuristic",
        "retain": "this character and silhouette",
        "candidate_ids": [first.id],
    })
    assert rolled.status_code == 200, rolled.text
    assert len(calls) == 2
    later = calls[1]
    assert later["edit"] is True
    assert any(first.artifact_id in path for path in later["references"])
    blob = later["prompt"].lower()
    assert "silhouette" in blob
    assert "less futuristic" in blob or "costume" in blob
    second = app.concepts.current_candidates(app.concepts.for_project(project_id).id)[0]
    relations = app.ledger.relations(second.artifact_id)
    assert any(row["kind"] == RelationKind.VARIANT_OF.value and first.artifact_id in (row["to_artifact_id"], row["from_artifact_id"])
               for row in relations)
    assert not app.concepts.production_eligible(project_id)


def test_image_concept_approval_still_promotes_prime_and_blocks_until_then(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _image_studio(app)
    _script(app)
    client = TestClient(build_app(app.product))
    project_id = _approve(client, record).json()["project_id"]
    assert not app.concepts.production_eligible(project_id)
    candidate = app.concepts.current_candidates(app.concepts.for_project(project_id).id)[0]
    decided = client.post(f"/v1/product/projects/{project_id}/concept", json={"action": "approve"})
    assert decided.status_code == 200, decided.text
    assert decided.json()["concept"]["status"] == "established"
    assert app.concepts.production_eligible(project_id)
    assert app.ledger.marks(candidate.artifact_id).get(MARK_PRIME)
    assert app.ledger.get(candidate.artifact_id).status is ArtifactStatus.ACCEPTED
    canon = [e for e in app.canon.list(project_id) if e.status == "accepted"]
    assert any("concept" in e.title.lower() or "direction" in e.title.lower() for e in canon)


def test_image_provider_failure_follows_the_autonomy_ladder(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)

    def boom(*, prompt, references, capability, edit=False):
        raise RuntimeError("rate limit 429: quota exhausted, try again")

    _image_studio(app, produce=boom)
    _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    project_id = body["project_id"]
    phase = app.concepts.for_project(project_id)
    snapshot = client.get("/v1/product/projects").json()["projects"][0]
    credentials = [i for i in snapshot["needs_you"] if i.get("kind") in {"credential", "blocked"} and i.get("needs_user")]
    assert credentials == []
    assert app.workbench.current_objective(project_id) is None
    assert not app.concepts.production_eligible(project_id)
    if phase.status == "presenting":
        extra = app.ledger.provenance(body["concept"]["candidates"][0]["artifact_id"]).extra
        assert extra["capability"] == FALLBACK_SVG
        assert extra["fidelity_drop"] is True
    else:
        assert phase.status == "failed"


def test_lower_fidelity_svg_fallback_is_not_silent(tmp_path):
    app = _app(tmp_path)
    _conversation, record = _proposal(app)
    _image_studio(app, inventory=(NATIVE_WRITE, DOWN_IMAGE, SVG_FALLBACK))
    _script(app)
    client = TestClient(build_app(app.product))
    body = _approve(client, record).json()
    candidate = body["concept"]["candidates"][0]
    extra = app.ledger.provenance(candidate["artifact_id"]).extra
    assert extra["capability"] == FALLBACK_SVG
    assert extra["fidelity_drop"] is True
    assert extra["preferred_capability"] == DOWN_IMAGE.id
    assert "not equivalent" in (extra.get("fidelity_note") or "").lower()
    assert candidate.get("fidelity_drop") is True
    assert "not equivalent" in (candidate.get("fidelity_note") or "").lower()
