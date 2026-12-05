from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.artifacts.models import ArtifactContract
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.executions import Author
from verdell.projects import AestheticDirection

PALETTE = ("#1b1f3b", "#e8e2d0", "#f2c14e")
CONTRACT = ArtifactContract(purpose="concept", requirements=("svg",),
                            checks=("svg.well_formed", "svg.viewbox", "svg.element:silhouette", "svg.palette_subset"),
                            media_type="image/svg+xml")
GOOD_SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><g id="silhouette">'
            b'<rect fill="#1b1f3b" width="10" height="10"/></g></svg>')
BAD_SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><g id="silhouette">'
           b'<rect fill="#ffffff" width="10" height="10"/></g></svg>')


class World:
    def __init__(self, app: VerdellApp) -> None:
        self.app = app
        self.route = app.routes.create(label="r-a", provider="custom", model="m-a", base_url_env="U_A", credential_env="K_A")
        self.route_b = app.routes.create(label="r-b", provider="custom", model="m-b", base_url_env="U_B", credential_env="K_B")
        self.iris = app.members.create(name="Iris", role="concept artist", default_route_id=self.route.id,
                                       identity={IdentityKind.PHILOSOPHY: "IRIS-PHILOSOPHY"},
                                       tool_policy=ToolPolicy("p", frozenset({Capability.ARTIFACT_SUBMIT})))
        self.milo = app.members.create(name="Milo", role="reviewer", default_route_id=self.route_b.id,
                                       identity={IdentityKind.PHILOSOPHY: "MILO-PHILOSOPHY"},
                                       tool_policy=ToolPolicy("q", frozenset({Capability.ARTIFACT_READ})))
        self.project = app.projects.create(title="P", brief="BRIEF", direction=AestheticDirection("DIR", PALETTE, ("white",)))
        self.iris_obj = app.projects.add_objective(project_id=self.project.id, title="concept", description="draw",
                                                   assigned_member_id=self.iris.id, contract=CONTRACT)
        self.milo_obj = app.projects.add_objective(project_id=self.project.id, title="review", description="review",
                                                   assigned_member_id=self.milo.id, contract=CONTRACT)
        self.iris_exec = app.executions.create(project_id=self.project.id, member_id=self.iris.id,
                                               objective_id=self.iris_obj.id, handoff_id="", tool_policy={},
                                               workspace=str(self.project.workspace))

    def record(self, data: bytes = GOOD_SVG, *, member=None, execution=None, relations=(), kind="svg_concept"):
        member = member or self.iris
        execution = execution or self.iris_exec
        return self.app.ledger.record(
            data=data, kind=kind, title="t", media_type="image/svg+xml", relations=list(relations),
            provenance={"project_id": self.project.id, "member_id": member.id, "execution_id": execution.id,
                        "hermes_session_id": execution.hermes_session_id, "segment_seq": 1,
                        "route": {"model": "m-a"}, "executed_tool": "verdell_artifact_submit", "contract": CONTRACT})


@pytest.fixture()
def world(tmp_path) -> World:
    return World(VerdellApp(tmp_path / "verdell"))


HUMAN = Author("human", "chris")
