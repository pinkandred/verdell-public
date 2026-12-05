"""Loopback HTTP application. The UI is a client of verdell-next semantics, not of Hermes."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

import hmac

from .. import __version__
from ..executions import Author
from ..identity import VERDELL_ID
from ..routing import RouteUnavailable
from ..runtime.hermes_backend import RuntimeNotRunning
from ..schedules import ScheduleInvalid
from ..work import WorkRefused, WorkService
from ..workbench import WorkbenchInvalid
from .product import MemberBusy, ProductService

UI_DIST = Path(__file__).resolve().parents[3] / "ui" / "dist"


class MessageBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=20000)
    project_id: str = Field(default="", max_length=80)
    file_ids: list[str] = Field(default_factory=list)


class ProposalAction(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    proposal_id: str = Field(min_length=1, max_length=80)
    #: Reroll with direction: what Chris wants changed ("more 60s acid poster, less DMT geometry").
    direction: str = Field(default="", max_length=4000)


class ConceptAction(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    direction: str = Field(default="", max_length=4000)
    retain: str = Field(default="", max_length=4000)
    candidate_ids: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)


class SessionBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)


class ConversationBody(BaseModel):
    session_id: str = Field(default="", max_length=120)
    agent_id: str = Field(default="", max_length=80)
    route: str = Field(default="", max_length=80)
    project_context: str = Field(default="", max_length=20000)


class TurnBody(BaseModel):
    user_text: str = Field(min_length=1, max_length=20000)


class ProviderCreate(BaseModel):
    family: str = Field(min_length=1, max_length=80)
    label: str = ""
    id: str = ""
    base_url: str = ""
    default_model: str = ""
    secret: str = ""


class ProviderPatch(BaseModel):
    enabled: bool | None = None
    default_model: str | None = None
    label: str | None = None
    base_url: str | None = None


class CredentialBody(BaseModel):
    secret: str = Field(min_length=1, max_length=16000)


class RouteWrite(BaseModel):
    account: str = ""
    model: str = ""
    fallback_account: str = ""
    fallback_model: str = ""
    backend: str = "provider"


class AgentPatch(BaseModel):
    provider_account: str | None = None
    model: str | None = None
    description: str | None = None
    enabled: bool | None = None


class SettingsPatch(BaseModel):
    orchestration: dict | None = None


class AutonomyBody(BaseModel):
    profile: str = "balanced"
    custom: dict = Field(default_factory=dict)


class ReferenceBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=120)
    artifact_id: str = Field(min_length=1, max_length=80)
    action: str = Field(min_length=1, max_length=20)


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=20000)


class OnBody(BaseModel):
    on: bool = True


class AttentionBody(BaseModel):
    kind: str = ""
    id: str = Field(min_length=1, max_length=80)
    response: str = Field(default="", max_length=4000)


class ResponseBody(BaseModel):
    response: str = Field(default="", max_length=4000)


class ReviewBody(BaseModel):
    decision: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=4000)


class MarkBody(BaseModel):
    mark: str = Field(min_length=1, max_length=20)
    on: bool = True
    note: str = Field(default="", max_length=2000)


class CanonBody(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    content: str = Field(default="", max_length=8000)
    category: str = "Other"
    source_artifact_id: str = ""


class ScheduleBody(BaseModel):
    title: str = Field(default="", max_length=120)
    instructions: str = Field(default="", max_length=8000)
    when: str = Field(default="", max_length=120)
    when_text: str = Field(default="", max_length=200)
    member_id: str = ""
    project_id: str = ""


class SchedulePatch(BaseModel):
    title: str | None = None
    instructions: str | None = None
    when: str | None = None
    when_text: str | None = None
    paused: bool | None = None


class CouncilBody(BaseModel):
    project_id: str = Field(min_length=1, max_length=80)
    question: str = Field(min_length=1, max_length=4000)
    agent_ids: list[str] = Field(default_factory=list)
    previous_session_id: str = ""


class ConnectionBody(BaseModel):
    kind: str = "custom"
    name: str = ""
    label: str = ""
    project_path: str = ""
    command: str = ""
    args: list[str] = Field(default_factory=list)
    url: str = ""
    projects: list[str] | str = "all"
    enabled: bool = True


class VisionModelBody(BaseModel):
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=200)
    sees: bool = True


class MemberCraftBody(BaseModel):
    specialist_id: str = ""
    project_id: str = ""


class ProductionBody(BaseModel):
    godot_project_path: str | None = None


class EnvironmentBody(BaseModel):
    backend: str | None = None
    image: str = ""
    max_parallel: int | None = None


class FolderBody(BaseModel):
    path: str = Field(min_length=1, max_length=4000)
    mode: str = "write"
    project_id: str = ""


class PresentationPatch(BaseModel):
    experience: str | None = None
    appearance: str | None = None
    expression: str | None = None


def build_app(product: ProductService, *, bind: str = "127.0.0.1:17650") -> FastAPI:
    api = FastAPI(title="Verdell", version=__version__)

    @api.middleware("http")
    async def note_client(request, call_next):
        # The mobile gateway stamps what it forwards; everything else is the workstation (see verdell.presence).
        from ..presence import CLIENT, client_of
        token = CLIENT.set(client_of(request.headers.get("x-verdell-client")))
        try:
            return await call_next(request)
        finally:
            CLIENT.reset(token)

    @api.middleware("http")
    async def strip_browser_api_prefix(request, call_next):
        # The existing UI calls `/api/v1/...`. Vite's proxy strips that prefix;
        # the same-origin server does it here so the UI does not change.
        path = request.scope.get("path", "")
        if path.startswith("/api/"):
            request.scope["path"] = path[4:]
        return await call_next(request)

    @api.get("/")
    def index():
        return _spa("")

    @api.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "bind": bind, "provider": "", "model": "", "tools": 0}

    from .lab_http import register_lab
    register_lab(api, product.app)
    from .materials_http import register_materials
    register_materials(api, product.app)
    from .surface_http import register_surface
    register_surface(api, product.app)
    from .interaction_http import register_interaction
    register_interaction(api, product.app)
    from .history_http import register_history
    register_history(api, product.app)
    from .fallback_http import register_fallback
    register_fallback(api, product.app)
    from .home_http import register_home
    register_home(api, product.app)
    from .unattended_http import register_unattended
    register_unattended(api, product.app)

    @api.get("/v1/product/projects")
    def product_projects():
        return {"projects": product.projects()}

    @api.get("/v1/product/projects/{project_id}/objective")
    def product_objective(project_id: str):
        try:
            return product.current_objective(project_id)
        except LookupError:
            raise HTTPException(404, "No such project.") from None

    @api.get("/v1/product/projects/{project_id}/workbench")
    def product_workbench(project_id: str):
        try:
            return product.workbench(project_id)
        except LookupError:
            raise HTTPException(404, "No such project.") from None

    @api.post("/v1/product/projects/{project_id}/plan")
    def product_plan(project_id: str):
        try:
            return product.plan_objective(project_id)
        except LookupError:
            raise HTTPException(404, "No such project.") from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.get("/v1/product/projects/{project_id}/concept")
    def product_concept(project_id: str):
        try:
            product.app.projects.get(project_id)
        except LookupError:
            raise HTTPException(404, "No such project.") from None
        return {"concept": product.enrich_concept(product.concepting.card(project_id))}

    @api.post("/v1/product/projects/{project_id}/concept")
    def product_concept_decide(project_id: str, body: ConceptAction):
        try:
            return product.decide_concept(
                project_id, action=body.action, direction=body.direction, retain=body.retain,
                candidate_ids=body.candidate_ids or None, labels=body.labels or None)
        except LookupError:
            raise HTTPException(404, "No such project or concept.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.get("/v1/product/drafts")
    def product_drafts():
        return {"drafts": product.drafts()}

    @api.get("/v1/product/sessions/{session_id}")
    def product_session(session_id: str):
        return product.session_view(session_id)

    @api.post("/v1/product/approve")
    def product_approve(body: ProposalAction):
        try:
            return product.approve_proposal(session_id=body.session_id, proposal_id=body.proposal_id)
        except MemberBusy as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError:
            raise HTTPException(404, "No such proposal.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.post("/v1/product/reroll")
    def product_reroll(body: ProposalAction):
        try:
            reply = product.reroll_proposal(session_id=body.session_id, proposal_id=body.proposal_id,
                                            direction=body.direction)
            if reply.get("proposal"):
                reply["proposal"] = product.proposal_card(body.session_id) or reply["proposal"]
            return reply
        except MemberBusy as exc:
            raise HTTPException(409, str(exc)) from None
        except LookupError:
            raise HTTPException(404, "No such proposal.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.post("/v1/product/crystallization/cancel")
    def product_crystallization_cancel(body: SessionBody):
        return product.cancel_crystallization(session_id=body.session_id)

    @api.post("/v1/product/defer")
    def product_defer(body: ProposalAction):
        try:
            return product.defer_proposal(session_id=body.session_id, proposal_id=body.proposal_id)
        except LookupError:
            raise HTTPException(404, "No such proposal.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @api.post("/v1/product/messages")
    def product_message(body: MessageBody):
        project_id = body.project_id or (body.session_id if body.session_id.startswith("prj_") else "")
        from ..presence import mark
        mark(product.app, project_id)
        if project_id:
            conversation = product.app.conversations.for_member(project_id, VERDELL_ID)
            product.app.brain.practices.hear(project_id, body.text,
                                             conversation_id=conversation.id if conversation else "")
        try:
            text = body.text
            if body.file_ids and project_id.startswith("prj_"):
                ids = [fid for fid in body.file_ids if _exists(product, fid)]
                if ids:
                    conversation = product.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
                    product.app.materials.attach(project_id, ids, conversation_id=conversation.id)
                    names = [product.app.materials.card(i)["name"] for i in ids]
                    text += "\n\n(Chris attached: " + ", ".join(names) + ". They are handed to you as project materials.)"
            return product.converse_verdell(
                session_id=body.session_id, text=text, project_id=project_id,
                author=Author("human", "chris"), role="conversation", timeout=WorkService.QUICK_WAIT)
        except MemberBusy as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except WorkRefused as exc:
            raise HTTPException(409, str(exc)) from None

    @api.post("/v1/product/references/upload")
    async def contribute_reference(request: Request, session_id: str, name: str = "reference", note: str = ""):
        data = await request.body()
        try:
            return product.contribute_reference(session_id, name=name, data=data, note=note,
                                                media_type=request.headers.get("Content-Type", ""))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/v1/product/references")
    def reference_action(body: ReferenceBody):
        try:
            return product.reference_action(body.session_id, body.artifact_id, body.action)
        except LookupError:
            raise HTTPException(404, "No such reference.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.get("/v1/product/references/{session_id}/{artifact_id}/content")
    def reference_content(session_id: str, artifact_id: str):
        try:
            data, media_type, _title = product.reference_bytes(session_id, artifact_id)
        except LookupError:
            raise HTTPException(404, "No such reference.") from None
        return Response(content=data, media_type=media_type or "application/octet-stream")

    @api.get("/v1/product/studio")
    def product_studio():
        return product.studio()

    # ── real work: control ───────────────────────────────────────────────────
    @api.post("/v1/product/work/{work_id}/stop")
    def work_stop(work_id: str):
        try:
            return product.app.work.stop(work_id, "human:chris")
        except LookupError:
            raise HTTPException(404, "No such work.") from None

    @api.post("/v1/product/work/{work_id}/guide")
    def work_guide(work_id: str, body: TextBody):
        try:
            return product.app.work.guide(work_id, body.text, "human:chris")
        except LookupError:
            raise HTTPException(404, "No such work.") from None
        except (ValueError, WorkRefused) as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.post("/v1/product/work/{work_id}/retry")
    def work_retry(work_id: str):
        try:
            return product.app.work.retry(work_id, "human:chris")
        except LookupError:
            raise HTTPException(404, "No such work.") from None
        except (ValueError, WorkRefused) as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.post("/v1/product/projects/{project_id}/pieces/{piece_id}/run")
    def run_piece(project_id: str, piece_id: str):
        try:
            piece = product.app.workbench.get_piece(piece_id)
            if piece.project_id != project_id:
                raise LookupError(piece_id)
            record = product.app.work.run_piece(piece.id, author="human:chris")
            return {"started": record.title, "work_id": record.id}
        except LookupError:
            raise HTTPException(404, "No such work piece.") from None
        except (WorkRefused, WorkbenchInvalid, ValueError) as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.post("/v1/product/projects/{project_id}/hand-over")
    def hand_over(project_id: str, body: OnBody):
        try:
            return product.app.work.hand_over(project_id, body.on, "human:chris")
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        except WorkRefused as exc:
            raise HTTPException(409, str(exc)) from None

    # ── attention, review, canon ─────────────────────────────────────────────
    @api.post("/v1/product/projects/{project_id}/attention")
    def project_attention(project_id: str, body: AttentionBody):
        try:
            result = product.respond_attention(body.id, body.response)
        except LookupError:
            raise HTTPException(404, "That decision is no longer open.") from None
        except (ValueError, PermissionError, WorkRefused) as exc:
            raise HTTPException(409, str(exc)) from None
        return {"reply": "", "project_id": project_id if project_id.startswith("prj_") else None, **result}

    @api.post("/v1/product/attention/{item_id}")
    def attention(item_id: str, body: ResponseBody):
        try:
            return product.respond_attention(item_id, body.response)
        except LookupError:
            raise HTTPException(404, "That decision is no longer open.") from None
        except (ValueError, PermissionError, WorkRefused) as exc:
            raise HTTPException(409, str(exc)) from None

    @api.post("/v1/product/artifacts/{artifact_id}/review")
    def review_artifact(artifact_id: str, body: ReviewBody):
        try:
            return product.review_artifact(artifact_id, body.decision, body.note)
        except LookupError:
            raise HTTPException(404, "No such work.") from None
        except (ValueError, PermissionError) as exc:
            raise HTTPException(409, str(exc)) from None

    @api.post("/v1/product/artifacts/{artifact_id}/mark")
    def mark_artifact(artifact_id: str, body: MarkBody):
        try:
            return product.mark_artifact(artifact_id, body.mark, body.on, body.note)
        except LookupError:
            raise HTTPException(404, "No such work.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.get("/v1/product/artifacts/{artifact_id}/versions")
    def artifact_versions(artifact_id: str):
        try:
            return {"versions": product.app.work.versions(artifact_id)}
        except LookupError:
            raise HTTPException(404, "No such work.") from None

    @api.get("/v1/usage")
    def usage():
        return product.app.usage.overview()

    @api.get("/v1/settings/seeing")
    def seeing():
        return _settings(product).seeing()

    @api.put("/v1/settings/seeing/models")
    def declare_vision_model(body: VisionModelBody):
        return _settings(product).declare_vision_model(body.provider, body.model, body.sees)

    @api.get("/v1/product/projects/{project_id}/production")
    def production(project_id: str):
        try:
            return product.production(project_id)
        except LookupError:
            raise HTTPException(404, "No such project.") from None

    @api.put("/v1/product/projects/{project_id}/production")
    def set_production(project_id: str, body: ProductionBody):
        try:
            return product.set_production(project_id, godot_project_path=body.godot_project_path)
        except LookupError:
            raise HTTPException(404, "No such project or member.") from None
        except (ValueError, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from None

    @api.put("/v1/product/members/{member_id}/craft")
    def set_member_craft(member_id: str, body: MemberCraftBody):
        try:
            return product.set_member_craft(member_id, specialist_id=body.specialist_id, project_id=body.project_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc).strip("'") or "No such member, project or craft.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/v1/product/projects/{project_id}/godot/{action}")
    def godot_action(project_id: str, action: str):
        from ..godot import GodotUnavailable
        try:
            if action == "open":
                return product.app.godot.open(project_id)
            if action == "close":
                return product.app.godot.close()
        except GodotUnavailable as exc:
            raise HTTPException(409, str(exc)) from None
        raise HTTPException(404, "Unknown Godot action.")

    @api.post("/v1/product/projects/{project_id}/canon")
    def add_canon(project_id: str, body: CanonBody):
        try:
            return {"entry": product.make_canon(project_id, title=body.title, content=body.content,
                                                category=body.category, source_artifact_id=body.source_artifact_id)}
        except LookupError:
            raise HTTPException(404, "No such project.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.delete("/v1/product/projects/{project_id}/canon/{entry_id}")
    def retire_canon(project_id: str, entry_id: str):
        try:
            entry = product.app.canon.get(entry_id)
            if entry.project_id != project_id:
                raise LookupError(entry_id)
            product.app.canon.retire(entry_id)
        except LookupError:
            raise HTTPException(404, "No such Canon entry.") from None
        return {"ok": True}

    @api.put("/v1/projects/{project_id}/autonomy")
    def put_project_autonomy(project_id: str, body: AutonomyBody):
        try:
            return {"autonomy": _settings(product).put_project_autonomy(project_id, body.profile)}
        except LookupError:
            raise HTTPException(404, "No such project.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    # ── schedules (Hermes cron) ──────────────────────────────────────────────
    @api.get("/v1/schedules")
    def schedules(project_id: str | None = None):
        return {"schedules": product.app.schedules.list(project_id)}

    @api.post("/v1/schedules")
    def create_schedule(body: ScheduleBody):
        try:
            return {"schedule": product.app.schedules.create(
                title=body.title, instructions=body.instructions, when=body.when, when_text=body.when_text,
                member_id=body.member_id or VERDELL_ID, project_id=body.project_id, created_by="human:chris")}
        except (ScheduleInvalid, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from None

    @api.patch("/v1/schedules/{schedule_id}")
    def patch_schedule(schedule_id: str, body: SchedulePatch):
        service = product.app.schedules
        try:
            view = None
            if body.title or body.instructions or body.when or body.when_text:
                view = service.update(schedule_id, title=body.title, instructions=body.instructions,
                                      when=body.when, when_text=body.when_text)
            if body.paused is True:
                view = service.pause(schedule_id)
            elif body.paused is False:
                view = service.resume(schedule_id)
            return {"schedule": view or service.view(service.store.get(schedule_id))}
        except LookupError:
            raise HTTPException(404, "No such schedule.") from None
        except ScheduleInvalid as exc:
            raise HTTPException(422, str(exc)) from None

    @api.delete("/v1/schedules/{schedule_id}")
    def delete_schedule(schedule_id: str):
        try:
            product.app.schedules.delete(schedule_id)
        except LookupError:
            raise HTTPException(404, "No such schedule.") from None
        return {"ok": True}

    @api.post("/v1/schedules/{schedule_id}/run")
    def run_schedule(schedule_id: str):
        try:
            return {"schedule": product.app.schedules.run_now(schedule_id)}
        except LookupError:
            raise HTTPException(404, "No such schedule.") from None

    @api.post("/v1/schedules/{schedule_id}/fire")
    def fire_schedule(schedule_id: str, request: Request):
        token = product.app.backend.fire_token()
        offered = request.headers.get("X-Verdell-Fire-Token", "")
        if not token or not hmac.compare_digest(token, offered):
            raise HTTPException(403, "Only Verdell's scheduler may fire a schedule.")
        try:
            return product.app.schedules.fire(schedule_id)
        except LookupError:
            raise HTTPException(404, "No such schedule.") from None
        except WorkRefused as exc:
            return {"ok": False, "summary": str(exc)}
        except RouteUnavailable as exc:
            return {"ok": False, "summary": _route_message(exc)}

    # ── council (user-invoked only) ──────────────────────────────────────────
    @api.post("/v1/councils")
    def create_council(body: CouncilBody):
        try:
            return {"council": product.app.councils.convene(project_id=body.project_id, question=body.question,
                                                            member_ids=body.agent_ids,
                                                            previous_id=body.previous_session_id)}
        except LookupError:
            raise HTTPException(404, "No such project or member.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None

    @api.get("/v1/councils")
    def list_councils(project_id: str = ""):
        return {"councils": product.app.councils.for_project(project_id) if project_id else []}

    # ── files Chris brings ───────────────────────────────────────────────────
    @api.post("/v1/projects/{project_id}/library/upload")
    async def upload_file(project_id: str, request: Request, name: str = "upload", kind: str = "doc"):
        data = await request.body()
        try:
            return {"file": product.upload(project_id, name=name, data=data,
                                           media_type=request.headers.get("Content-Type", ""))}
        except LookupError:
            raise HTTPException(404, "No such project.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    # ── connections and environment ──────────────────────────────────────────
    @api.get("/v1/settings/connections")
    def connections():
        return _settings(product).connections()

    @api.post("/v1/settings/connections")
    def add_connection(body: ConnectionBody):
        try:
            return {"connection": _settings(product).save_mcp_server(body.model_dump())}
        except (ValueError, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/v1/settings/connections/reconnect")
    def reconnect_connections():
        product.app.backend.connect_mcp()
        return _settings(product).connections()

    @api.delete("/v1/settings/connections/{name}")
    def remove_connection(name: str):
        _settings(product).remove_mcp_server(name)
        return {"ok": True}

    @api.get("/v1/settings/environment")
    def environment():
        return _settings(product).environment()

    @api.put("/v1/settings/environment")
    def set_environment(body: EnvironmentBody):
        try:
            return _settings(product).set_environment(body.model_dump(exclude_unset=True, exclude_none=True))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/v1/settings/folders")
    def add_folder(body: FolderBody):
        try:
            return _settings(product).add_folder(body.path, body.mode, body.project_id)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from None

    @api.delete("/v1/settings/folders")
    def remove_folder(path: str, project_id: str = ""):
        return _settings(product).remove_folder(path, project_id)

    @api.get("/v1/agents")
    def agents():
        return {"agents": product.agent_summaries()}

    @api.get("/v1/providers")
    def providers():
        return {"providers": _settings(product).list_providers()}

    @api.post("/v1/providers")
    def create_provider(body: ProviderCreate):
        try:
            provider = _settings(product).create_provider(body.model_dump())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return {"provider": provider}

    @api.get("/v1/providers/routes/configured")
    def configured_routes():
        return {"routes": _settings(product).list_routes()}

    @api.put("/v1/providers/routes/{scope}/{scope_id}/{role}")
    def set_route(scope: str, scope_id: str, role: str, body: RouteWrite):
        try:
            return _settings(product).set_route(scope, scope_id, role, body.model_dump())
        except LookupError:
            raise HTTPException(404, "No such provider.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.delete("/v1/providers/routes/{scope}/{scope_id}/{role}")
    def clear_route(scope: str, scope_id: str, role: str):
        try:
            _settings(product).clear_route(scope, scope_id, role)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return {"ok": True}

    @api.get("/v1/providers/routes/effective/{role}")
    def effective_named(role: str, agent_id: str = "", project_id: str = ""):
        try:
            return _settings(product).effective_route(role, agent_id=agent_id, project_id=project_id)
        except LookupError:
            raise HTTPException(404, "No such member.") from None

    @api.patch("/v1/providers/{account_id}")
    def update_provider(account_id: str, body: ProviderPatch):
        try:
            return {"provider": _settings(product).update_provider(
                account_id, body.model_dump(exclude_unset=True))}
        except LookupError:
            raise HTTPException(404, "No such provider.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None

    @api.delete("/v1/providers/{account_id}")
    def delete_provider(account_id: str):
        try:
            _settings(product).delete_provider(account_id)
        except LookupError:
            raise HTTPException(404, "No such provider.") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {"ok": True}

    @api.put("/v1/providers/{account_id}/credential")
    def put_credential(account_id: str, body: CredentialBody):
        try:
            return _settings(product).put_credential(account_id, body.secret)
        except LookupError:
            raise HTTPException(404, "No such provider.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.delete("/v1/providers/{account_id}/credential")
    def delete_credential(account_id: str):
        try:
            return _settings(product).delete_credential(account_id)
        except LookupError:
            raise HTTPException(404, "No such provider.") from None

    @api.get("/v1/providers/{account_id}/models")
    def provider_models(account_id: str):
        try:
            return {"models": _settings(product).list_models(account_id)}
        except LookupError:
            raise HTTPException(404, "No such provider.") from None

    @api.get("/v1/capabilities")
    def capabilities():
        return {"capabilities": [
            {"name": row["id"], "kind": "runtime", "description": row["label"], "available": row["available"],
             "detail": row["detail"]} for row in _settings(product).capabilities()]}

    @api.get("/v1/settings")
    def settings():
        return _settings(product).get_settings()

    @api.patch("/v1/settings")
    def patch_settings(body: SettingsPatch):
        return _settings(product).patch_settings(body.model_dump(exclude_unset=True))

    @api.get("/v1/autonomy")
    def autonomy():
        return {"autonomy": _settings(product).get_autonomy()}

    @api.put("/v1/autonomy")
    def put_autonomy(body: AutonomyBody):
        return {"autonomy": _settings(product).put_autonomy(body.profile, body.custom)}

    @api.get("/v1/presentation")
    def presentation():
        return _settings(product).get_presentation()

    @api.put("/v1/settings/presentation")
    def put_presentation(body: PresentationPatch):
        return _settings(product).put_presentation(body.model_dump(exclude_unset=True))

    @api.get("/v1/routes")
    def routes():
        return {"routes": _settings(product).list_routes()}

    @api.get("/v1/integrations")
    def integrations():
        return {"integrations": _settings(product).list_integrations()}

    @api.put("/v1/integrations/{integration_id}/credential")
    def put_integration_credential(integration_id: str, body: CredentialBody):
        try:
            return _settings(product).put_integration_credential(integration_id, body.secret)
        except LookupError:
            raise HTTPException(404, "No such integration.") from None

    @api.delete("/v1/integrations/{integration_id}/credential")
    def delete_integration_credential(integration_id: str):
        try:
            return _settings(product).delete_integration_credential(integration_id)
        except LookupError:
            raise HTTPException(404, "No such integration.") from None

    @api.get("/v1/routes/effective")
    def effective_route(role: str = "conversation", agent_id: str = "", project_id: str = ""):
        return _settings(product).effective_route(role, agent_id=agent_id, project_id=project_id)

    @api.patch("/v1/agents/{agent_id}")
    def patch_agent(agent_id: str, body: AgentPatch):
        try:
            if body.provider_account is not None or body.model is not None:
                agent = _settings(product).set_member_route(
                    agent_id, body.provider_account or "", body.model or "")
            else:
                agent = _settings(product).agent_summary(product.app.members.get(agent_id))
        except LookupError:
            raise HTTPException(404, "No such member.") from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None
        return {"agent": agent}

    @api.post("/v1/conversations")
    def start_conversation(body: ConversationBody):
        project_id, member_id = _ids_from_session(body.session_id, body.agent_id)
        if not project_id or not member_id:
            raise HTTPException(409, "Open a project and choose a Collective member first.")
        try:
            return product.open_conversation(project_id=project_id, member_id=member_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @api.get("/v1/conversations/{conversation_id}/messages")
    def list_messages(conversation_id: str):
        try:
            conversation = product.conversations.get(conversation_id)
        except LookupError:
            return {"messages": product.session_messages(conversation_id)}
        return {"messages": [{"role": m.role, "content": m.content}
                             for m in product.conversations.messages(conversation.id)],
                **product.conversation_state(conversation.id)}

    @api.post("/v1/conversations/{conversation_id}/turns")
    def send_turn(conversation_id: str, body: TurnBody):
        try:
            conversation = product.conversations.get(conversation_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        try:
            if conversation.member_id == VERDELL_ID:
                result = product.converse_verdell(
                    session_id=conversation.project_id, text=body.user_text,
                    project_id=conversation.project_id if conversation.project_id.startswith("prj_") else "",
                    author=Author("human", "chris"), role="conversation", timeout=WorkService.QUICK_WAIT)
            else:
                result = product.converse(project_id=conversation.project_id, member_id=conversation.member_id,
                                          text=body.user_text, author=Author("human", "chris"),
                                          timeout=WorkService.QUICK_WAIT)
        except MemberBusy as exc:
            raise HTTPException(409, str(exc)) from None
        except RouteUnavailable as exc:
            raise HTTPException(409, _route_message(exc)) from None
        if result.get("pending"):
            payload = {"type": "assistant.pending", "payload": {"text": ""}}
            return Response(content=json.dumps(payload) + "\n", media_type="application/x-ndjson")
        payload = {"type": "assistant.complete", "payload": {"text": result["reply"]}}
        return Response(content=json.dumps(payload) + "\n", media_type="application/x-ndjson")

    @api.get("/v1/projects/{project_id}/library/{file_id}/content")
    def library_content(project_id: str, file_id: str):
        try:
            data, media_type, title = product.artifact_bytes("" if project_id == "studio" else project_id, file_id)
        except LookupError:
            raise HTTPException(404, "That work is not in this project.") from None
        filename = title.encode("ascii", "replace").decode("ascii").replace('"', "")
        headers = {"Content-Disposition": f'inline; filename="{filename}"'}
        return Response(content=data, media_type=media_type or "application/octet-stream", headers=headers)

    @api.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unavailable(path: str, request: Request):
        if request.method == "GET" and not path.startswith("v1/") and path != "health":
            return _spa(path)
        return JSONResponse({"detail": "There is nothing here."}, status_code=404)

    @api.exception_handler(RuntimeNotRunning)
    async def runtime_not_running(request: Request, exc: RuntimeNotRunning):
        return JSONResponse({"detail": RuntimeNotRunning.MESSAGE}, status_code=503)

    @api.exception_handler(FileNotFoundError)
    async def missing_file(request: Request, exc: FileNotFoundError):
        # A record whose bytes are gone from the content store (a copied database, a cleaned disk): say so plainly
        # instead of failing the request, and never name the path.
        return JSONResponse({"detail": "That file is missing from this workstation's store."}, status_code=404)

    return api


def _spa(path: str):
    if UI_DIST.is_dir():
        root = UI_DIST.resolve()
        candidate = (root / path).resolve() if path else root / "index.html"
        if path and str(candidate).startswith(str(root)) and candidate.is_file():
            return FileResponse(candidate)
        index = root / "index.html"
        if index.is_file():
            return FileResponse(index)
    return JSONResponse({"detail": "Verdell UI is not built. Run npm run build in ui/."}, status_code=503)


def _ids_from_session(session_id: str, agent_id: str) -> tuple[str, str]:
    if "-mem_" in session_id:
        project_id, _, rest = session_id.partition("-mem_")
        return project_id, "mem_" + rest
    return "", agent_id


def _exists(product: ProductService, artifact_id: str) -> bool:
    try:
        product.app.ledger.get(artifact_id)
        return True
    except LookupError:
        return False


def _settings(product: ProductService):
    return product.app.product_settings


def _route_message(exc: RouteUnavailable) -> str:
    return exc.words
