"""Project Materials over HTTP: the same API for the desktop UI, a phone, or any other client.

Nothing here assumes a desktop: uploads are a request body (raw bytes with a name, or multipart form data, as phones
send), every response names materials by id and URL, never by filesystem path, and content is served with ranges
(video scrubbing on a phone), a stable ETag (the content hash, for caching) and headers that keep served files inert
(no sniffing, no scripts running in Verdell's origin).
"""

from __future__ import annotations

import re
import urllib.parse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from ..identity import VERDELL_ID
from ..materials import kinds as K
from ..materials.service import MAX_BYTES, MaterialRefused

_CHUNK = 1 << 16


class MaterialPatch(BaseModel):
    role: str | None = Field(default=None, max_length=20)
    state: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=2000)
    name: str | None = Field(default=None, max_length=200)
    access: dict | None = None


class MaterialAttach(BaseModel):
    materials: list[str] = Field(default_factory=list, max_length=20)


def register_materials(api: FastAPI, app) -> None:
    materials = app.materials

    def guarded(fn):
        try:
            return fn()
        except MaterialRefused as exc:
            raise HTTPException(403, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    def owned(artifact_id: str, project: str):
        """A material, and (when the client says which project it is in) proof that it is that project's."""
        card = materials.card(artifact_id)
        if project and card["project_id"] != project:
            raise LookupError("That material is not in this project.")
        return card

    @api.get("/v1/materials/limits")
    def material_limits():
        """What a client needs to know before it sends anything."""
        return {"max_bytes": MAX_BYTES, "roles": list(K.ROLES), "states": [*K.STATES, K.ACCEPTED],
                "families": list(K.FAMILIES), "upload": {"raw": "POST body with ?name=", "multipart": "field 'file'"}}

    @api.get("/v1/projects/{project_id}/materials")
    def material_list(project_id: str, role: str = "", family: str = "", q: str = "", state: str = "",
                      limit: int = 50, before: float | None = None):
        return guarded(lambda: materials.list(project_id, role=role, family=family, query=q, state=state,
                                              limit=limit, before=before))

    @api.post("/v1/projects/{project_id}/materials")
    async def material_add(project_id: str, request: Request, name: str = "", role: str = "", note: str = "",
                           system: str = "", device: str = ""):
        """Raw bytes (``?name=``) or multipart form data (a ``file`` field), streamed straight into the content store:
        a phone video is never held whole in memory."""
        content_type = request.headers.get("content-type", "")
        declared = content_type
        store = app.ledger.content
        if int(request.headers.get("content-length") or 0) > MAX_BYTES + 1_000_000:
            raise HTTPException(413, f"Files over {MAX_BYTES // 1_000_000} MB are not accepted.")
        try:
            if content_type.startswith("multipart/form-data"):
                form = await request.form(max_files=1, max_fields=10)
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise HTTPException(422, "Send the file in a form field called 'file'.")
                name = name or upload.filename or "material"
                declared = upload.content_type or ""
                role = role or str(form.get("role") or "")
                note = note or str(form.get("note") or "")
                upload.file.seek(0)
                stored = store.put_stream(iter(lambda: upload.file.read(_CHUNK), b""), limit=MAX_BYTES)
                await upload.close()
            else:
                writer = store.writer(limit=MAX_BYTES)
                try:
                    async for chunk in request.stream():
                        writer.write(chunk)
                except BaseException:
                    writer.abort()
                    raise
                stored = writer.finish()
        except ValueError as exc:
            raise HTTPException(413, str(exc)) from None
        return guarded(lambda: {"material": materials.add(project_id, stored=stored, name=name or "material",
                                                          declared_type=declared, role=role, note=note,
                                                          system=system if system in ("lab", "collective") else "",
                                                          device=device[:80])})

    @api.get("/v1/materials/{artifact_id}")
    def material_get(artifact_id: str, project: str = ""):
        def build():
            card = owned(artifact_id, project)
            card["memories"] = [m for m in app.brain.view(card["project_id"])["active"]
                                if artifact_id in (m.get("source") or {}).get("materials", [])]
            card["versions"] = _versions(materials, artifact_id)
            return card
        return guarded(build)

    @api.patch("/v1/materials/{artifact_id}")
    def material_patch(artifact_id: str, body: MaterialPatch, project: str = ""):
        def apply():
            owned(artifact_id, project)
            return materials.update(artifact_id, role=body.role, state=body.state, note=body.note, name=body.name,
                                    access=body.access)
        return guarded(apply)

    @api.post("/v1/materials/{artifact_id}/versions")
    async def material_replace(artifact_id: str, request: Request, name: str = "", note: str = "",
                               project: str = ""):
        data = await request.body()
        return guarded(lambda: owned(artifact_id, project) and {
            "material": materials.replace(artifact_id, data=data, name=name, note=note,
                                          declared_type=request.headers.get("content-type", ""))})

    @api.post("/v1/projects/{project_id}/materials/attach")
    def material_attach(project_id: str, body: MaterialAttach):
        """Bring materials into the project's live session (Remember, "use the reference from yesterday", a phone
        sending an existing material back into a request): whoever answers next is handed them."""
        def attach():
            conversation = app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
            ids = materials.attach(project_id, body.materials, conversation_id=conversation.id)
            app.brain.use_recalled(project_id, [f"Chris brought back {materials.card(i)['name']} (material id {i})"
                                                for i in ids])
            return {"attached": [materials.card(i) for i in ids]}
        return guarded(attach)

    @api.get("/v1/materials/{artifact_id}/content")
    def material_content(artifact_id: str, request: Request, download: int = 0, project: str = ""):
        try:
            card = owned(artifact_id, project)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        etag = f'"{card["content_hash"].split(":")[-1]}"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        artifact = app.ledger.get(artifact_id)
        path = app.ledger.content.path_of(artifact.content_hash)
        if not path.is_file():
            raise HTTPException(404, "That file is missing from this workstation's store.")
        size = artifact.size_bytes
        media = artifact.media_type or "application/octet-stream"
        headers = {
            "ETag": etag, "Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Disposition": _disposition("attachment" if download else "inline", card["name"]),
        }
        if media in ("text/html", "image/svg+xml", "text/javascript", "application/xml") or not card["previewable"]:
            # Served files never run in Verdell's origin: a prototype or an SVG opens sandboxed, with no scripts.
            headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src data: 'self'; style-src 'unsafe-inline'"
        if card["detected"].get("executable") or not card["previewable"]:
            headers["Content-Disposition"] = _disposition("attachment", card["name"])
        start, end, status = 0, size - 1, 200
        wanted = request.headers.get("range", "")
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", wanted.strip()) if wanted else None
        if wanted and match is None:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if match:
            first, last = match.groups()
            if first:
                start, end = int(first), min(int(last), size - 1) if last else size - 1
            elif last:
                start, end = max(0, size - int(last)), size - 1
            if start > end or start >= size:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)

        def stream():
            with open(path, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(_CHUNK, left))
                    if not chunk:
                        break
                    left -= len(chunk)
                    yield chunk
        return StreamingResponse(stream(), status_code=status, media_type=media, headers=headers)


def _versions(materials, artifact_id: str) -> list[dict]:
    """This material and its versions, oldest first (each replaces the one before)."""
    chain, current = [], artifact_id
    seen = set()
    while current and current not in seen:
        seen.add(current)
        row = materials.store.get(current) or materials._ensure(current)
        chain.insert(0, current)
        current = row.replaces
    later = artifact_id
    while True:
        card = materials.card(later)
        if not card["replaced_by"] or card["replaced_by"] in seen:
            break
        later = card["replaced_by"]
        seen.add(later)
        chain.append(later)
    return [{k: c[k] for k in ("id", "name", "state", "created_at", "size")} for c in map(materials.card, chain)]


def _disposition(kind: str, name: str) -> str:
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "").replace("?", "_")
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(name)}"
