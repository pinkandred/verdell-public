"""The project surface over HTTP (see :mod:`.project_surface`): any client, one project."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..lab.service import LabRefused
from ..routing import RouteUnavailable
from ..work import WorkRefused
from .project_surface import ProjectSurface, SurfaceRefused


class SayBody(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    #: Project materials attached to the words (ids from the Materials API).
    materials: list[str] = Field(default_factory=list, max_length=20)
    #: Empty lets Verdell decide (think, act, propose, try, show) from the words.
    mode: str = Field(default="", max_length=10)
    #: An explicit working system ("lab", "collective") for this turn; empty lets Verdell choose per turn.
    system: str = Field(default="", max_length=20)


class ActBody(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    #: The turn, experiment or Needs You item the action is about.
    target: str = Field(default="", max_length=120)
    text: str = Field(default="", max_length=8000)
    materials: list[str] = Field(default_factory=list, max_length=20)


def register_surface(api: FastAPI, app) -> None:
    surface = ProjectSurface(app)
    app.surface = surface

    def guarded(fn):
        try:
            return fn()
        except RouteUnavailable as exc:
            raise HTTPException(409, exc.words) from None
        except (SurfaceRefused, LabRefused, WorkRefused, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @api.get("/v1/surface/projects")
    def surface_projects():
        return {"projects": surface.projects()}

    @api.get("/v1/projects/{project_id}/now")
    def project_now(project_id: str):
        return guarded(lambda: surface.now(project_id))

    @api.post("/v1/projects/{project_id}/say")
    def project_say(project_id: str, body: SayBody):
        return guarded(lambda: surface.say(project_id, body.text, materials=body.materials, mode=body.mode,
                                           system=body.system))

    @api.post("/v1/projects/{project_id}/act")
    def project_act(project_id: str, body: ActBody):
        return guarded(lambda: surface.act(project_id, body.action, target=body.target, text=body.text,
                                           materials=body.materials))
