"""Real work through Hermes: pieces, tools, consequential actions, folders, schedules, restart.

Scripted providers stand in for models; everything between Verdell and the wire is the real Hermes runtime
(agent loop, tool registry, terminal, file tools, cron scheduler, sessions).
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

import uvicorn

from verdell import attention as att
from verdell.application.http import build_app
from verdell.collective import IdentityKind, ToolPolicy
from verdell.executions import ExecutionState, WorkKind
from verdell.identity import VERDELL_ID
from verdell.projects import AestheticDirection
from verdell.proof.simulation import ScriptedProvider, message_text, text, tool_call
from verdell.workbench import PIECE_COMPLETE, WorkPieceDraft

INHERIT = ToolPolicy("collective-inherit", frozenset())


def _tool_results(request: dict) -> list[str]:
    return [message_text(m) for m in request.get("messages", []) if m.get("role") == "tool"]


def _last_user(request: dict) -> str:
    users = [message_text(m) for m in request.get("messages", []) if m.get("role") == "user"]
    return users[-1] if users else ""


def _advertised(request: dict) -> set[str]:
    return {t["function"]["name"] for t in request.get("tools") or []}


def _route(app, provider, label: str, *, conversation: bool = False):
    url_env, key_env = f"VW_{label.upper()}_URL", f"VW_{label.upper()}_KEY"
    os.environ[url_env], os.environ[key_env] = provider.base_url, "sim-key"
    route = app.routes.create(label=f"vw-{label}-{time.time_ns()}", provider="custom", model=label,
                              base_url_env=url_env, credential_env=key_env)
    if conversation:
        app.routes.set_policy(scope="global", scope_id="", role="conversation", account="custom", model=label,
                              route_id=route.id)
    return route


def _wait(predicate, timeout: float = 30.0, step: float = 0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(step)
    raise AssertionError("condition not reached")


def _project_with_bench(app, route, *, names=("Lumen Vale", "Reed Hollow")):
    project = app.projects.create(title="Memory Vendor", brief="A roadside machine that dispenses memories.",
                                  direction=AestheticDirection("melancholy, inviting", (), ("horror",)))
    members = []
    for name in names:
        member = app.members.create(name=name, role="art director" if name == names[0] else "narrative designer",
                                    identity={IdentityKind.TEMPERAMENT: f"{name} is hushed and exacting."},
                                    default_route_id=route.id, tool_policy=INHERIT)
        app.members.associate_project(project.id, member.id, role=member.role)
        members.append(member)
    objective = app.workbench.install(
        project_id=project.id, title="Establish the machine as a found object",
        intent="Make the roadside machine feel real enough to stand in front of.",
        criteria=("the machine's visual identity is written down", "one dispensed memory exists"),
        pieces=(WorkPieceDraft("identity", "Define the visual identity", "Palette, materials, the face.",
                               members[0].id, "a written visual direction"),
                WorkPieceDraft("memory", "Write the first dispensed memory", "One memory slip.", members[1].id,
                               "one memory slip", ("identity",))),
        member_ids=frozenset(m.id for m in members))
    return project, members, objective


def _maker(request: dict) -> dict:
    """A cooperative member: write the output file, register it, report."""
    results = _tool_results(request)
    task = json.dumps(request.get("messages", []))
    filename = "visual-direction.md" if "Define the visual identity" in task else "first-memory.md"
    if not results:
        return tool_call("write_file", {"path": filename, "content": f"# {filename}\n\nFaded teal enamel."}, "w1")
    if len(results) == 1:
        return tool_call("verdell_artifact_submit", {"kind": "document", "title": filename, "path": filename}, "s1")
    return text(f"I made {filename}. The machine is teal enamel, sun-faded, humming.")


def test_work_piece_runs_through_hermes_as_its_owner_and_the_collective_carries_on(app):
    provider = ScriptedProvider("vw-maker", _maker)
    try:
        route = _route(app, provider, "maker")
        project, (lumen, reed), objective = _project_with_bench(app, route)
        first, second = app.workbench.list_pieces(objective.id)

        record = app.work.run_piece(first.id, author="human:chris")
        assert record.kind == WorkKind.PIECE.value and record.member_id == lumen.id
        _wait(lambda: app.workbench.get_piece(first.id).status == PIECE_COMPLETE)

        piece = app.workbench.get_piece(first.id)
        assert "teal enamel" in piece.result
        made = app.ledger.list_execution(record.id)
        assert [a.title for a in made] == ["visual-direction.md"]
        prov = app.ledger.provenance(made[0].id)
        assert prov.member_id == lumen.id and prov.executed_tool == "verdell_artifact_submit"
        assert prov.source_tool == "write_file"
        assert (project.workspace / "visual-direction.md").is_file()

        requests = [r for r in provider.chat_requests() if r.get("tools")]
        system = json.dumps(requests[0]["messages"][0])
        assert "You are Lumen Vale" in system and "Reed Hollow is hushed" not in system
        tools = _advertised(requests[0])
        assert {"terminal", "write_file", "web_search", "verdell_artifact_submit"} <= tools
        assert "verdell_schedule" not in tools and "verdell_work" not in tools

        snapshot = app.product.snapshot(project)
        cards = {c["title"]: c for c in snapshot["workbench"]}
        assert cards["Define the visual identity"]["status"] == "complete"
        assert cards["Write the first dispensed memory"]["can_run"] is True
        assert any(f["name"] == "visual-direction.md" for f in snapshot["deliverables"])
        assert snapshot["recent"][-1]["title"].startswith("Lumen Vale finished")
        assert snapshot["active"] == [] and snapshot["needs_you"] == []

        # "Take over from here": the Collective starts the next piece on its own and asks Chris only at the end.
        app.work.hand_over(project.id, True, "human:chris")
        _wait(lambda: app.workbench.get_piece(second.id).status == PIECE_COMPLETE)
        second_record = app.executions.get(app.workbench.get_piece(second.id).execution_id)
        assert second_record.member_id == reed.id
        assert "Faded teal enamel" in json.dumps(provider.chat_requests()) or "teal enamel" in second_record.summary
        items = _wait(lambda: [i for i in app.attention.open_items(project.id) if i.kind == att.COMPLETION])
        app.work.respond(items[0].id, "confirm")
        assert app.workbench.get_objective(objective.id).status == "complete"
    finally:
        provider.close()


def test_verdell_uses_the_terminal_in_conversation_without_a_project(app):
    def verdell(request):
        results = _tool_results(request)
        if "PROJECT READINESS" in json.dumps(request):
            return text(json.dumps({"ready": False, "reason": "a request, not an idea"}))
        if not results:
            return tool_call("terminal", {"command": "echo hello-from-hermes"}, "t1")
        return text("The command answered: " + results[-1][:200])

    provider = ScriptedProvider("vw-verdell-term", verdell)
    try:
        _route(app, provider, "verdellterm", conversation=True)
        reply = app.product.converse_verdell(session_id="idea-term", text="Run echo for me.",
                                             author=__import__("verdell.executions").executions.Author("human", "chris"))
        assert reply["pending"] is False
        assert "hello-from-hermes" in reply["reply"]
        record = [e for e in app.executions.list_project("idea-term") if e.member_id == VERDELL_ID][0]
        assert record.kind == WorkKind.CONVERSATION.value
        assert any(e["executed_tool"] == "terminal" for e in app.executions.tool_events(record.id))
        assert app.projects.list() == []
    finally:
        provider.close()


def test_a_flagged_command_waits_for_chris_then_runs_after_approval(app):
    seen = {"blocked": False}

    def member(request):
        results = _tool_results(request)
        last = _last_user(request)
        if "approved running this command" in last and (not results or "Waiting on Chris" in results[-1]):
            return tool_call("terminal", {"command": "rm -rf ./build"}, f"t{len(results) + 10}")
        if not results:
            return tool_call("terminal", {"command": "rm -rf ./build"}, "t1")
        if "Waiting on Chris" in results[-1]:
            seen["blocked"] = True
            return text("The clean-up is waiting for Chris's approval.")
        return text("Build folder removed.")

    provider = ScriptedProvider("vw-danger", member)
    try:
        route = _route(app, provider, "danger")
        project, (lumen, _), _objective = _project_with_bench(app, route)
        (project.workspace / "build").mkdir()
        (project.workspace / "build" / "x.o").write_text("x")
        record = app.work.start_task(title="Clean the build", instructions="Remove the build folder.",
                                     member_id=lumen.id, project_id=project.id, author="human:chris")
        _wait(lambda: app.executions.get(record.id).state is not ExecutionState.RUNNING)
        assert seen["blocked"] and (project.workspace / "build").exists()
        items = [i for i in app.attention.open_items(project.id) if i.kind == att.APPROVAL]
        assert len(items) == 1 and items[0].needs_user and "rm -rf ./build" in items[0].detail

        app.work.respond(items[0].id, "approve")
        _wait(lambda: not (project.workspace / "build").exists())
        _wait(lambda: app.executions.get(record.id).state is ExecutionState.COMPLETED)
        assert app.attention.open_items(project.id) == []
    finally:
        provider.close()


def test_a_folder_outside_the_workspace_is_asked_for_once_and_then_used(app, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "notes.txt").write_text("THE NOTES ARE HERE")
    app.settings.put_autonomy("guided")  # Guided does not read outside approved folders

    def member(request):
        results = _tool_results(request)
        if not results or "access to" in _last_user(request) and "THE NOTES" not in results[-1]:
            return tool_call("read_file", {"path": str(outside / "notes.txt")}, f"r{len(results)}")
        if "THE NOTES ARE HERE" in results[-1]:
            return text("Read them: THE NOTES ARE HERE")
        return text("Waiting for access.")

    provider = ScriptedProvider("vw-access", member)
    try:
        route = _route(app, provider, "access")
        project, (lumen, _), _objective = _project_with_bench(app, route)
        record = app.work.start_task(title="Read the notes", instructions="Read my notes.", member_id=lumen.id,
                                     project_id=project.id, author="human:chris")
        _wait(lambda: app.executions.get(record.id).state is not ExecutionState.RUNNING)
        items = [i for i in app.attention.open_items(project.id) if i.kind == att.ACCESS]
        assert len(items) == 1 and str(outside) in items[0].detail
        app.work.respond(items[0].id, "approve")
        assert any(str(r.path) == str(outside.resolve()) for r in app.work.roots(project.id))
        _wait(lambda: "THE NOTES ARE HERE" in app.executions.get(record.id).summary)
    finally:
        provider.close()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_schedules_are_hermes_cron_jobs_that_fire_verdell_work(app):
    def reporter(request):
        blob = json.dumps(request)
        if "Scheduled run" in blob:
            return text("Health report: tests green, 3 commits since yesterday.")
        if not _tool_results(request):
            return tool_call("verdell_schedule", {"action": "create", "title": "Morning repo health report",
                                                  "instructions": "Inspect the repo and report its health.",
                                                  "when": "0 8 * * *", "when_text": "Every morning at 8"}, "c1")
        return text("Done — every morning at 8 I'll inspect the repo and send you a health report.")

    provider = ScriptedProvider("vw-sched", reporter)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(build_app(app.product), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _route(app, provider, "sched", conversation=True)
        _wait(lambda: server.started, 10)
        app.backend.publish_endpoint(f"http://127.0.0.1:{port}")
        from verdell.executions import Author
        reply = app.product.converse_verdell(session_id="idea-sched", text="Every morning at 8 inspect this repo "
                                             "and give me a health report.", author=Author("human", "chris"))
        assert "every morning at 8" in reply["reply"].lower()
        views = app.schedules.list()
        assert len(views) == 1
        view = views[0]
        assert view["when"] == "Every morning at 8" and view["status"] == "active" and view["next_run"]
        record = app.schedules.store.get(view["id"])
        job = app.backend.cron_get(record.hermes_job_id)
        assert job["schedule"]["expr"] == "0 8 * * *" and job["no_agent"] is True

        # A near-term proof: ask Hermes to fire now, then let Hermes's scheduler tick.
        app.schedules.run_now(view["id"])
        assert app.backend.cron_tick() >= 1
        runs = app.executions.for_schedule(view["id"])
        assert runs and runs[0].state is ExecutionState.COMPLETED and runs[0].kind == WorkKind.SCHEDULED.value
        assert "Health report" in runs[0].summary
        assert app.backend.cron_get(record.hermes_job_id)["last_status"] == "ok"
        assert "Health report" in app.backend.cron_last_output(record.hermes_job_id)
        refreshed = app.schedules.view(app.schedules.store.get(view["id"]))
        assert refreshed["last_status"] == "finished" and "Health report" in refreshed["last_result"]
        assert any(o["title"].startswith("Scheduled run") for o in app.work.recent(None))

        updated = app.schedules.update(view["id"], when="every monday 9am", when_text="Mondays at 9")
        assert updated["when"] == "Mondays at 9"
        assert app.backend.cron_get(record.hermes_job_id)["schedule"]["kind"] == "cron"
        assert app.schedules.pause(view["id"])["status"] == "paused"
        assert app.backend.cron_get(record.hermes_job_id)["state"] == "paused"
        assert app.schedules.resume(view["id"])["status"] == "active"
        app.schedules.delete(view["id"])
        assert app.backend.cron_get(record.hermes_job_id) is None
        assert app.schedules.list() == []
    finally:
        server.should_exit = True
        thread.join(5)
        provider.close()


def test_restart_interrupts_orphaned_work_and_tells_the_conversation(app, tmp_path):
    from verdell.app import VerdellApp
    from verdell.executions import ExecutionState as S
    from .conftest import HERMES_HOME
    conversation = app.conversations.open(project_id="idea-restart", member_id=VERDELL_ID)
    record = app.executions.create(project_id="idea-restart", member_id=VERDELL_ID, objective_id="", handoff_id="",
                                   tool_policy={"name": "x", "capabilities": []}, workspace=str(tmp_path),
                                   kind=WorkKind.CONVERSATION.value, conversation_id=conversation.id)
    app.executions.set_state(record.id, S.RUNNING)
    app.executions.update_fields(record.id, owner="1:1")
    again = VerdellApp(app.data_dir, hermes_home=HERMES_HOME).start_runtime()
    assert again.executions.get(record.id).state is S.INTERRUPTED
    assert "restarted" in again.conversations.messages(conversation.id)[-1].content


def test_talking_to_a_member_never_resumes_their_finished_work(app):
    provider = ScriptedProvider("vw-chat-after-work", _maker)
    try:
        route = _route(app, provider, "chatafter")
        project, (lumen, _), objective = _project_with_bench(app, route)
        first = app.workbench.list_pieces(objective.id)[0]
        record = app.work.run_piece(first.id, author="human:chris")
        _wait(lambda: app.workbench.get_piece(first.id).status == PIECE_COMPLETE)
        result_before = app.workbench.get_piece(first.id).result
        opened = app.product.open_conversation(project_id=project.id, member_id=lumen.id)
        from verdell.executions import Author
        reply = app.product.converse(project_id=project.id, member_id=lumen.id, text="How did it go?",
                                     author=Author("human", "chris"))
        assert reply["pending"] is False and reply["reply"]
        chats = [e for e in app.executions.list_project(project.id) if e.kind == WorkKind.MEMBER_CHAT.value]
        assert len(chats) == 1 and chats[0].conversation_id == opened["conversation_id"]
        assert len(app.executions.segments(record.id)) == 1
        assert app.workbench.get_piece(first.id).result == result_before
    finally:
        provider.close()
