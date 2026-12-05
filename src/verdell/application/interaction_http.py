"""Verdell's style and attention mode, and the focus they drive, over HTTP. One API for LAB, the Collective and mobile."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field


class StyleBody(BaseModel):
    preset: str | None = Field(default=None, max_length=40)
    length: str | None = Field(default=None, max_length=20)
    tone: str | None = Field(default=None, max_length=20)
    formality: str | None = Field(default=None, max_length=20)
    candor: str | None = Field(default=None, max_length=20)
    initiative: str | None = Field(default=None, max_length=20)
    instruction: str | None = Field(default=None, max_length=2000)
    adhd_mode: bool | None = None
    #: Project override only: keys that should inherit the global setting again.
    clear: list[str] = Field(default_factory=list, max_length=10)


class ObjectiveBody(BaseModel):
    text: str = Field(default="", max_length=400)


def register_interaction(api: FastAPI, app) -> None:
    settings = app.interaction

    def project(project_id: str):
        try:
            return app.projects.get(project_id)
        except LookupError:
            raise HTTPException(404, "no such project") from None

    def valid(fn):
        try:
            return fn()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.get("/v1/interaction")
    def interaction_view():
        return settings.view()

    @api.put("/v1/interaction")
    def interaction_put(body: StyleBody):
        valid(lambda: settings.put_global(body.model_dump(exclude_none=True, exclude={"clear"})))
        return settings.view()

    @api.get("/v1/projects/{project_id}/interaction")
    def project_interaction(project_id: str):
        project(project_id)
        return settings.view(project_id)

    @api.put("/v1/projects/{project_id}/interaction")
    def project_interaction_put(project_id: str, body: StyleBody):
        project(project_id)
        valid(lambda: settings.put_override(project_id, body.model_dump(exclude_none=True)))
        return settings.view(project_id)

    @api.delete("/v1/projects/{project_id}/interaction")
    def project_interaction_clear(project_id: str):
        project(project_id)
        settings.clear_override(project_id)
        return settings.view(project_id)

    @api.get("/v1/projects/{project_id}/focus")
    def project_focus(project_id: str):
        """The one next thing, what can wait, the objective, and (after a break) where Chris was. No model call."""
        project(project_id)
        return {**app.focus.now(project_id), "adhd_mode": settings.effective(project_id).adhd_mode}

    @api.put("/v1/projects/{project_id}/focus/objective")
    def project_focus_objective(project_id: str, body: ObjectiveBody):
        project(project_id)
        return {"objective": app.focus.set_objective(project_id, body.text)}

    @api.get("/v1/projects/{project_id}/routing")
    def project_routing(project_id: str):
        """How automatic routing has gone on this project: the plan, who decided, and what happened. No leaderboard."""
        project(project_id)
        rows = app.route_outcomes.summary(project_id)
        return {"history": app.route_outcomes.history(project_id),
                "turns": [{k: r[k] for k in ("subject_id", "kind", "tier", "decided_by", "reason", "model",
                                             "overridden", "escalated", "repairs", "proof", "accepted", "tokens",
                                             "cost_usd", "elapsed_s", "created_at")} for r in rows]}
