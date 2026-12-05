"""Rules that answer on their own. Ported from the removed Jev tests: the rule or the model classifier is what is left."""

from __future__ import annotations

import json

import pytest

from verdell.app import VerdellApp
from verdell.application.concepts import CANDIDATE
from verdell.application.proposals import ProposedMember
from verdell.autonomy import classify_failure
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.executions import WorkKind
from verdell.identity import VERDELL_ID
from verdell.projects import AestheticDirection
from verdell.workbench import WorkPieceDraft


@pytest.fixture()
def app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


class Generative:
    """Stands in for the conversation-route classifier and counts how often it is woken."""

    def __init__(self, kind: str = "chat") -> None:
        self.kind, self.calls = kind, 0

    def __call__(self, **_kwargs):
        self.calls += 1
        return json.dumps({"kind": self.kind}), {}


def proposal(app):
    conversation = app.conversations.open(project_id="idea-x", member_id=VERDELL_ID)
    return app.proposals.record(
        conversation_id=conversation.id, session_id="idea-x", title="Memory Vendor",
        summary="A roadside machine that dispenses memories.", direction="Melancholy and inviting.",
        members=(ProposedMember("Lumen Vale", "art director", "Hushed", "Holds the melancholy."),
                 ProposedMember("Reed Hollow", "narrative designer", "Warm", "Writes the memories.")),
        approach=("Settle the mood.",))


def concept_phase(app):
    project = app.projects.create(title="C", brief="b", direction=AestheticDirection("d", (), ()))
    phase = app.concepts.start(project_id=project.id)
    app.concepts.update(phase.id, status=CANDIDATE)
    return app.concepts.get(phase.id)


def test_obvious_proposal_messages_are_answered_without_a_model(app):
    generative = Generative()
    app.runner.complete_once = generative
    found = proposal(app)
    classify = app.product.crystallizer._classify
    assert classify(found, "yes please", deferred=False) == ("approve", "")
    assert classify(found, "reroll it", deferred=False) == ("reroll", "")
    assert classify(found, "reroll: more 60s poster", deferred=False)[0] == "direction"
    assert generative.calls == 0


def test_an_unclear_proposal_message_goes_to_the_model_classifier_once(app):
    generative = Generative("edit")
    app.runner.complete_once = generative
    assert app.product.crystallizer._classify(proposal(app), "rename it to Vendor of Memory",
                                             deferred=False) == ("edit", "")
    assert generative.calls == 1


def test_concept_words_are_answered_without_a_model_and_name_their_concept(app):
    generative = Generative()
    app.runner.complete_once = generative
    kind, _, _, labels = app.product.concepting._classify(concept_phase(app), "concept B")
    assert (kind, labels) == ("approve", ["B"]) and generative.calls == 0


@pytest.mark.parametrize("error,expected", [("429 rate limit exceeded", "transient"), ("401 unauthorized", "credential"),
                                            ("model not found", "config"), ("", "budget"),
                                            ("something odd happened in the pipeline", "other")])
def test_failures_are_named_by_the_substring_rules(error, expected):
    assert classify_failure(error) == expected


def test_a_long_report_is_filed_by_the_length_rule(app):
    route = app.routes.create(label="r", provider="custom", model="m", base_url_env="U", credential_env="K")
    iris = app.members.create(name="Iris", role="writer", default_route_id=route.id,
                              identity={IdentityKind.PHILOSOPHY: "p"},
                              tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", (), ()))
    objective = app.workbench.install(
        project_id=project.id, title="Obj", intent="make it",
        criteria=("A scene exists in the project", "It matches the aim"),
        pieces=(WorkPieceDraft(key="a", title="Write", description="write it", owner_id=iris.id,
                               artifact_expectation="a scene"),
                WorkPieceDraft(key="b", title="Polish", description="polish it", owner_id=iris.id,
                               artifact_expectation="polish", depends_on=("a",))), member_ids=frozenset({iris.id}))
    piece = app.workbench.list_pieces(objective.id)[0]
    record = app.executions.create(project_id=project.id, member_id=iris.id, objective_id="", handoff_id="",
                                   tool_policy={}, workspace=str(project.workspace), kind=WorkKind.PIECE.value,
                                   title=piece.title, piece_id=piece.id)
    report = "I outlined what the scene could be and what I would do next. " * 12
    assert len(app.work._harvest(record, report)) == 1
