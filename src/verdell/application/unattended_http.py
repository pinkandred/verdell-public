"""Scheduled and unattended project work over HTTP: the same service as the words, for web now and mobile later.

Creating is normally done in words (the project composer or Home); ``POST /v1/unattended`` takes the same words.
No filesystem paths leave here.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


class ScheduleWords(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=2000)


class ScheduleChange(BaseModel):
    #: ``pause``, ``resume``, ``cancel`` or ``run_now``.
    action: str = Field(min_length=1, max_length=20)


class UnattendedSettings(BaseModel):
    enabled: bool | None = None
    continue_approved: bool | None = None


def register_unattended(api: FastAPI, app) -> None:
    service = app.unattended

    def guarded(fn):
        from .project_surface import _scrub
        try:
            return _scrub(fn())
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @api.get("/v1/unattended")
    def unattended_list(project_id: str = ""):
        return guarded(lambda: {"scheduled": service.everything(project_id or None), "settings": service.settings()})

    @api.post("/v1/unattended")
    def unattended_create(body: ScheduleWords):
        from ..unattended import words

        def create():
            app.projects.get(body.project_id)
            said = words(app, body.project_id, body.text)
            if said is None:
                raise ValueError("That doesn't say when — add a time or a condition (tonight, every Friday, when "
                                 "Claude is back…).")
            return said
        return guarded(create)

    @api.get("/v1/unattended/away")
    def unattended_away(since: float = 0.0):
        return guarded(lambda: service.away(since or service.clock() - 86400, adhd=service._adhd("")))

    @api.get("/v1/unattended/{intent_id}")
    def unattended_get(intent_id: str):
        return guarded(lambda: {**service.view(service.store.get(intent_id)),
                                "history": service.store.runs(intent_id=intent_id)[-10:]})

    @api.patch("/v1/unattended/{intent_id}")
    def unattended_change(intent_id: str, body: ScheduleChange):
        def change():
            actions = {"pause": service.pause, "resume": service.resume, "cancel": service.cancel,
                       "run_now": lambda i: service.store.update(i, state="active", next_at=service.clock(), lock="")}
            if body.action not in actions:
                raise ValueError("pause, resume, cancel or run_now")
            return service.view(actions[body.action](intent_id))
        return guarded(change)

    @api.put("/v1/unattended/settings")
    def unattended_settings(body: UnattendedSettings):
        return guarded(lambda: service.set_settings(body.model_dump(exclude_none=True)))
