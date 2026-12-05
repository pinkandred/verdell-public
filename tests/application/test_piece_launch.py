"""Starting a work piece: one piece, one execution."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.autonomy import GUIDED
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection
from verdell.workbench import WorkPieceDraft


@pytest.fixture()
def app(tmp_path):
    return VerdellApp(tmp_path / "verdell")


class Fixture:
    def __init__(self, app, monkeypatch, *, stub_launch: bool = True):
        self.app = app
        route = app.routes.create(label="r", provider="custom", model="m", base_url_env="U", credential_env="K")
        self.iris = app.members.create(name="Iris", role="writer", default_route_id=route.id,
                                       identity={IdentityKind.PHILOSOPHY: "p"},
                                       tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))
        self.project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", (), ()))
        self.objective = app.workbench.install(
            project_id=self.project.id, title="Obj", intent="make it",
            criteria=("A scene exists in the project", "It matches the direction"),
            pieces=(WorkPieceDraft(key="a", title="Write the scene", description="write it", owner_id=self.iris.id,
                                   artifact_expectation="scene"),
                    WorkPieceDraft(key="b", title="Polish the scene", description="polish it", owner_id=self.iris.id,
                                   artifact_expectation="polish")), member_ids=frozenset({self.iris.id}))
        self.pieces = app.workbench.list_pieces(self.objective.id)
        app.product_settings.put_project_autonomy(self.project.id, GUIDED)
        self.launched = []
        if stub_launch:
            monkeypatch.setattr(app.work, "_launch", lambda record, **kw: self.launched.append(record.id))


def test_a_piece_is_not_started_twice_while_its_launch_is_pending(app, monkeypatch):
    fixture = Fixture(app, monkeypatch)
    piece = fixture.pieces[0]
    first = app.work._prepare_piece(piece.id, author="human:chris", autonomous=False)
    again = app.work._prepare_piece(piece.id, author="human:chris", autonomous=False)
    assert again().id == app.workbench.get_piece(piece.id).execution_id  # the second caller gets the same execution
    first()
    assert fixture.launched == [app.workbench.get_piece(piece.id).execution_id]
