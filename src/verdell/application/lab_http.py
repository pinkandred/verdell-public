"""LAB's HTTP surface. Thin: every rule lives in :mod:`verdell.lab.service`."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..lab.service import LabRefused
from ..identity import VERDELL_ID
from ..routing import RouteUnavailable
from ..work import WorkRefused


class LabProjectBody(BaseModel):
    folder: str = Field(min_length=1, max_length=4000)
    title: str = Field(default="", max_length=120)
    #: Open an existing project's folder in LAB (the same project, now worked in both systems).
    project_id: str = Field(default="", max_length=80)


class SystemBody(BaseModel):
    system: str = Field(min_length=1, max_length=20)


class LabTurnBody(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    #: Empty lets Verdell choose; "think", "act" or "propose" when Chris chose.
    mode: str = Field(default="", max_length=10)
    #: Project materials Chris attached (ids); whoever answers is handed them.
    materials: list[str] = Field(default_factory=list, max_length=20)
    #: Where Chris is sending from ("mobile" never opens windows on the desktop).
    client: str = Field(default="", max_length=20)


class LabAdjustBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


class LabProofBody(BaseModel):
    proof: list[dict] = Field(default_factory=list)


class LabMemoryPatch(BaseModel):
    text: str | None = Field(default=None, max_length=2000)
    pinned: bool | None = None
    status: str | None = None
    kind: str | None = None


class LabMemoryBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    kind: str = "decision"


class LabRememberBody(BaseModel):
    query: str = Field(default="", max_length=4000)


class LabRecallUse(BaseModel):
    texts: list[str] = Field(default_factory=list)
    #: Materials Remember found, brought back into the live session.
    materials: list[str] = Field(default_factory=list, max_length=20)


class LabModelBody(BaseModel):
    #: Empty clears the standing choice: back to automatic.
    account: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=200)


class PracticePatch(BaseModel):
    pinned: bool | None = None
    #: "active" (current) or "demoted" (set aside)
    status: str | None = Field(default=None, max_length=20)
    #: Chris's correction: any of title, situation, method, why, applies_when, prerequisites.
    correction: dict | None = None


class PracticeRemember(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class LabRecallKeep(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    kind: str = "discovery"
    session_id: str = ""
    message_id: str = ""


def register_lab(api: FastAPI, app) -> None:
    lab = app.lab
    brain = app.brain

    def guarded(fn):
        try:
            return fn()
        except (LabRefused, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, exc.words) from None
        except WorkRefused as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None

    @api.get("/v1/lab/projects")
    def lab_projects():
        return {"projects": lab.projects()}

    @api.post("/v1/lab/projects")
    def lab_create(body: LabProjectBody):
        return guarded(lambda: lab.create_project(body.folder, body.title, project_id=body.project_id))

    @api.get("/v1/projects/{project_id}/lab-folders")
    def project_lab_folders(project_id: str):
        """Where this project's code probably lives, to open it in LAB without typing a path."""
        return guarded(lambda: {"folders": lab.folder_suggestions(project_id)})

    @api.post("/v1/projects/{project_id}/systems")
    def project_add_system(project_id: str, body: SystemBody):
        """Work on this project in another system too. LAB is joined by giving the project a folder (above)."""
        from ..projects import COLLECTIVE
        if body.system != COLLECTIVE:
            raise HTTPException(409, "A project joins LAB by opening its folder there.")
        return guarded(lambda: {"systems": sorted(app.projects.add_system(project_id, COLLECTIVE))})

    @api.get("/v1/lab/folders")
    def lab_folders():
        """Folders that look like projects, for choosing one without typing a path."""
        known = {p["folder"] for p in lab.projects()}
        found = []
        for root in (Path.home() / "Projects", Path.home() / "Work", Path.home() / "src", Path.home() / "code"):
            if not root.is_dir():
                continue
            try:
                children = sorted((c for c in root.iterdir() if c.is_dir() and not c.name.startswith(".")),
                                  key=lambda c: -c.stat().st_mtime)
            except OSError:
                continue
            for child in children[:60]:
                if (child / ".git").exists() or any((child / m).exists() for m in
                                                    ("package.json", "pyproject.toml", "Cargo.toml", "go.mod",
                                                     "project.godot")):
                    found.append({"folder": str(child), "name": child.name, "known": str(child) in known})
        return {"folders": found[:40]}

    @api.get("/v1/lab/shape")
    def lab_shape(text: str = "", project: str = ""):
        """What sending this would do, shown under the composer while Chris types (and who will answer)."""
        return lab.preview(project, text)

    @api.get("/v1/lab/projects/{project_id}/pulse")
    def lab_pulse(project_id: str):
        return guarded(lambda: lab.pulse(project_id))

    @api.get("/v1/lab/projects/{project_id}/thread")
    def lab_thread(project_id: str):
        return guarded(lambda: lab.thread(project_id))

    @api.post("/v1/lab/projects/{project_id}/turns")
    def lab_send(project_id: str, body: LabTurnBody):
        return guarded(lambda: lab.send(project_id, body.text, mode=body.mode, materials=body.materials, client=body.client))

    @api.post("/v1/lab/projects/{project_id}/stop")
    def lab_stop(project_id: str):
        return guarded(lambda: lab.stop(project_id))

    @api.get("/v1/lab/turns/{turn_id}")
    def lab_turn(turn_id: str):
        return guarded(lambda: lab.turn_detail(turn_id))

    @api.post("/v1/lab/turns/{turn_id}/approve")
    def lab_approve(turn_id: str):
        return guarded(lambda: {"turn": lab.approve(turn_id).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/adjust")
    def lab_adjust(turn_id: str, body: LabAdjustBody):
        return guarded(lambda: {"turn": lab.adjust(turn_id, body.text).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/discard")
    def lab_discard(turn_id: str):
        return guarded(lambda: {"turn": lab.discard(turn_id).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/undo")
    def lab_undo(turn_id: str):
        return guarded(lambda: lab.undo(turn_id))

    @api.post("/v1/lab/turns/{turn_id}/redo")
    def lab_redo(turn_id: str):
        return guarded(lambda: lab.redo(turn_id))

    @api.post("/v1/lab/turns/{turn_id}/prove")
    def lab_prove(turn_id: str):
        return guarded(lambda: {"turn": lab.prove(turn_id)})

    @api.put("/v1/lab/projects/{project_id}/proof")
    def lab_set_proof(project_id: str, body: LabProofBody):
        return guarded(lambda: lab.set_proof(project_id, body.proof))

    # ── Try It and Show Me ───────────────────────────────────────────────────
    @api.post("/v1/lab/turns/{turn_id}/try")
    def lab_try(turn_id: str):
        return guarded(lambda: {"turn": lab.approve(turn_id, isolated=True).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/keep")
    def lab_keep(turn_id: str, agent_id: str = "", anyway: bool = False):
        return guarded(lambda: {"turn": lab.keep(turn_id, agent_id=agent_id, force=anyway).as_product()})

    # ── Agent Room: hidden unless asked for ─────────────────────────────────
    @api.get("/v1/lab/turns/{turn_id}/room")
    def lab_room(turn_id: str):
        return guarded(lambda: lab.room(turn_id))

    @api.post("/v1/lab/agents/{agent_id}/say")
    def lab_say_to_agent(agent_id: str, body: LabAdjustBody):
        return guarded(lambda: lab.say_to_agent(agent_id, body.text))

    @api.post("/v1/lab/turns/{turn_id}/set-aside")
    def lab_set_aside(turn_id: str):
        return guarded(lambda: {"turn": lab.set_aside(turn_id).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/here")
    def lab_here(turn_id: str):
        return guarded(lambda: {"turn": lab.redo_here(turn_id).as_product()})

    @api.post("/v1/lab/turns/{turn_id}/show")
    def lab_show(turn_id: str):
        return guarded(lambda: {"turn": _product(lab.show(turn_id))})

    # ── who does the work (advanced layer) ───────────────────────────────────
    @api.get("/v1/lab/projects/{project_id}/model")
    def lab_model(project_id: str):
        return guarded(lambda: lab.model_settings(project_id))

    @api.put("/v1/lab/projects/{project_id}/model")
    def lab_set_model(project_id: str, body: LabModelBody):
        return guarded(lambda: lab.set_model(project_id, body.account, body.model))

    # ── sessions ─────────────────────────────────────────────────────────────
    @api.post("/v1/lab/projects/{project_id}/sessions/close")
    def lab_close_session(project_id: str):
        return guarded(lambda: lab.close_session(project_id))

    @api.post("/v1/lab/sessions/{session_id}/consolidate")
    def lab_reconsolidate(session_id: str):
        return guarded(lambda: lab.reconsolidate(session_id))

    # ── the Project Brain: a project capability, not a LAB one ──────────────
    @api.get("/v1/lab/projects/{project_id}/brain")
    def lab_brain(project_id: str):
        return guarded(lambda: lab.brain_view(project_id))

    @api.get("/v1/projects/{project_id}/brain")
    def project_brain(project_id: str):
        return guarded(lambda: (app.projects.get(project_id), brain.view(project_id))[1])

    @api.post("/v1/projects/{project_id}/brain")
    def project_add_memory(project_id: str, body: LabMemoryBody):
        return guarded(lambda: (app.projects.get(project_id), brain.add(project_id, text=body.text,
                                                                        kind=body.kind))[1])

    @api.patch("/v1/brain/memory/{memory_id}")
    def project_edit_memory(memory_id: str, body: LabMemoryPatch):
        return guarded(lambda: brain.edit(memory_id, **body.model_dump()))

    @api.post("/v1/lab/projects/{project_id}/remember")
    def lab_remember(project_id: str, body: LabRememberBody):
        return guarded(lambda: lab.remember(project_id, body.query))

    @api.post("/v1/projects/{project_id}/sessions/close")
    def project_close_session(project_id: str):
        """Fresh start from any system: archive the project's one live session; the Brain consolidates it."""
        def close():
            app.projects.get(project_id)
            if app.work.active(project_id):
                raise LabRefused("Work is still running on this project; let it finish or stop it first.")
            if lab.store.is_lab(project_id):
                return lab.close_session(project_id)
            session = brain.close_session(project_id, system="collective")
            return {"session": session.as_product() if session else None}
        return guarded(close)

    @api.post("/v1/projects/{project_id}/remember")
    def project_remember(project_id: str, body: LabRememberBody):
        return guarded(lambda: (app.projects.get(project_id), brain.remember(project_id, body.query))[1])

    # ── Practice Memory: how the project has learned to succeed ─────────────
    @api.get("/v1/projects/{project_id}/practices")
    def project_practices(project_id: str):
        def listed():
            app.projects.get(project_id)
            practices = brain.practices
            return {"practices": [practices.view(p) for p in practices.store.list(project_id)],
                    "history": [practices.view(p) for p in practices.store.list(project_id, status=None)
                                if p.status != "active"]}
        return guarded(listed)

    @api.get("/v1/brain/practices/{practice_id}")
    def practice_detail(practice_id: str):
        def detail():
            view = brain.practices.view(brain.practices.store.get(practice_id))
            view["history"] = brain.practices.history(practice_id)[1:]
            view["uses"] = len(brain.practices.store.uses(practice_id=practice_id))
            return view
        return guarded(detail)

    @api.patch("/v1/brain/practices/{practice_id}")
    def practice_edit(practice_id: str, body: PracticePatch):
        return guarded(lambda: brain.practices.edit(practice_id, pinned=body.pinned, status=body.status,
                                                    correction=body.correction))

    @api.post("/v1/brain/practices/{practice_id}/promote")
    def practice_promote(practice_id: str):
        """Chris: make this project practice a reusable technique (still checked for project specifics)."""
        return guarded(lambda: brain.practices.library.promote(practice_id, by="chris"))

    @api.post("/v1/brain/practices/{practice_id}/keep-local")
    def practice_keep_local(practice_id: str):
        return guarded(lambda: brain.practices.library.keep_local(practice_id))

    @api.get("/v1/practice-library")
    def practice_library(q: str = "", project_id: str = "", status: str = "active"):
        """Reusable techniques: search by task words, or those learned from one project."""
        library = brain.practices.library
        return guarded(lambda: {"practices": library.search(q, limit=40, status=status or None,
                                                            source_project=project_id)})

    @api.get("/v1/practice-library/{library_id}")
    def practice_library_entry(library_id: str):
        library = brain.practices.library
        return guarded(lambda: library.view(library.store.get(library_id)))

    @api.patch("/v1/practice-library/{library_id}")
    def practice_library_edit(library_id: str, body: PracticePatch):
        return guarded(lambda: brain.practices.library.edit(library_id, pinned=body.pinned, status=body.status))

    @api.post("/v1/projects/{project_id}/practices/know")
    def practice_know(project_id: str, body: PracticeRemember):
        """ "Do we know a good way to …?" — this project's practices and the reusable library, with provenance."""
        def answer():
            app.projects.get(project_id)
            found = brain.practices.library.know(project_id, body.text)
            if found is None:
                found = brain.practices.library.know(project_id, f"do we know {body.text}")
            return found
        return guarded(answer)

    @api.post("/v1/projects/{project_id}/practices/remember")
    def practice_remember(project_id: str, body: PracticeRemember):
        """"Remember this technique": capture from the live conversation, without any execution event."""
        def capture():
            app.projects.get(project_id)
            conversation = app.conversations.for_member(project_id, VERDELL_ID)
            brain.practices.remember_this(project_id, body.text, conversation_id=conversation.id if conversation else "")
            return {"considering": True}
        return guarded(capture)

    @api.post("/v1/projects/{project_id}/remember/use")
    def project_recall_use(project_id: str, body: LabRecallUse):
        return guarded(lambda: brain.use(project_id, texts=body.texts, materials=body.materials))

    @api.post("/v1/projects/{project_id}/remember/keep")
    def project_recall_keep(project_id: str, body: LabRecallKeep):
        return guarded(lambda: brain.keep_recalled(project_id, text=body.text, kind=body.kind,
                                                   session_id=body.session_id, message_id=body.message_id))


def _product(value):
    return value.as_product() if hasattr(value, "as_product") else value
