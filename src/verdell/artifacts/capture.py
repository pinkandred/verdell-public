"""ArtifactCapture: where runtime output becomes a Verdell artifact.

The Verdell artifact tools are the only way work enters the ledger. A tool call is bound to its
execution, checked against the member's policy, and recorded with provenance assembled by Verdell
from what the runtime actually executed, not from what the model said it did.
"""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Callable

from ..collective import Capability
from ..executions import ExecutionStore
from .ledger import ArtifactLedger
from .models import RelationKind
from .validation import validate

MEDIA_TYPES = {"svg_concept": "image/svg+xml", "design_note": "text/markdown", "critique": "text/markdown"}
#: Meaningful output kinds. The media type of a file comes from the file itself; these are defaults for inline text.
GENERAL_KINDS = {
    "image": "image/png", "document": "text/markdown", "report": "text/markdown", "research": "text/markdown",
    "reference": "text/markdown", "code": "text/plain", "scene": "text/plain", "data": "application/json",
    "audio": "audio/mpeg", "video": "video/mp4", "design": "image/svg+xml", "creative": "text/markdown",
}
KINDS = {**MEDIA_TYPES, **GENERAL_KINDS}
_EXTRA_TYPES = {".md": "text/markdown", ".tscn": "text/plain", ".tres": "text/plain", ".gd": "text/plain",
                ".gdshader": "text/plain", ".godot": "text/plain", ".py": "text/x-python", ".ts": "text/plain",
                ".tsx": "text/plain", ".json": "application/json", ".svg": "image/svg+xml", ".webp": "image/webp",
                ".glb": "model/gltf-binary", ".gltf": "model/gltf+json", ".csv": "text/csv", ".txt": "text/plain",
                ".html": "text/html", ".wav": "audio/wav", ".ogg": "audio/ogg", ".mp3": "audio/mpeg",
                ".mp4": "video/mp4", ".webm": "video/webm", ".pdf": "application/pdf"}
MAX_ARTIFACT_BYTES = 512_000
MAX_BINARY_ARTIFACT_BYTES = 25_000_000
MAX_INLINE_READ_BYTES = 64_000


def media_type_for(path: str, kind: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in _EXTRA_TYPES:
        return _EXTRA_TYPES[suffix]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or KINDS.get(kind, "application/octet-stream")


def is_text_media(media_type: str) -> bool:
    return (media_type.startswith("text/") or media_type in ("image/svg+xml", "application/json", "model/gltf+json"))


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False}}


TOOL_SCHEMAS = {
    "verdell_artifact_submit": _schema(
        "verdell_artifact_submit",
        "Register a meaningful finished output (image, document, report, code, scene, research collection, "
        "creative work) as a Verdell artifact so Chris sees it. Prefer `path` for a file you wrote in an approved "
        "workspace. Use `content` only for short text. Do not register scratch or temporary files. Registering "
        "does not accept the work; review decides.",
        {"kind": {"type": "string", "enum": sorted(KINDS),
                  "description": "What the work is: image, document, report, research, code, scene, data, audio, "
                                 "video, design, creative (or svg_concept / design_note / critique)."},
         "title": {"type": "string"},
         "path": {"type": "string", "description": "Workspace-relative file to register."},
         "content": {"type": "string", "description": "Inline content to register instead of a file."},
         "derived_from": {"type": "string", "description": "Artifact id this work revises or derives from."},
         "companion_of": {"type": "string", "description": "Artifact id this work describes (e.g. a design note)."},
         "critique": {"type": "string", "description": "Your critique of `derived_from`, kept as a review note."}},
        ["kind", "title"]),
    "verdell_artifact_read": _schema(
        "verdell_artifact_read", "Read a Verdell artifact you have been given (metadata and text content).",
        {"artifact_id": {"type": "string"}}, ["artifact_id"]),
    "verdell_artifact_inspect": _schema(
        "verdell_artifact_inspect",
        "Inspect a Verdell artifact you have been given: content, its contract, and Verdell's deterministic check results.",
        {"artifact_id": {"type": "string"}}, ["artifact_id"]),
}

TOOL_CAPABILITY = {"verdell_artifact_submit": Capability.ARTIFACT_SUBMIT,
                   "verdell_artifact_read": Capability.ARTIFACT_READ,
                   "verdell_artifact_inspect": Capability.ARTIFACT_INSPECT}


class ArtifactTools:
    def __init__(self, *, ledger: ArtifactLedger, executions: ExecutionStore, review, write_tools: tuple[str, ...]) -> None:
        self._ledger, self._executions, self._review = ledger, executions, review
        self._write_tools = write_tools

    def handler(self, tool_name: str) -> Callable:
        return {"verdell_artifact_submit": self.submit, "verdell_artifact_read": self.read,
                "verdell_artifact_inspect": self.inspect}[tool_name]

    # ── helpers ──────────────────────────────────────────────────────────────
    @staticmethod
    def _require(binding, tool_name: str) -> None:
        if not binding.tool_policy.allows(TOOL_CAPABILITY[tool_name]):
            raise PermissionError(f"{binding.member_id} lacks {TOOL_CAPABILITY[tool_name].value}")

    def _visible(self, binding, artifact_id: str) -> None:
        if artifact_id in binding.created_artifact_ids:
            return
        materials = getattr(getattr(binding, "services", None), "materials", None)
        if materials is not None and (binding.project_id or "").startswith("prj_"):
            # A project's material is read only through the material gate: its project, then its own access.
            materials.check(binding, artifact_id)
        if artifact_id in binding.visible_artifact_ids:
            return
        # Workshop work may read its own project's artifacts; a legacy contract objective sees only what it was given.
        if getattr(binding, "kind", "") not in ("", "objective") and binding.project_id:
            try:
                if self._ledger.get(artifact_id).project_id == binding.project_id:
                    return
            except LookupError:
                pass
        raise PermissionError(f"{artifact_id} was not given to this execution")

    def _tool_call(self, binding, executed_tool: str, match: Callable[[dict], bool] = lambda a: True) -> dict | None:
        for event in reversed(self._executions.tool_events(binding.execution_id)):
            if (event["phase"] == "start" and event["executed_tool"] == executed_tool
                    and event["tool_call_id"] not in binding.consumed_tool_call_ids and match(event["args"])):
                return event
        return None

    # ── tools ────────────────────────────────────────────────────────────────
    def submit(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        self._require(binding, executed_tool)
        kind, title = args.get("kind", ""), (args.get("title") or "").strip()
        if kind not in KINDS or not title:
            raise ValueError("kind must be one of %s and title is required" % sorted(KINDS))
        if bool(args.get("path")) == bool(args.get("content")):
            raise ValueError("give exactly one of path or content")
        source_tool = source_call = source_path = ""
        media_type = MEDIA_TYPES.get(kind) or KINDS[kind]
        if args.get("path"):
            workspace = binding.workspace.resolve()
            raw = Path(str(args["path"])).expanduser()
            target = (raw if raw.is_absolute() else workspace / raw).resolve()
            inside = workspace in target.parents
            if not inside:
                from ..access import check_path
                decision = check_path(str(target), workspace=workspace, roots=getattr(binding, "roots", ()),
                                      write=False, read_outside=False)
                if not decision.allowed:
                    raise PermissionError("path must be inside the workspace or an approved folder")
            if not target.is_file():
                raise ValueError(f"no file at {args['path']}")
            data = target.read_bytes()
            source_path = str(target.relative_to(workspace)) if inside else str(target)
            if kind not in MEDIA_TYPES:
                media_type = media_type_for(str(target), kind)
            # H-004: attribute the bytes to the tool the runtime actually executed, found from execution events.
            for tool in self._write_tools:
                writer = self._tool_call(binding, tool, lambda a, t=target, w=workspace:
                                         (w / str(a.get("path", ""))).resolve() == t)
                if writer:
                    source_tool, source_call = writer["executed_tool"], writer["tool_call_id"]
                    break
        else:
            data = str(args["content"]).encode("utf-8")
        limit = MAX_ARTIFACT_BYTES if is_text_media(media_type) else MAX_BINARY_ARTIFACT_BYTES
        if len(data) > limit:
            raise ValueError(f"artifact exceeds {limit} bytes")
        relations, inputs = [], []
        for field_name, relation in (("derived_from", RelationKind.DERIVED_FROM), ("companion_of", RelationKind.COMPANION_OF)):
            if args.get(field_name):
                self._visible(binding, args[field_name])
                relations.append((relation, args[field_name]))
                inputs.append(args[field_name])
        call = self._tool_call(binding, executed_tool)
        if call:
            binding.consumed_tool_call_ids.add(call["tool_call_id"])
        extra = dict(getattr(binding, "provenance_extra", None) or {})
        if binding.actual_provider:
            extra["actual_provider"] = binding.actual_provider
        if binding.actual_model:
            extra["actual_model"] = binding.actual_model
        artifact = self._ledger.record(
            data=data, kind=kind, title=title, media_type=media_type, relations=relations,
            provenance={
                "project_id": binding.project_id, "member_id": binding.member_id, "execution_id": binding.execution_id,
                "hermes_session_id": session_id or binding.session_id, "segment_seq": binding.segment_seq,
                "route": binding.route_snapshot, "executed_tool": executed_tool,
                "tool_call_id": call["tool_call_id"] if call else "", "source_tool": source_tool,
                "source_tool_call_id": source_call, "source_path": source_path, "input_artifact_ids": tuple(inputs),
                "reference_artifact_ids": binding.reference_artifact_ids, "handoff_id": binding.handoff_id,
                "contract": binding.contract, "extra": extra,
            })
        binding.created_artifact_ids.append(artifact.id)
        result = {"artifact_id": artifact.id, "status": artifact.status.value, "content_hash": artifact.content_hash}
        if args.get("critique") and args.get("derived_from"):
            note = self._review.add_note(artifact_id=args["derived_from"], author_member_id=binding.member_id,
                                         execution_id=binding.execution_id, text=args["critique"])
            result["review_note_id"] = note.id
        if binding.contract.checks and media_type == binding.contract.media_type:
            result["deterministic_checks"] = validate(data, binding.contract.checks, palette=binding.palette).summary()
        return result

    def read(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        self._require(binding, executed_tool)
        return self._read_unchecked(binding, args)

    def inspect(self, binding, args: dict, *, executed_tool: str, session_id: str) -> dict:
        self._require(binding, executed_tool)
        payload = self._read_unchecked(binding, args)
        prov = self._ledger.provenance(payload["artifact_id"])
        report = validate(self._ledger.bytes_of(payload["artifact_id"]), prov.contract.checks, palette=binding.palette)
        payload["contract"] = prov.contract.as_dict()
        payload["deterministic_checks"] = report.as_dict()
        payload["companions"] = [r["from_artifact_id"] for r in self._ledger.relations(payload["artifact_id"])
                                 if r["kind"] == RelationKind.COMPANION_OF.value]
        return payload

    def _read_unchecked(self, binding, args: dict) -> dict:
        artifact_id = args.get("artifact_id", "")
        self._visible(binding, artifact_id)
        artifact = self._ledger.get(artifact_id)
        payload = {"artifact_id": artifact.id, "kind": artifact.kind, "title": artifact.title,
                   "media_type": artifact.media_type, "status": artifact.status.value,
                   "content_hash": artifact.content_hash}
        if is_text_media(artifact.media_type):
            payload["content"] = self._ledger.bytes_of(artifact_id)[:MAX_INLINE_READ_BYTES].decode("utf-8", errors="replace")
        return payload
