"""An approved project's workbench piece becomes real creative work through the Hermes runtime.

One piece at a time, by its owner, on the route Verdell's routing hierarchy chooses, with the approved direction
(Prime Artifacts, aesthetic, palette) and what its dependencies made. The result is a persisted artifact tied to
the piece and objective. Failure keeps the piece retryable and never asks Chris.
"""

from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from verdell import attention as att
from verdell.application.http import build_app
from verdell.artifacts.ledger import MARK_PRIME, MARK_REFERENCE
from verdell.artifacts.models import ArtifactContract
from verdell.collective import IdentityKind, ToolPolicy
from verdell.executions import ExecutionState, WorkKind
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, message_text, text, tool_call
from verdell.work import WorkRefused
from verdell.workbench import PIECE_ACTIVE, PIECE_BLOCKED, PIECE_COMPLETE, PIECE_QUEUED, WorkPieceDraft

INHERIT = ToolPolicy("collective-inherit", frozenset())
SCENE = "# The Lamplighter's Descent\n\nThe moth-lantern gutters. Oda counts the stairs aloud, and the stairs count back."


def _wait(predicate, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("condition not reached")


def _policy_route(app, provider, *, scope: str, scope_id: str, role: str, model: str):
    """A route written into Verdell's routing hierarchy, the way Settings writes one."""
    url_env, key_env = f"PX_{model.upper()}_URL", f"PX_{model.upper()}_KEY"
    os.environ[url_env], os.environ[key_env] = provider.base_url, "sim-key"
    route = app.routes.create(label=f"px-{model}-{time.time_ns()}", provider="custom", model=model,
                              base_url_env=url_env, credential_env=key_env)
    app.routes.set_policy(scope=scope, scope_id=scope_id, role=role, account="custom", model=model, route_id=route.id)
    return route


def _approved_project(app):
    """What approval leaves behind: project, Collective, creative record, Prime/reference marks, workbench."""
    project = app.projects.create(title="Lantern Stair", brief="A descent lit only by moths.",
                                  direction=AestheticDirection("candle-warm dark", ("#1B1410", "#F2B25C"), ()))
    iris = app.members.create(name="Iris Vantol", role="concept artist",
                              identity={IdentityKind.TEMPERAMENT: "Iris is patient and looks twice."},
                              default_route_id="", tool_policy=INHERIT)
    milo = app.members.create(name="Milo Fenn", role="narrative designer",
                              identity={IdentityKind.TEMPERAMENT: "Milo writes short and cuts deep."},
                              default_route_id="", tool_policy=INHERIT)
    for member in (iris, milo):
        app.members.associate_project(project.id, member.id, role=member.role)
    execution = app.executions.create(project_id=project.id, member_id="verdell", objective_id="", handoff_id="",
                                      tool_policy={"name": "x", "capabilities": []}, workspace=str(project.workspace))
    prime = app.ledger.record(
        data=b"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 4 4'/>", kind="reference",
        title="Moth wing under raking light", media_type="image/svg+xml",
        provenance={"project_id": project.id, "member_id": "verdell", "execution_id": execution.id,
                    "hermes_session_id": "", "segment_seq": 0, "route": {}, "executed_tool": "google_images",
                    "contract": ArtifactContract(purpose="reference")})
    app.ledger.mark(prime.id, MARK_REFERENCE, note="dust as light", marked_by="verdell:crystallization")
    app.ledger.mark(prime.id, MARK_PRIME, note="the whole palette lives in it", marked_by="verdell:crystallization")
    app.projects.set_creative(project.id, proposal_id="prp_test", brief="a descent lit only by moths", creative={
        "brief": "a descent lit only by moths", "proposition": "Light is something you borrow from living things.",
        "aesthetic": {"summary": "Powdered-wing dusk: everything lit from one warm side.",
                      "swatches": [{"hex": "#F2B25C", "role": "borrowed light"}], "texture": "wing-scale dust"},
        "references": [{"artifact_id": prime.id, "title": "Moth wing under raking light", "prime": True,
                        "prime_reason": "the whole palette lives in it", "contribution": "dust as light"}]})
    objective = app.workbench.install(
        project_id=project.id, title="The first descent, seen and told",
        intent="One staircase scene that looks and reads like the approved direction.",
        criteria=("a written visual direction for the staircase exists", "the descent scene is written"),
        pieces=(WorkPieceDraft("look", "Define the staircase look", "Light, dust and scale of the stair.", iris.id,
                               "a written visual direction"),
                WorkPieceDraft("scene", "Write the descent scene", "Oda's first descent.", milo.id,
                               "the scene as a document", ("look",))),
        member_ids=frozenset({iris.id, milo.id}))
    return project, iris, milo, prime, objective


def _system(request: dict) -> str:
    return message_text(request["messages"][0])


def _task(request: dict) -> str:
    return " ".join(message_text(m) for m in request.get("messages", []) if m.get("role") == "user")


def _results(request: dict) -> list[str]:
    return [message_text(m) for m in request.get("messages", []) if m.get("role") == "tool"]


def _collective(request: dict) -> dict:
    task, results = _task(request), _results(request)
    if "Work piece: Define the staircase look" in task:
        if not results:
            return tool_call("write_file", {"path": "staircase-look.md",
                                            "content": "# Staircase look\n\nOne warm side, wing-scale dust."}, "w1")
        if len(results) == 1:
            return tool_call("verdell_artifact_submit", {"kind": "document", "title": "Staircase look",
                                                         "path": "staircase-look.md"}, "s1")
        return text("Filed the staircase look: one warm side, wing-scale dust.")
    if not results:
        return tool_call("verdell_artifact_submit", {"kind": "document", "title": "The Lamplighter's Descent",
                                                     "content": SCENE}, "s2")
    return text("Wrote the descent scene.")


def test_an_approved_piece_runs_as_its_owner_with_the_direction_and_leaves_a_linked_artifact(app):
    project_provider = ScriptedProvider("px-project", _collective)
    global_provider = ScriptedProvider("px-global", lambda r: text("wrong route"))
    try:
        project, iris, milo, prime, objective = _approved_project(app)
        # Routing hierarchy: the project's worker route beats the global worker route; nothing names a model here.
        _policy_route(app, global_provider, scope="global", scope_id="", role="worker", model="globalworker")
        _policy_route(app, project_provider, scope="project", scope_id=project.id, role="worker", model="projectworker")
        client = TestClient(build_app(app.product))
        look, scene = app.workbench.list_pieces(objective.id)

        # A piece whose dependency is unfinished does not run, through the service or the product API.
        refused = client.post(f"/v1/product/projects/{project.id}/pieces/{scene.id}/run")
        assert refused.status_code == 409 and "waits on" in refused.json()["detail"]
        assert app.workbench.get_piece(scene.id).status == PIECE_QUEUED and not app.executions.list_project(project.id)[1:]

        started = client.post(f"/v1/product/projects/{project.id}/pieces/{look.id}/run")
        assert started.status_code == 200, started.text
        record = app.executions.get(started.json()["work_id"])
        assert record.kind == WorkKind.PIECE.value and record.member_id == iris.id and record.piece_id == look.id
        _wait(lambda: app.workbench.get_piece(look.id).status == PIECE_COMPLETE)

        assert global_provider.chat_requests() == []
        segment = app.executions.segments(record.id)[0]
        assert segment["route"]["model"] == "projectworker"
        first = [r for r in project_provider.chat_requests() if "Work piece: Define the staircase look" in _task(r)][0]
        system = _system(first)
        assert "You are Iris Vantol" in system and "Milo writes short" not in system
        assert "Powdered-wing dusk" in system and "#F2B25C" in system
        assert "Prime Artifacts" in system and prime.id in system and "the whole palette lives in it" in system
        assert "The first descent, seen and told" in _task(first)

        made = app.ledger.list_execution(record.id)
        assert [a.title for a in made] == ["Staircase look"]
        prov = app.ledger.provenance(made[0].id)
        assert prov.member_id == iris.id and prov.execution_id == record.id and prov.route["model"] == "projectworker"
        assert prov.extra["piece_id"] == look.id and prov.extra["objective_id"] == objective.id
        assert prime.id in prov.reference_artifact_ids

        # Only this piece ran: the next one is ready but waits for Chris (the objective was not handed over).
        time.sleep(1.0)
        assert app.workbench.get_piece(scene.id).status == PIECE_QUEUED
        assert {e.kind for e in app.executions.list_project(project.id) if e.id != record.id} <= {"objective", ""}
        assert not [e for e in app.executions.list_project(project.id) if e.kind == WorkKind.COUNCIL.value]
        snapshot = app.product.snapshot(project)
        cards = {c["title"]: c for c in snapshot["workbench"]}
        assert cards["Define the staircase look"]["status"] == "complete"
        assert cards["Define the staircase look"]["file_ids"] == [made[0].id]
        assert cards["Write the descent scene"]["can_run"] is True
        assert made[0].id in {f["id"] for f in snapshot["deliverables"]}
        assert snapshot["needs_you"] == []

        # A finished piece is not redone by starting it again.
        try:
            app.work.run_piece(look.id)
            raise AssertionError("a finished piece started again")
        except WorkRefused as exc:
            assert "already finished" in str(exc)

        # The dependent piece now runs and receives what the dependency actually made, not just its title.
        second = app.work.run_piece(scene.id)
        assert second.member_id == milo.id
        _wait(lambda: app.workbench.get_piece(scene.id).status == PIECE_COMPLETE)
        task = _task([r for r in project_provider.chat_requests() if "Work piece: Write the descent scene" in _task(r)][0])
        assert "Staircase look" in task and "wing-scale dust" in task and made[0].id in task
        scene_artifacts = app.ledger.list_execution(second.id)
        assert [a.title for a in scene_artifacts] == ["The Lamplighter's Descent"]
        assert app.ledger.bytes_of(scene_artifacts[0].id).decode() == SCENE
        scene_prov = app.ledger.provenance(scene_artifacts[0].id)
        assert made[0].id in scene_prov.reference_artifact_ids and scene_prov.extra["piece_id"] == scene.id
        # Every piece done: Chris confirms the objective (a real decision), nothing else asks him.
        items = _wait(lambda: app.attention.open_items(project.id))
        assert [i.kind for i in items] == [att.COMPLETION]
    finally:
        project_provider.close()
        global_provider.close()


class _FailingProvider:
    """An OpenAI-compatible endpoint that refuses every completion with a server-side error."""

    def __init__(self) -> None:
        self.calls = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self._send(200, {"object": "list", "data": []})

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                if "/chat/completions" in self.path:
                    outer.calls += 1
                    self._send(400, {"error": {"message": "the scene generator rejected this request shape",
                                               "type": "invalid_request_error"}})
                else:
                    self._send(200, {})

            def _send(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_a_runtime_failure_leaves_the_piece_retryable_and_asks_chris_nothing(app):
    failing = _FailingProvider()
    working = ScriptedProvider("px-recover", _collective)
    try:
        app.settings.put_autonomy("guided")
        project, iris, _milo, _prime, objective = _approved_project(app)
        route = _policy_route(app, failing, scope="project", scope_id=project.id, role="worker", model="failing")
        look, scene = app.workbench.list_pieces(objective.id)

        record = app.work.run_piece(look.id)
        _wait(lambda: app.workbench.get_piece(look.id).status == PIECE_BLOCKED, timeout=90)
        assert failing.calls >= 1
        piece = app.workbench.get_piece(look.id)
        assert piece.execution_id == record.id and piece.result
        assert app.executions.get(record.id).state is ExecutionState.FAILED
        assert app.workbench.get_piece(scene.id).status == PIECE_QUEUED, "nothing downstream moved"
        assert not app.ledger.list_execution(record.id)
        items = app.attention.open_items(project.id)
        assert items and all(not i.needs_user for i in items), "a failure is visible, not a question"
        snapshot = app.product.snapshot(project)
        card = next(c for c in snapshot["workbench"] if c["id"] == look.id)
        assert card["status"] == "blocked" and card["can_run"] is True
        assert not [i for i in snapshot["needs_you"] if i["needs_user"]]

        # Chris fixes the route and tries again: the same piece completes and the stopped notice goes away.
        os.environ["PX_FAILING_URL"] = working.base_url
        app.work.run_piece(look.id)
        _wait(lambda: app.workbench.get_piece(look.id).status == PIECE_COMPLETE, timeout=60)
        done = app.workbench.get_piece(look.id)
        assert [a.title for a in app.ledger.list_execution(done.execution_id)] == ["Staircase look"]
        assert not [i for i in app.attention.open_items(project.id) if i.kind == att.BLOCKED]
        assert route.id
    finally:
        failing.close()
        working.close()


def test_a_run_that_files_nothing_is_not_a_finished_piece(app):
    def silent(request):
        return text("Done.")

    provider = ScriptedProvider("px-silent", silent)
    try:
        app.settings.put_autonomy("guided")
        project, _iris, _milo, _prime, objective = _approved_project(app)
        _policy_route(app, provider, scope="project", scope_id=project.id, role="worker", model="silent")
        look, scene = app.workbench.list_pieces(objective.id)

        record = app.work.run_piece(look.id)
        # Guided allows one nudge to make and file the result; after that the piece shows as stopped.
        _wait(lambda: app.workbench.get_piece(look.id).status == PIECE_BLOCKED, timeout=60)
        assert app.executions.get(record.id).state is ExecutionState.COMPLETED, "technically the run succeeded"
        nudges = [r for r in provider.chat_requests() if "You ended without filing anything" in _task(r)]
        assert nudges and "a written visual direction" in _task(nudges[0])
        assert not app.ledger.list_execution(record.id)
        assert app.workbench.get_piece(scene.id).status == PIECE_QUEUED
        items = app.attention.open_items(project.id)
        assert [i.kind for i in items] == [att.BLOCKED] and not items[0].needs_user
        assert not [o for o in app.attention.outcomes(project.id) if "finished" in o.title]
    finally:
        provider.close()


def test_starting_a_running_piece_twice_starts_it_once(app):
    provider = ScriptedProvider("px-slow", _collective, delay=0.6)
    try:
        project, _iris, _milo, _prime, objective = _approved_project(app)
        _policy_route(app, provider, scope="project", scope_id=project.id, role="worker", model="slow")
        look, _scene = app.workbench.list_pieces(objective.id)
        results = []
        threads = [threading.Thread(target=lambda: results.append(app.work.run_piece(look.id).id)) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(set(results)) == 1
        assert app.workbench.get_piece(look.id).status == PIECE_ACTIVE
        assert len([e for e in app.executions.list_project(project.id) if e.kind == WorkKind.PIECE.value]) == 1
        _wait(lambda: app.workbench.get_piece(look.id).status == PIECE_COMPLETE)
    finally:
        provider.close()
