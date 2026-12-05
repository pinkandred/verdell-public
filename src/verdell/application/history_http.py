"""Time Machine's HTTP surface: one project history for LAB, the Collective and the phone. Thin: every rule lives in
:mod:`verdell.history`."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..history.restore import RestoreRefused


class HistoryAsk(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    #: Asked from a material ("what was happening when this was created?").
    material_id: str = Field(default="", max_length=80)


class RestorePlanBody(BaseModel):
    #: "before the landing change", "the version that produced this screenshot", "as it was yesterday"
    text: str = Field(min_length=1, max_length=2000)
    material_id: str = Field(default="", max_length=80)
    #: Or a point picked from history: an event and which side of it.
    event_id: str = Field(default="", max_length=80)
    which: str = Field(default="before", max_length=10)


class RestoreConfirm(BaseModel):
    #: Files with work no checkpoint has seen would be overwritten (they are kept in the checkpoint taken first).
    accept_risk: bool = False


def register_history(api: FastAPI, app) -> None:
    machine = app.history

    def guarded(fn):
        try:
            return fn()
        except (RestoreRefused, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None

    @api.post("/v1/projects/{project_id}/history/ask")
    def history_ask(project_id: str, body: HistoryAsk):
        return guarded(lambda: machine.ask(project_id, body.question, material_id=body.material_id))

    @api.get("/v1/projects/{project_id}/history")
    def history_timeline(project_id: str, since: float | None = None, until: float | None = None, limit: int = 40,
                         detail: bool = False):
        return guarded(lambda: machine.timeline(project_id, since=since, until=until, limit=max(1, min(limit, 200)),
                                                min_weight=0 if detail else 1))

    @api.get("/v1/projects/{project_id}/history/at")
    def history_at(project_id: str, t: float):
        return guarded(lambda: machine.snapshot(project_id, t))

    @api.get("/v1/history/events/{event_id}")
    def history_event(event_id: str):
        return guarded(lambda: machine.event(event_id))

    @api.get("/v1/materials/{material_id}/history")
    def material_history(material_id: str):
        def traced():
            project_id = app.ledger.get(material_id).project_id
            return machine.trace(project_id, material_id)
        return guarded(traced)

    @api.post("/v1/projects/{project_id}/history/restore")
    def history_restore_plan(project_id: str, body: RestorePlanBody):
        def plan():
            app.projects.get(project_id)
            if body.event_id:
                event = machine.events.get(body.event_id)
                if event.project_id != project_id:
                    raise LookupError(body.event_id)
                which = "after" if body.which == "after" else "before"
                from ..history.restore import _subject_of
                point = machine.restore._point(event, which, why=f"{which} “{_subject_of(event)}”")
                return machine.restore.plan(project_id, point)
            return machine.restore.plan_from_words(project_id, body.text, material_id=body.material_id)
        return guarded(plan)

    @api.post("/v1/history/restore/{plan_id}/confirm")
    def history_restore_confirm(plan_id: str, body: RestoreConfirm):
        return guarded(lambda: machine.restore.confirm(plan_id, accept_risk=body.accept_risk))

    @api.post("/v1/history/events/{event_id}/undo")
    def history_restore_undo(event_id: str):
        return guarded(lambda: machine.restore.undo(event_id))
