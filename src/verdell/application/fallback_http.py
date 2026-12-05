"""Automatic fallback over HTTP: Chris's preferences (in words or as settings) and what is known to be unavailable.

Thin: the rules live in :mod:`verdell.resilience`. Nothing here returns raw provider errors or credentials.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from ..resilience import preferences as fallback_preferences


class FallbackBody(BaseModel):
    #: ``auto`` (continue with an equivalent route), ``ask`` (ask before switching) or ``off`` (never switch).
    mode: str | None = Field(default=None, max_length=10)
    ask_costlier: bool | None = None
    allow_openrouter: bool | None = None
    #: Standing rules, each ``{"when": "claude", "use": "codex"}``; the full list replaces the saved one.
    rules: list[dict] | None = Field(default=None, max_length=20)
    never: list[str] | None = Field(default=None, max_length=20)
    #: A preference in words ("if Claude is unavailable, just use Codex").
    text: str = Field(default="", max_length=400)


class FallbackAnswer(BaseModel):
    accept: bool = True
    #: Try the preferred model again instead (Chris's word outweighs remembered evidence for this attempt).
    retry: bool = False
    #: Which offered route to continue with; empty takes the first offer.
    route_id: str = Field(default="", max_length=80)


def register_fallback(api: FastAPI, app) -> None:
    resilience = app.resilience

    @api.get("/v1/fallback")
    def fallback_view():
        return resilience.view()

    @api.put("/v1/fallback")
    def fallback_put(body: FallbackBody):
        said = ""
        if body.text.strip():
            read = fallback_preferences.read(body.text)
            if read is None:
                raise HTTPException(422, "That doesn't read as a fallback preference.")
            _, said = fallback_preferences.apply(resilience.preferences, read)
        patch = body.model_dump(exclude={"text"}, exclude_none=True)
        if patch.get("mode") is not None and patch["mode"] not in fallback_preferences.MODES:
            raise HTTPException(422, "mode is auto, ask or off")
        if patch:
            resilience.preferences.patch(patch)
        return {**resilience.view(), "said": said}

    @api.post("/v1/lab/turns/{turn_id}/fallback")
    def lab_fallback(turn_id: str, body: FallbackAnswer):
        from ..lab.service import LabRefused
        try:
            fallback = app.lab.fallback
            turn = (fallback.retry_preferred(turn_id) if body.retry
                    else fallback.accept(turn_id, route_id=body.route_id) if body.accept else fallback.decline(turn_id))
        except LabRefused as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        return {"turn": turn.as_product()}
