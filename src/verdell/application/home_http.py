"""Verdell Home over HTTP: one aggregated view, the universal input, Resume, and answering Needs You from Home.

Thin: the rules live in :mod:`verdell.home`. Answers go through the same backend calls as inside a project, so an
item answered on Home is the item answered. No filesystem paths leave here.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..lab.service import LabRefused
from ..routing import RouteUnavailable
from ..work import WorkRefused


class HomeSay(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class HomeResume(BaseModel):
    project_id: str = Field(default="", max_length=80)


class HomeAnswer(BaseModel):
    #: A Needs You item id from ``GET /v1/home`` (an attention id, or ``plan:<turn>``).
    item_id: str = Field(min_length=1, max_length=120)
    response: str = Field(default="approve", max_length=400)


def register_home(api: FastAPI, app) -> None:
    home, intent = app.home, app.home_intent

    def guarded(fn):
        from .project_surface import SurfaceRefused, _scrub
        try:
            return _scrub(fn())
        except RouteUnavailable as exc:
            raise HTTPException(409, exc.words) from None
        except (SurfaceRefused, LabRefused, WorkRefused, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @api.get("/v1/home")
    def home_view(visit: bool = True):
        """``visit=false`` for a refresh while Home is open: it does not start a new visit."""
        return guarded(lambda: home.view(visit=visit))

    @api.get("/v1/home/recent")
    def home_recent(since: float = 0.0, limit: int = 5):
        return guarded(lambda: {"recently": home.recently(since=since, limit=max(1, min(limit, 20)))})

    @api.post("/v1/home/say")
    def home_say(body: HomeSay):
        return guarded(lambda: intent.say(body.text))

    @api.post("/v1/home/resume")
    def home_resume(body: HomeResume):
        return guarded(lambda: home.resume(body.project_id))

    @api.post("/v1/home/answer")
    def home_answer(body: HomeAnswer):
        def answer():
            if body.item_id.startswith("plan:"):
                turn = app.lab.store.turn(body.item_id.split(":", 1)[1])
                action = {"approve": lambda: app.lab.approve(turn.id), "try": lambda: app.lab.approve(
                    turn.id, isolated=True), "discard": lambda: app.lab.discard(turn.id)}.get(body.response)
                if action is None:
                    raise ValueError("Approve, try it first, or set it aside.")
                action()
                return {"ok": True, "project_id": turn.project_id}
            item = app.attention.get(body.item_id)
            return {"ok": True, "project_id": item.project_id,
                    "result": app.product.respond_attention(item.id, body.response)}
        return guarded(answer)
