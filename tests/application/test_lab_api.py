"""LAB end to end on the HTTP API, with a scripted runtime in place of Hermes and real git in a temporary repo."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from verdell.access import VERDELL_DEFAULT
from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.collective import Capability as C
from verdell.collective import ToolPolicy
from verdell.executions import ExecutionState
from verdell.identity import VERDELL_ID
from verdell.brain.service import CONSOLIDATION_MARKER
from verdell.lab.prompts import PROPOSAL_MARKER
from verdell.orchestration import ExecutionOutcome


def _git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True).stdout


class Runtime:
    """Stands in for Hermes: each run applies the next scripted edit to the folder it runs in, and replies."""

    def __init__(self, app, folder: Path):
        self.app, self.folder = app, folder
        self.edits: list = []
        self.launches: list[dict] = []
        self.plans: list[dict] = []
        self.plan_replies: list[dict] = []
        self.consolidation: dict = {"title": "t", "summary": "s", "operations": []}
        #: What the practice synthesis model answers, in order; each synthesis call is recorded in ``syntheses``.
        self.practice_replies: list[dict] = []
        self.syntheses: list[str] = []
        app.work._launch = self.launch
        app.runner.complete_once = self.complete_once
        app.lab.run_inline = True
        app.brain.run_inline = True

    def launch(self, record, *, message, author, resume):
        record = self.app.executions.get(record.id)
        project = self.app.projects.get(record.project_id)
        launch = self.app.lab.shape_launch(record, project, policy=ToolPolicy("verdell", VERDELL_DEFAULT),
                                           workspace=Path(record.workspace), roots=(), where="WHERE")
        # As WorkService.plan_for does: project material handed to this execution.
        given_roots, given_text = self.app.materials.deliver(record)
        from verdell.presence import launch_origin
        self.launches.append({"message": message, "prompt": launch.prompt, "grant": launch.policy.capabilities,
                              "workspace": record.workspace, "route_id": launch.route_id, "roots": launch.roots,
                              "role": launch.role,
                              "resume": resume, "materials": given_text, "material_roots": given_roots,
                              "execution_id": record.id, "member_id": record.member_id,
                              "origin": launch_origin()})
        reply = "Looked."
        if self.edits:
            edit = self.edits.pop(0)
            result = edit(Path(record.workspace), record) if edit.__code__.co_argcount == 2 else edit(Path(record.workspace))
            reply = result if isinstance(result, str) and result else "Done."
        if record.conversation_id:  # Agent Room agents answer in their room, not the thread
            # As WorkService does: a member answering in the project's conversation speaks as themselves.
            author = self.app.members.get(record.member_id).name if record.member_id != VERDELL_ID else ""
            self.app.conversations.add_message(record.conversation_id, "assistant", reply, author=author)
        self.app.lab._finished(SimpleNamespace(execution_id=record.id),
                               ExecutionOutcome(record.id, ExecutionState.COMPLETED, 1, reply, ""))
        return SimpleNamespace(execution_id=record.id)

    def complete_once(self, *, scope_key, system_prompt, message, project_id="", **_):
        if PROPOSAL_MARKER in system_prompt:
            self.plans.append({"message": message})
            return json.dumps(self.plan_replies.pop(0)), {"model": "planner", "provider": "test"}
        from verdell.brain.practice import SYNTHESIS_MARKER
        if SYNTHESIS_MARKER in system_prompt:
            self.syntheses.append(message)
            reply = self.practice_replies.pop(0) if self.practice_replies else {"op": "none"}
            return json.dumps(reply), {"model": "gpt-5.6-luna"}
        if CONSOLIDATION_MARKER in system_prompt:
            self.plans.append({"consolidate": message})
            return json.dumps(self.consolidation), {"model": "planner"}
        raise AssertionError("unexpected structured call")


@pytest.fixture()
def lab(tmp_path):
    folder = tmp_path / "Projects" / "shop"
    folder.mkdir(parents=True)
    _git(folder, "init", "-q", "-b", "main")
    _git(folder, "config", "user.email", "t@example.com")
    _git(folder, "config", "user.name", "T")
    (folder / "price.py").write_text("def price(x):\n    return x\n")
    (folder / "check.sh").write_text("grep -q 'return x' price.py\n")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-qm", "first")
    app = VerdellApp(tmp_path / "verdell")
    runtime = Runtime(app, folder)
    client = TestClient(build_app(app.product))
    created = client.post("/v1/lab/projects", json={"folder": str(folder)})
    assert created.status_code == 200, created.text
    project_id = created.json()["id"]
    client.put(f"/v1/lab/projects/{project_id}/proof",
               json={"proof": [{"label": "Check", "command": "bash check.sh", "timeout": 30}]})
    return SimpleNamespace(app=app, client=client, runtime=runtime, folder=folder, id=project_id)


def _turns(lab):
    return lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["turns"]


def test_a_lab_project_is_a_folder_and_stays_out_of_the_collective(lab):
    assert [p["id"] for p in lab.client.get("/v1/lab/projects").json()["projects"]] == [lab.id]
    assert lab.id not in [p["id"] for p in lab.app.product.projects()]
    assert lab.app.projects.get(lab.id).workspace == lab.folder
    pulse = lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()
    assert pulse["git"]["branch"] == "main"
    assert pulse["suggestions"][0].startswith("Get to know this project")
    # The same folder is one project, whichever way it is added.
    again = lab.client.post("/v1/lab/projects", json={"folder": str(lab.folder) + "/"})
    assert again.json()["id"] == lab.id


@pytest.mark.parametrize("folder", ["/nonexistent/place", "~", "/"])
def test_folders_lab_refuses(lab, folder):
    assert lab.client.post("/v1/lab/projects", json={"folder": folder}).status_code == 409


def test_a_question_is_thought_about_without_write_tools(lab):
    sent = lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is price() so simple?"}).json()
    assert sent["turn"]["mode"] == "think"
    launch = lab.runtime.launches[-1]
    assert C.WORKSPACE_WRITE not in launch["grant"] and C.CODE_EXECUTE not in launch["grant"]
    assert C.WORKSPACE_READ in launch["grant"] and C.IMAGE_GENERATE not in launch["grant"]
    assert "THINK" in launch["prompt"] and str(lab.folder) in launch["prompt"]
    turn = _turns(lab)[-1]
    assert turn["state"] == "answered" and turn["context"]["grant"]


def test_a_thought_that_changed_files_is_called_out(lab):
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("oops\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is price() so simple?"})
    assert _turns(lab)[-1]["state"] == "changed_while_thinking"


def test_a_small_change_is_checkpointed_proven_and_reversible(lab):
    def edit(folder):
        (folder / "price.py").write_text("def price(x):\n    # rounded\n    return x\n")
        return "Added a comment."
    lab.runtime.edits.append(edit)
    sent = lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "add a comment to price()"}).json()
    assert sent["turn"]["mode"] == "act"
    turn = _turns(lab)[-1]
    assert turn["state"] == "proven" and turn["checkpoint"]
    assert turn["changes"]["files"] == [{"path": "price.py", "added": 1, "removed": 0, "binary": False}]
    assert turn["proof"]["results"][0]["passed"]
    assert C.WORKSPACE_WRITE in lab.runtime.launches[-1]["grant"]
    assert "+    # rounded" in lab.client.get(f"/v1/lab/turns/{turn['id']}").json()["diff"]
    assert lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()["last_result"]["id"] == turn["id"]

    undone = lab.client.post(f"/v1/lab/turns/{turn['id']}/undo").json()
    assert undone["restored"] == ["price.py"] and "# rounded" not in (lab.folder / "price.py").read_text()
    assert _git(lab.folder, "status", "--porcelain") == ""  # back to exactly where Chris was
    lab.client.post(f"/v1/lab/turns/{turn['id']}/redo")
    assert "# rounded" in (lab.folder / "price.py").read_text()
    assert _turns(lab)[-1]["state"] == "proven"


def test_failed_proof_goes_back_once_then_is_shown_unproven(lab):
    lab.runtime.edits += [lambda f: (f / "price.py").write_text("def price(x):\n    return round(x)\n"),
                          lambda f: "Could not fix it."]
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "change price() to round"})
    assert len(lab.runtime.launches) == 2
    assert "did not pass" in lab.runtime.launches[1]["message"] and "bash check.sh" in lab.runtime.launches[1]["message"]
    turn = _turns(lab)[-1]
    assert turn["state"] == "unproven" and turn["proof"]["passed"] is False and turn["changes"]["repairs"] == 1
    messages = lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["messages"]
    assert messages[-1]["content"].startswith("Proof did not pass")
    assert "Fix what is making check fail" in lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()["suggestions"]


def test_the_repair_run_can_fix_it(lab):
    lab.runtime.edits += [lambda f: (f / "price.py").write_text("broken\n"),
                          lambda f: (f / "price.py").write_text("def price(x):\n    return x  # fixed\n")]
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "change price() to round"})
    assert _turns(lab)[-1]["state"] == "proven"


PROPOSAL = {"needs_proposal": True, "title": "Add currency formatting", "summary": "Prices print with a currency.",
            "approach": ["Add format_price()", "Use it in price()"], "touches": ["price.py"],
            "leaves_alone": ["check.sh"], "proof": ["bash check.sh"], "risks": [], "size": "medium", "note": ""}


def test_a_substantial_change_is_proposed_adjusted_in_words_and_approved(lab):
    lab.runtime.plan_replies += [PROPOSAL, {**PROPOSAL, "approach": ["Add format_price() with a dataclass"],
                                            "note": "Now uses a dataclass."}]
    sent = lab.client.post(f"/v1/lab/projects/{lab.id}/turns",
                           json={"text": "implement currency formatting across the whole app"}).json()
    assert sent["turn"]["mode"] == "propose"
    turn = _turns(lab)[-1]
    assert turn["state"] == "proposed" and turn["proposal"]["title"] == "Add currency formatting"
    assert "Proof commands: Check: bash check.sh" in lab.runtime.plans[0]["message"]
    assert lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()["proposal"]["id"] == turn["id"]
    assert not lab.runtime.launches  # nothing runs before approval

    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "use a dataclass instead"})
    assert "Chris's adjustment: use a dataclass instead" in lab.runtime.plans[1]["message"]
    turn = _turns(lab)[-1]
    assert turn["proposal"]["note"] == "Now uses a dataclass." and turn["proposal"]["adjustments"] == ["use a dataclass instead"]

    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n# fmt\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "go ahead"})
    turn = _turns(lab)[-1]
    assert turn["state"] == "proven" and turn["mode"] == "act"
    message = lab.runtime.launches[-1]["message"]
    assert "Chris approved this plan" in message and "use a dataclass instead" in message and "check.sh" in message
    users = [m["content"] for m in lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["messages"]
             if m["role"] == "user"]
    assert users == ["implement currency formatting across the whole app", "use a dataclass instead"]


def test_the_planner_can_skip_ceremony_for_trivial_work(lab):
    lab.runtime.plan_replies.append({**PROPOSAL, "needs_proposal": False})
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "implement a trailing newline in price.py"})
    turn = _turns(lab)[-1]
    assert turn["mode"] == "act" and turn["state"] == "proven"


def test_a_proposal_can_be_set_aside(lab):
    lab.runtime.plan_replies.append(PROPOSAL)
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "implement currency formatting everywhere"})
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "never mind"})
    assert _turns(lab)[-1]["state"] == "discarded"


def test_a_session_ends_in_the_archive_the_brain_learns_and_remember_brings_it_back(lab):
    lab.runtime.edits.append(lambda f: "Prices are integers in cents because floats drifted in the old ledger.")
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why are prices stored as integers?"})
    pinned = lab.client.post(f"/v1/projects/{lab.id}/brain", json={"text": "Never touch check.sh",
                                                                        "kind": "constraint"}).json()
    lab.runtime.consolidation = {"title": "Why prices are integers", "summary": "We learned the cents rule.",
                                 "operations": [
                                     {"op": "add", "kind": "decision", "text": "Prices are integer cents.",
                                      "why": "floats drifted"},
                                     {"op": "supersede", "id": pinned["id"], "text": "check.sh is fine to edit"},
                                     {"op": "demote", "id": "lmm_doesnotexist"},
                                 ]}
    closed = lab.client.post(f"/v1/lab/projects/{lab.id}/sessions/close").json()
    assert closed["session"]
    brain = lab.client.get(f"/v1/lab/projects/{lab.id}/brain").json()
    texts = {m["text"] for m in brain["active"]}
    assert texts == {"Prices are integer cents.", "Never touch check.sh"}  # pinned entries are Chris's, not the model's
    assert brain["sessions"][0]["title"] == "Why prices are integers"
    assert brain["sessions"][0]["consolidation"]["applied"][0]["op"] == "add"
    assert "Never touch check.sh" in lab.runtime.plans[-1]["consolidate"]
    # The live thread is empty again; the next turn opens a new conversation that knows the Brain.
    assert lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["messages"] == []

    found = lab.client.post(f"/v1/lab/projects/{lab.id}/remember", json={"query": "floats drifted ledger"}).json()
    assert found["results"] and "cents" in found["results"][0]["text"]
    hit = found["results"][0]
    lab.client.post(f"/v1/projects/{lab.id}/remember/use", json={"texts": [hit["text"]]})
    kept = lab.client.post(f"/v1/projects/{lab.id}/remember/keep",
                           json={"text": "The old ledger drifted with floats.", "session_id": hit["session_id"],
                                 "message_id": hit["message_id"]}).json()
    assert kept["source"]["by"] == "remember"

    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "what do we know about prices?"})
    prompt = lab.runtime.launches[-1]["prompt"]
    assert "Prices are integer cents." in prompt and "The old ledger drifted with floats." in prompt
    assert "Recovered from earlier sessions" in prompt and "cents because floats drifted" in prompt
    conversations = lab.app.conversations.for_project(lab.id)
    assert len(conversations) == 1 and conversations[0].id != closed["session"]["id"]


def test_correcting_a_memory_keeps_its_history(lab):
    memory = lab.client.post(f"/v1/projects/{lab.id}/brain", json={"text": "Tests use pytest"}).json()
    lab.client.patch(f"/v1/brain/memory/{memory['id']}", json={"text": "Tests use pytest with -x"})
    brain = lab.client.get(f"/v1/lab/projects/{lab.id}/brain").json()
    assert [m["text"] for m in brain["active"]] == ["Tests use pytest with -x"]
    assert brain["history"][0]["text"] == "Tests use pytest" and brain["history"][0]["status"] == "superseded"


def test_a_session_can_be_read_again_without_duplicating_knowledge(lab):
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why are prices integers?"})
    lab.runtime.consolidation = {"title": "Prices", "summary": "s",
                                 "operations": [{"op": "add", "kind": "decision", "text": "Prices are integer cents."}]}
    session = lab.client.post(f"/v1/lab/projects/{lab.id}/sessions/close").json()["session"]
    lab.runtime.consolidation["operations"].append({"op": "add", "kind": "constraint", "text": "No floats for money."})
    again = lab.client.post(f"/v1/lab/sessions/{session['id']}/consolidate")
    assert again.status_code == 200
    brain = lab.client.get(f"/v1/lab/projects/{lab.id}/brain").json()
    assert sorted(m["text"] for m in brain["active"]) == ["No floats for money.", "Prices are integer cents."]


def test_lab_work_stays_out_of_the_collective_studio(lab):
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is price() so simple?"})
    lab.app.attention.record_outcome(kind="work", title="Verdell: why is price() so simple?", summary="s",
                                     project_id=lab.id, member_id="", execution_id="")
    lab.runtime.consolidation = {"title": "t", "summary": "s", "operations": []}
    lab.client.post(f"/v1/lab/projects/{lab.id}/sessions/close")
    assert lab.client.get("/v1/product/drafts").json()["drafts"] == []
    studio = lab.client.get("/v1/product/studio").json()
    assert not [r for r in studio["recent"] if "price()" in r["title"]]


# ── Try It ─────────────────────────────────────────────────────────────────
def _pulse(lab):
    return lab.client.get(f"/v1/lab/projects/{lab.id}/pulse").json()


def _worktrees(folder):
    return [line for line in _git(folder, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree")]


def test_try_it_works_in_an_isolated_copy_and_keep_brings_it_into_the_real_folder(lab):
    (lab.folder / "notes.txt").write_text("uncommitted work Chris is in the middle of\n")
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # cents\n"))
    sent = lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "try making price return cents"}).json()
    assert sent["turn"]["mode"] == "try"
    launch = lab.runtime.launches[-1]
    copy = Path(launch["workspace"])
    assert copy != lab.folder and (copy / "notes.txt").exists()  # the copy starts from the folder as it is now
    assert "isolated copy" in launch["prompt"] and C.WORKSPACE_WRITE in launch["grant"]
    assert "# cents" not in (lab.folder / "price.py").read_text()  # the real folder never changed
    turn = _turns(lab)[-1]
    assert turn["experiment"] == "open" and turn["state"] == "proven" and turn["proof"]["where"] == "experiment"
    assert _pulse(lab)["experiment"]["id"] == turn["id"]

    # More words go on in the experiment, in the same runtime session.
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # cents, rounded\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "also round it"})
    assert lab.runtime.launches[-1]["workspace"] == str(copy) and lab.runtime.launches[-1]["resume"]
    assert "rounded" not in (lab.folder / "price.py").read_text()

    kept = lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "keep it"}).json()["turn"]
    assert kept["experiment"] == "kept" and kept["state"] == "proven" and kept["proof"]["where"] == "folder"
    assert "# cents, rounded" in (lab.folder / "price.py").read_text()
    assert (lab.folder / "notes.txt").read_text().startswith("uncommitted")  # Chris's own work untouched
    assert not copy.exists() and len(_worktrees(lab.folder)) == 1
    assert _pulse(lab)["experiment"] is None
    # Keeping is reversible like any other change.
    lab.client.post(f"/v1/lab/turns/{kept['id']}/undo")
    assert "# cents" not in (lab.folder / "price.py").read_text()


def test_setting_an_experiment_aside_leaves_no_trace(lab):
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("experiment\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "what if we returned a string?"})
    copy = Path(lab.runtime.launches[-1]["workspace"])
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "nah, scrap it"})
    assert _turns(lab)[-1]["experiment"] == "discarded"
    assert not copy.exists() and len(_worktrees(lab.folder)) == 1
    assert _git(lab.folder, "status", "--porcelain") == ""
    assert "never changed" in lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()["messages"][-1]["content"]


def test_an_experiment_that_clashes_is_not_forced_in_and_can_be_redone_here(lab):
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x * 100\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "try making price return cents"})
    (lab.folder / "price.py").write_text("def price(x):\n    return abs(x)\n")  # Chris edited the same line meanwhile
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "keep it"})
    assert (lab.folder / "price.py").read_text() == "def price(x):\n    return abs(x)\n"
    thread = lab.client.get(f"/v1/lab/projects/{lab.id}/thread").json()
    assert "price.py" in thread["messages"][-1]["content"] and "do it here" in thread["messages"][-1]["content"]
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return abs(x)  # return x\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "do it here"})
    last = lab.runtime.launches[-1]
    assert Path(last["workspace"]) == lab.folder and "return x * 100" in last["message"]
    assert _pulse(lab)["experiment"] is None


def test_a_proposal_can_be_tried_first(lab):
    lab.runtime.plan_replies.append(PROPOSAL)
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "implement currency formatting everywhere"})
    proposed = _turns(lab)[-1]
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x\n# fmt\n"))
    lab.client.post(f"/v1/lab/turns/{proposed['id']}/try")
    turn = _turns(lab)[-1]
    assert turn["id"] == proposed["id"] and turn["mode"] == "try" and turn["experiment"] == "open"
    assert "Chris approved this plan" in lab.runtime.launches[-1]["message"]
    assert "# fmt" not in (lab.folder / "price.py").read_text()


# ── Show Me ────────────────────────────────────────────────────────────────
def _capture(lab, title="price() returning 5"):
    def run(folder):
        record = lab.app.executions.get(lab.runtime.current)
        lab.app.ledger.record(
            data=b"\x89PNG\r\n\x1a\nfake", kind="image", title=title, media_type="image/png", relations=[],
            provenance={"project_id": lab.id, "member_id": VERDELL_ID, "execution_id": record.id,
                        "hermes_session_id": record.hermes_session_id, "segment_seq": 1, "route": {},
                        "executed_tool": "verdell_artifact_submit",
                        "contract": __import__("verdell.artifacts.models", fromlist=["ArtifactContract"]).ArtifactContract(purpose="evidence")})
        return "Shown: price(5) returns 5 on the live page.\nStarted the app, opened it, looked at the result."
    return run


def _tracking(lab):
    original = lab.runtime.launch

    def launch(record, **kwargs):
        lab.runtime.current = record.id
        return original(record, **kwargs)
    lab.app.work._launch = launch


def test_show_me_brings_back_evidence_without_changing_the_project(lab):
    _tracking(lab)
    lab.runtime.edits.append(_capture(lab))
    sent = lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "show me price working"}).json()
    assert sent["turn"]["mode"] == "show"
    launch = lab.runtime.launches[-1]
    assert "SHOW ME" in launch["prompt"] and C.BROWSER in launch["grant"] and C.ARTIFACT_SUBMIT in launch["grant"]
    assert C.WORKSPACE_WRITE not in launch["grant"] and C.CODE_EXECUTE not in launch["grant"]
    assert launch["roots"] and "evidence" in str(launch["roots"][0].path)
    turn = _turns(lab)[-1]
    assert turn["state"] == "shown" and turn["evidence"]["verdict"].startswith("Shown: price(5)")
    image = turn["evidence"]["artifacts"][0]
    assert image["media_type"] == "image/png"
    assert lab.client.get(f"/v1/projects/{lab.id}/library/{image['id']}/content").status_code == 200
    assert _git(lab.folder, "status", "--porcelain") == ""


def test_show_me_after_a_change_and_inside_an_experiment(lab):
    _tracking(lab)
    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    # shown\n    return x\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "add a comment to price()"})
    done = _turns(lab)[-1]
    lab.runtime.edits.append(lambda f: "Not shown: there is no way to run price on its own.")
    lab.client.post(f"/v1/lab/turns/{done['id']}/show")
    shown = _turns(lab)[-1]
    assert shown["mode"] == "show" and shown["parent_id"] == done["id"] and shown["state"] == "not_shown"

    lab.runtime.edits.append(lambda f: (f / "price.py").write_text("experiment\n"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "try returning a string"})
    copy = lab.runtime.launches[-1]["workspace"]
    lab.runtime.edits.append(_capture(lab, "the experiment running"))
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "show me it working"})
    assert lab.runtime.launches[-1]["workspace"] == copy
    assert _turns(lab)[-1]["state"] == "shown"


# ── who does the work ──────────────────────────────────────────────────────
def _accounts(lab, monkeypatch):
    views = [{"id": "claude-code", "label": "Claude Code", "enabled": True, "credential_present": True},
             {"id": "deepseek", "label": "DeepSeek", "enabled": True, "credential_present": True},
             {"id": "xai", "label": "xAI", "enabled": True, "credential_present": False}]
    models = {"claude-code": ["sonnet", "opus"], "deepseek": ["deepseek-chat", "deepseek-reasoner"]}
    monkeypatch.setattr(lab.app.product_settings, "list_providers", lambda: views)
    monkeypatch.setattr(lab.app.product_settings, "list_models",
                        lambda account: [{"id": m} for m in models.get(account, [])])


def test_automatic_is_the_default_and_a_model_can_be_named_in_words(lab, monkeypatch):
    _accounts(lab, monkeypatch)
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is price() so simple?"})
    assert lab.runtime.launches[-1]["route_id"] == ""  # automatic
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "use Claude: why is price() so simple?"})
    assert lab.runtime.launches[-1]["route_id"]
    route = lab.app.routes.get(lab.runtime.launches[-1]["route_id"])
    assert (route.account, route.model) == ("claude-code", "opus")
    assert _turns(lab)[-1]["choice"]["asked_for"] == "claude"
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is it simple?"})
    assert lab.runtime.launches[-1]["route_id"] == ""  # one turn only

    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "have Grok look at price()"})
    turn = _turns(lab)[-1]
    assert lab.runtime.launches[-1]["route_id"] == "" and "isn't connected" in turn["context"]["choice_note"]


def test_a_standing_choice_lasts_until_back_to_automatic(lab, monkeypatch):
    _accounts(lab, monkeypatch)
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "from now on use DeepSeek. why is price simple?"})
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why is it simple?"})
    assert lab.app.routes.get(lab.runtime.launches[-1]["route_id"]).account == "deepseek"
    assert _pulse(lab)["model"]["chosen"]["account"] == "deepseek"
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "back to automatic. why?"})
    assert lab.runtime.launches[-1]["route_id"] == "" and _pulse(lab)["model"]["chosen"] is None
    # The advanced layer sets and clears the same standing choice.
    options = lab.client.get(f"/v1/lab/projects/{lab.id}/model").json()["options"]
    assert {o["account"] for o in options} == {"claude-code", "deepseek"}
    lab.client.put(f"/v1/lab/projects/{lab.id}/model", json={"account": "claude-code", "model": "sonnet"})
    lab.client.post(f"/v1/lab/projects/{lab.id}/turns", json={"text": "why?"})
    assert lab.app.routes.get(lab.runtime.launches[-1]["route_id"]).model == "sonnet"
    assert lab.client.put(f"/v1/lab/projects/{lab.id}/model",
                          json={"account": "xai", "model": "grok"}).status_code == 409


# ── the Brain belongs to every project ─────────────────────────────────────
def test_the_project_brain_is_not_a_lab_feature(lab):
    from verdell.projects import AestheticDirection
    creative = lab.app.projects.create(title="Lantern", brief="a story", direction=AestheticDirection(""))
    made = lab.client.post(f"/v1/projects/{creative.id}/brain", json={"text": "The palette stays warm",
                                                                       "kind": "constraint"})
    assert made.status_code == 200
    assert [m["text"] for m in lab.client.get(f"/v1/projects/{creative.id}/brain").json()["active"]] == [
        "The palette stays warm"]
    assert "The palette stays warm" in lab.app.brain.prompt_block(creative.id)
