"""Conversational project crystallization through the real runner on simulation routes.

A coherent creative seed gets Verdell's read at once and an informed proposal after research — never an interview.
Casual conversation never proposes. Reroll changes the take; direction reworks it; approval keeps everything.
"""

from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from tests.creative_doubles import FakeBrowser
from tests.integration.studio_script import (
    SYNTHESIS, concept_make_json, concept_plan_json, has_image, looking, marker_of, proposal_json, route, user_of,
)
from verdell.application.concepting import MAKE_MARKER, PLAN_MARKER
from verdell.application.crystallization import CLASSIFY_MARKER, REFINE_MARKER
from verdell.application.http import build_app
from verdell.application.planning import PLANNING_MARKER
from verdell.artifacts.ledger import MARK_PRIME, MARK_REFERENCE
from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.creative.genesis import MARKERS
from verdell.identity import VERDELL_ID, VERDELL_NAME
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, text

SEED = "I want to create a 2D sidescroller game with weighty melee combat and a psychedelic aesthetic"

REST_PLAN = {
    "objective": {
        "title": "The first enemy, readable and alive",
        "intent": "One enemy whose attack can be read, dodged and felt.",
        "completion_criteria": ["the enemy sprite sheet exists", "a greybox room runs the encounter"],
    },
    "work_pieces": [
        {"key": "sheet", "title": "Draw the first enemy sheet", "description": "Silhouette first.",
         "owner": "Wes Moscoso", "artifact_expectation": "a sprite sheet", "depends_on": []},
        {"key": "room", "title": "Build the greybox encounter", "description": "One room in Godot.",
         "owner": "Cass Morvaine", "artifact_expectation": "a playable scene", "depends_on": ["sheet"]},
    ],
}


def studio(request: dict) -> dict:
    marker = marker_of(request)
    message = user_of(request)
    if marker == MARKERS["seed reading"]:
        latest = message.rsplit("Chris's latest message:", 1)[-1].lower()
        stopped = "stopped before it finished" in message and "pick it up" in latest
        if "sidescroller" in latest or "vending machine" in latest or stopped:
            return text(json.dumps({
                "kind": "seed", "reason": "a medium plus defining qualities",
                "brief": latest.strip(), "visual": True, "web_research": "",
                "first_read": "The collision is punishing weight inside a world that won't hold still. I'm going to "
                              "look for references and come back with a proposal.",
                "question": ""}))
        return text(json.dumps({"kind": "chat", "reason": "conversation"}))
    if marker == MARKERS["brief constraints"]:
        return text(json.dumps({"constraints": [{"text": "weighty melee combat", "kind": "must"},
                                                {"text": "3D", "kind": "avoid"}]}))
    if marker == MARKERS["search plan"]:
        return text(json.dumps({"creative": True, "obvious": ["psychedelic game art"], "probes": [
            {"query": "split fountain concert poster", "seeking": "palette", "role": "anchor"},
            {"query": "shadow puppet giant", "seeking": "silhouette", "role": "wildcard", "bridge": "threat scale"}]}))
    if marker == MARKERS["grid inspection"]:
        return text(looking(request))
    if marker == MARKERS["synthesis"]:
        ids = re.findall(r"id (art_[0-9a-f]{16})", message)
        return text(SYNTHESIS.replace("PRIME_PLACEHOLDER", ids[0] if ids else "nothing"))
    if marker == MARKERS["direction"]:
        ids = re.findall(r"(art_[0-9a-f]{16})", message)
        return text(json.dumps({"keep": ids[:1], "remove": ids[1:2], "strangeness": 0,
                                "direction": "1960s acid concert posters: split-fountain colour, hand lettering; "
                                             "no fractal DMT geometry", "preserve": "the weighty melee combat"}))
    if marker == MARKERS["proposal"]:
        if "CHRIS'S DIRECTION" in message:
            return text(proposal_json("Fillmore of the Fallen", [("Wes Moscoso", "poster-language art director"),
                                                                 ("Cass Morvaine", "Godot game builder")],
                                      first="The first poster-lit arena"))
        if "This is a REROLL" in message:
            return text(proposal_json("The Sediment Remembers", [("Drev Pallac", "level architect"),
                                                                 ("Ysolde Crane", "concept and animation artist")],
                                      first="One room, one death that stays"))
        return text(proposal_json("Rites of the Hollow Procession", [
            ("Sable Ferch", "combat systems architect"), ("Orienne Vask", "concept and animation artist"),
            ("Cass Morvaine", "Godot game builder")], first="The first enemy, readable and alive",
            proposition="The psychedelic visuals are the hitbox."))
    if marker == CLASSIFY_MARKER:
        lowered = message.lower()
        if "acid poster" in lowered:
            return text(json.dumps({"kind": "direction"}))
        return text(json.dumps({"kind": "chat"}))
    if marker == REFINE_MARKER:
        return text(json.dumps({"changed": False}))
    if marker == PLAN_MARKER:
        return text(concept_plan_json(title="Poster-lit first enemy", kind="style frame",
                                      medium="visual", form="svg", owner="Wes Moscoso"))
    if marker == MAKE_MARKER:
        return text(concept_make_json(title="Poster-lit first enemy", form="svg"))
    if marker == PLANNING_MARKER:
        return text(json.dumps(REST_PLAN))
    blob = json.dumps(request).lower()
    if "what did we just decide" in blob:
        return text("We decided to make Rites of the Hollow Procession — psychedelic visuals that are the hitbox.")
    if "hello" in blob or "just testing" in blob:
        return text("Hello. I'm Verdell — what's on your mind?")
    if "saltmarsh" in blob:
        return text("Holding Saltmarsh in context: the tide stays strange.")
    return text("I'm Verdell, and I heard you.")


def _setup(app, provider, *, env: str, looking_route: bool = False):
    route(app, provider, role="conversation", label=f"{env}-talk", model=f"{env}-talk", env=f"V_{env}_TALK")
    if looking_route:
        route(app, provider, role="vision", label=f"{env}-eye", model=f"{env}-eye", env=f"V_{env}_EYE")
    app.product.crystallizer.run_inline = True
    app.product.concepting.run_inline = True
    return TestClient(build_app(app.product))


def test_casual_chat_does_not_propose_or_create_a_project(app):
    provider = ScriptedProvider("sim-casual", studio)
    try:
        client = _setup(app, provider, env="CASUAL")
        hello = client.post("/v1/product/messages", json={"session_id": "idea-casual", "text": "hello"})
        assert hello.status_code == 200, hello.text
        assert "proposal" not in hello.json()
        assert hello.json()["member_name"] == VERDELL_NAME
        testing = client.post("/v1/product/messages", json={
            "session_id": "idea-casual", "text": "I was just testing whether you could talk."})
        assert testing.status_code == 200, testing.text
        assert "proposal" not in testing.json()
        assert "crystallizing" not in testing.json()
        assert app.projects.list() == []
        view = client.get("/v1/product/sessions/idea-casual").json()
        assert view["proposal"] is None and view["crystallizing"] is None
        assert view["needs_you"] == []
        assert [m["role"] for m in view["messages"]] == ["user", "assistant", "user", "assistant"]
    finally:
        provider.close()


def test_a_seed_gets_a_read_and_a_researched_proposal_not_an_interview(app):
    provider = ScriptedProvider("sim-seed", studio)
    browser = FakeBrowser()
    try:
        client = _setup(app, provider, env="SEED", looking_route=True)
        app.product.crystallizer.browser_factory = browser
        first = client.post("/v1/product/messages", json={"session_id": "idea-melee", "text": SEED})
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["member_name"] == VERDELL_NAME
        assert "?" not in body["reply"], "a seed is answered with a read, not questions"
        assert "look for references" in body["reply"]
        proposal = body["proposal"]
        assert proposal["name"] == "Rites of the Hollow Procession"
        assert proposal["proposition"] == "The psychedelic visuals are the hitbox."
        assert proposal["first_objective"]["title"] == "The first enemy, readable and alive"
        assert {m["name"] for m in proposal["collective"]} == {"Sable Ferch", "Orienne Vask", "Cass Morvaine"}
        assert all(m["tension"] and m["specialty"] for m in proposal["collective"])
        assert proposal["production"]
        # Looking: two Google Images searches, each grid seen as an image, two picks each (the undrawn number dropped).
        assert browser.queries == ["split fountain concert poster", "shadow puppet giant"] and browser.stopped
        assert proposal["research"]["looked_at"] == 2
        references = proposal["artifacts"]
        assert len(references) == 4
        assert all(r["source"] == "Google Images" and r["provenance"]["query"] for r in references)
        assert all(r["contribution"] and r["hypothesis"] for r in references)
        assert sum(1 for r in references if r["prime"]) == 1
        assert references[0]["prime"] and references[0]["prime_reason"]
        vision_requests = [r for r in provider.chat_requests() if marker_of(r) == MARKERS["grid inspection"]]
        assert len(vision_requests) == 2 and all(has_image(r) for r in vision_requests)
        # The direction and its palette: only renderable swatches survive.
        assert proposal["aesthetic"]["camera"].startswith("Locked")
        assert [s["hex"] for s in proposal["aesthetic"]["swatches"]] == ["#0A0A0E", "#E8198B", "#1AECDB"]
        assert {c["kind"] for c in proposal["constraints"]} == {"must", "avoid"}
        assert "project_id" not in body and app.projects.list() == []
        view = client.get("/v1/product/sessions/idea-melee").json()
        assert view["proposal"]["id"] == proposal["id"] and view["needs_you"][0]["kind"] == "proposal"
        # No provider, model or tool names on the card.
        card = json.dumps(proposal).lower()
        assert "seed-talk" not in card and "seed-eye" not in card and "hermes" not in card

        # Reroll: a different take, the old proposal set aside, its references not carried into the new one.
        rolled = client.post("/v1/product/reroll", json={"session_id": "idea-melee", "proposal_id": proposal["id"]})
        assert rolled.status_code == 200, rolled.text
        current = client.get("/v1/product/sessions/idea-melee").json()["proposal"]
        assert current["id"] != proposal["id"] and current["name"] == "The Sediment Remembers"
        assert app.proposals.get(proposal["id"]).status == "rerolled"
        assert not ({r["id"] for r in current["artifacts"]} & {r["id"] for r in references})

        # Direction in conversation: classified, resolved against the references, applied.
        steered = client.post("/v1/product/messages", json={
            "session_id": "idea-melee", "text": "More 60s acid poster, less DMT geometry."})
        assert steered.status_code == 200, steered.text
        directed = steered.json()["proposal"]
        assert directed["name"] == "Fillmore of the Fallen"
        compose = [user_of(r) for r in provider.chat_requests() if marker_of(r) == MARKERS["proposal"]][-1]
        assert "1960s acid concert posters" in compose and "the weighty melee combat" in compose
        plans = [user_of(r) for r in provider.chat_requests() if marker_of(r) == MARKERS["search plan"]]
        assert "Already searched on earlier attempts" in plans[-1]
        kept_id = current["artifacts"][0]["id"]
        assert kept_id in {r["id"] for r in directed["artifacts"]}, "a reference Chris praised is kept"
        assert current["artifacts"][1]["id"] not in {r["id"] for r in directed["artifacts"]}

        # Approval: project, Collective, references and Prime Artifacts, direction, conversation, plan.
        approved = client.post("/v1/product/approve", json={"session_id": "idea-melee", "proposal_id": directed["id"]})
        assert approved.status_code == 200, approved.text
        project_id = approved.json()["project_id"]
        project = app.projects.get(project_id)
        assert project.title == "Fillmore of the Fallen"
        assert project.direction.palette == ("#0A0A0E", "#E8198B", "#1AECDB")
        creative = app.projects.creative(project_id)
        assert creative["brief"] and creative["aesthetic"]["summary"]
        approved_ids = {r["artifact_id"] for r in creative["references"]}
        assert approved_ids == {r["id"] for r in directed["artifacts"]}
        in_project = {a.id for a in app.ledger.list_project(project_id)}
        assert approved_ids <= in_project
        assert not ({r["id"] for r in references} & in_project), "discarded research stays with the idea"
        primes = {a.id for a in app.ledger.marked(project_id, MARK_PRIME)}
        assert primes and primes <= approved_ids
        assert approved_ids <= {a.id for a in app.ledger.marked(project_id, MARK_REFERENCE)}
        names = [m.name for m in app.members.list_project(project_id)]
        assert names == ["Wes Moscoso", "Cass Morvaine"]
        wes = app.members.by_name("Wes Moscoso")
        assert wes.identity[IdentityKind.AESTHETIC] and "Disagrees" in wes.identity[IdentityKind.DIRECTIVES]
        bound = app.conversations.for_member(project_id, VERDELL_ID)
        assert bound is not None and bound.project_id == project_id
        history = client.get(f"/v1/product/sessions/{project_id}").json()["messages"]
        assert history[0]["content"] == SEED
        snapshot = next(p for p in client.get("/v1/product/projects").json()["projects"] if p["id"] == project_id)
        assert snapshot["current_objective"] is None
        assert snapshot["concept"]["status"] == "presenting"
        assert snapshot["aesthetic"]["summary"] and snapshot["proposition"]
        assert any(card["prime"] and card["prime_reason"] for card in snapshot["artifacts"])
        established = client.post(f"/v1/product/projects/{project_id}/concept", json={"action": "approve"})
        assert established.status_code == 200, established.text
        snapshot = next(p for p in client.get("/v1/product/projects").json()["projects"] if p["id"] == project_id)
        assert snapshot["current_objective"]["title"] == REST_PLAN["objective"]["title"]
        planning = [user_of(r) for r in provider.chat_requests() if marker_of(r) == PLANNING_MARKER]
        assert "The first objective Chris approved" in planning[-1] and "Prime Artifacts" in planning[-1]

        # Downstream: Verdell's and members' context carry the approved direction and the Prime Artifacts by id.
        follow = client.post("/v1/product/messages", json={
            "session_id": project_id, "project_id": project_id, "text": "What did we just decide to make?"})
        assert follow.status_code == 200, follow.text
        chat = json.dumps(provider.chat_requests()[-1])
        assert "The creative direction approved with this project" in chat
        assert next(iter(primes)) in chat
        member_prompt = app.work.member_prompt(wes, project, app.work.autonomy(project_id), workspace=project.workspace,
                                               roots=(), background=True)
        assert "Prime Artifacts" in member_prompt and "verdell_look" in member_prompt
        assert "#E8198B" in member_prompt
    finally:
        provider.close()


def test_keep_talking_does_not_nag_on_the_next_turn(app):
    provider = ScriptedProvider("sim-defer", studio)
    try:
        client = _setup(app, provider, env="DEFER")
        first = client.post("/v1/product/messages", json={"session_id": "idea-defer", "text": SEED})
        assert first.status_code == 200, first.text
        proposal = first.json().get("proposal")
        assert proposal, first.json()
        assert proposal["research"]["note"], "switched-off research is said, not faked"
        deferred = client.post("/v1/product/defer", json={"session_id": "idea-defer", "proposal_id": proposal["id"]})
        assert deferred.status_code == 200, deferred.text
        nxt = client.post("/v1/product/messages", json={
            "session_id": "idea-defer", "text": "Tell me more about the light on its wings."})
        assert nxt.status_code == 200, nxt.text
        assert "proposal" not in nxt.json()
        view = client.get("/v1/product/sessions/idea-defer").json()
        assert view["proposal"] is None and view["needs_you"] == []
        assert view["messages"][-1]["role"] == "assistant"
        # Verdell still knows where the idea stands, without re-sending it.
        last = json.dumps(provider.chat_requests()[-1])
        assert "Where this idea stands" in last and "Rites of the Hollow Procession" in last
        assert app.projects.list() == []
    finally:
        provider.close()


def test_selected_project_does_not_trigger_a_new_project_proposal(app):
    provider = ScriptedProvider("sim-inside", studio)
    try:
        client = _setup(app, provider, env="INSIDE")
        iris = app.members.create(
            name="Iris Vale", role="concept artist", default_route_id="",
            identity={IdentityKind.PHILOSOPHY: "Shape first."},
            tool_policy=ToolPolicy("iris-concept", frozenset({Capability.WORKSPACE_READ, Capability.ARTIFACT_SUBMIT})))
        project = app.projects.create(title="Saltmarsh", brief="a tidal mystery",
                                      direction=AestheticDirection("strange", ("#24151c",), ()))
        app.projects.add_objective(project_id=project.id, title="Stage 1", description="Draw the walker.",
                                   assigned_member_id=iris.id,
                                   contract=ArtifactContract(purpose="concept", checks=("svg.well_formed",),
                                                             media_type="image/svg+xml"))
        before = len(app.projects.list())
        reply = client.post("/v1/product/messages", json={
            "session_id": project.id, "project_id": project.id, "text": SEED})
        assert reply.status_code == 200, reply.text
        assert "proposal" not in reply.json() and reply.json()["project_id"] == project.id
        assert len(app.projects.list()) == before
        assert not any(marker_of(r) == MARKERS["seed reading"] for r in provider.chat_requests())
    finally:
        provider.close()


def test_malformed_seed_reading_stays_ordinary_conversation(app):
    def garbage(request):
        if marker_of(request):
            return text("I would love to make this a project now {{{ not json")
        return text("A roadside machine of memories. Let's keep talking about the light.")

    provider = ScriptedProvider("sim-bad", garbage)
    try:
        client = _setup(app, provider, env="BAD")
        reply = client.post("/v1/product/messages", json={"session_id": "idea-bad", "text": SEED})
        assert reply.status_code == 200, reply.text
        assert "proposal" not in reply.json()
        assert "roadside" in reply.json()["reply"].lower()
        assert app.projects.list() == [] and app.proposals.list_awaiting() == []
    finally:
        provider.close()


def test_one_failed_search_costs_that_search_not_the_proposal(app):
    provider = ScriptedProvider("sim-onefail", studio)
    try:
        client = _setup(app, provider, env="ONEFAIL", looking_route=True)
        app.product.crystallizer.browser_factory = FakeBrowser(fail_on="split fountain")
        reply = client.post("/v1/product/messages", json={"session_id": "idea-onefail", "text": SEED})
        assert reply.status_code == 200, reply.text
        proposal = reply.json()["proposal"]
        assert proposal["research"]["queries"] == ["shadow puppet giant"]
        assert len(proposal["artifacts"]) == 2
    finally:
        provider.close()


def test_failed_crystallization_says_so_and_keeps_the_idea(app):
    def broken_composer(request):
        if marker_of(request) == MARKERS["proposal"]:
            return text("not a proposal {{{")
        return studio(request)

    provider = ScriptedProvider("sim-fail", broken_composer)
    try:
        client = _setup(app, provider, env="FAIL")
        reply = client.post("/v1/product/messages", json={"session_id": "idea-fail", "text": SEED})
        assert reply.status_code == 200, reply.text
        view = client.get("/v1/product/sessions/idea-fail").json()
        run = app.proposals.latest_run(app.conversations.for_member("idea-fail", VERDELL_ID).id)
        assert run["status"] == "failed"
        assert view["proposal"] is None and view["crystallizing"] is None
        assert "Your idea is kept" in view["messages"][-1]["content"]
        assert "art_" not in view["messages"][-1]["content"]
    finally:
        provider.close()


def test_new_idea_session_is_not_bound_to_a_previous_project(app):
    provider = ScriptedProvider("sim-new", studio)
    try:
        client = _setup(app, provider, env="NEW")
        project = app.projects.create(title="Saltmarsh", brief="a tidal mystery",
                                      direction=AestheticDirection("strange", ("#24151c",), ()))
        bound = client.post("/v1/product/messages", json={"session_id": project.id, "project_id": project.id,
                                                          "text": "hello"})
        assert bound.status_code == 200, bound.text
        fresh = client.post("/v1/product/messages", json={"session_id": "idea-fresh", "text": "hello"})
        assert fresh.status_code == 200, fresh.text
        assert "project_id" not in fresh.json() and "proposal" not in fresh.json()
        one = client.get(f"/v1/product/sessions/{project.id}").json()["messages"]
        two = client.get("/v1/product/sessions/idea-fresh").json()["messages"]
        assert one[0]["content"] == "hello" and two[0]["content"] == "hello"
        assert len(one) == 2 and len(two) == 2
    finally:
        provider.close()


def test_research_interrupted_by_a_restart_is_said_and_picked_up_again(app):
    provider = ScriptedProvider("sim-restart", studio)
    try:
        client = _setup(app, provider, env="RESTART")
        conversation = app.conversations.open(project_id="idea-restart", member_id=VERDELL_ID)
        app.conversations.add_message(conversation.id, "user", SEED)
        app.conversations.add_message(conversation.id, "assistant", "Let me go and look.")
        # A run a dead process owned: recovery marks it interrupted and tells Chris.
        app.proposals.start_run(conversation_id=conversation.id, session_id="idea-restart", mode="seed")
        app.product.crystallizer.recover()
        run = app.proposals.latest_run(conversation.id)
        assert run["status"] == "interrupted"
        view = client.get("/v1/product/sessions/idea-restart").json()
        assert view["crystallizing"] is None and "interrupted" in view["messages"][-1]["content"]
        resumed = client.post("/v1/product/messages", json={"session_id": "idea-restart", "text": "Pick it up again."})
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["proposal"]["name"] == "Rites of the Hollow Procession"
    finally:
        provider.close()
