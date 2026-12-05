"""Project Materials: every file a project exchanges, in both directions, as a durable project object.

A material is an artifact in the ledger (bytes in the content store, provenance, review status, lineage) plus what
the project needs to exchange it (:mod:`.store`). This service is the one way material enters, leaves or moves inside
a project, whichever working system, agent, member or client (the desktop UI, a phone) is involved:

- **in**: :meth:`add` (Chris, a client, an import) and :meth:`adopt` (anything an agent or tool filed with
  ``verdell_artifact_submit``, Show Me evidence, image production) — never two storage paths;
- **who may have it**: :meth:`readable` / :meth:`check` — the project first, then the material's own access, then
  (for anything that writes) the execution's own grant and craft scope. Referencing an id never bypasses it;
- **to an agent**: :meth:`give` and :meth:`deliver` — a read-only copy per material, granted to that execution only,
  named in its prompt; nothing is copied into a workspace unless :meth:`place` is asked to, with write permission;
- **out**: :meth:`card` — stable ids and URLs, never a filesystem path, so any client can list, preview, download and
  send a material back into a request.
"""

from __future__ import annotations

import fnmatch
import shutil
import logging
import os
import re
import time
from pathlib import Path

from ..access import READ, Root
from ..artifacts import ArtifactContract, ArtifactStatus, RelationKind
from ..collective import Capability
from ..identity import VERDELL_ID
from . import kinds as K
from .store import ATTACHED, GIVEN, PLACED, PRODUCED, REFUSED, REMEMBERED, REVIEWED, MaterialStore

log = logging.getLogger("verdell.materials")

#: The largest material accepted from any client (a phone video fits; a whole game build does not).
MAX_BYTES = 300_000_000
#: Text shown inline to an agent that reads a material.
MAX_INLINE_TEXT = 64_000
#: How many materials the prompt lists for a project.
CONTEXT_LIMIT = 10

_LEDGER_KIND = {"image": "image", "video": "video", "audio": "audio", "code": "code", "data": "data"}
_EXT_FOR_TYPE = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif",
                 "image/svg+xml": ".svg", "video/mp4": ".mp4", "video/webm": ".webm", "video/quicktime": ".mov",
                 "audio/mpeg": ".mp3", "audio/wav": ".wav", "audio/ogg": ".ogg", "application/pdf": ".pdf",
                 "text/markdown": ".md", "text/plain": ".txt", "text/html": ".html", "application/json": ".json",
                 "model/gltf-binary": ".glb", "model/gltf+json": ".gltf", "application/zip": ".zip",
                 "text/csv": ".csv"}


class MaterialRefused(PermissionError):
    """A material was asked for by someone it is not for. The message says why, in plain words."""


class MaterialService:
    def __init__(self, app) -> None:
        self.app = app
        self.store = MaterialStore(app.db)
        self.files = Path(app.data_dir) / "materials" / "files"

    # ── in ───────────────────────────────────────────────────────────────────
    def add(self, project_id: str, *, data: bytes | None = None, name: str, declared_type: str = "",
            by: str = "human:chris", system: str = "", role: str = "", note: str = "", device: str = "",
            access: dict | None = None, origin: str = "upload", source: dict | None = None, replaces: str = "",
            stored: tuple[str, int] | None = None) -> dict:
        """A file brought into the project (by Chris from any client, or imported). Returns its card. ``stored`` is
        (content hash, size) for an upload already streamed into the content store."""
        self._project(project_id)
        if by.startswith("human:"):
            from .. import presence
            presence.mark(self.app, project_id)
        size = stored[1] if stored is not None else len(data or b"")
        if not size:
            raise ValueError("The file is empty.")
        if size > MAX_BYTES:
            raise ValueError(f"Files over {MAX_BYTES // 1_000_000} MB are not accepted.")
        clean = K.safe_name(name, fallback="material")
        head = self.app.ledger.content.head(stored[0]) if stored is not None else data
        found = K.detect(head, clean, declared_type)
        if role and role not in K.ROLES:
            raise ValueError(f"Unknown role {role!r}.")
        role = role or _default_role(found.family, by)
        relations = [(RelationKind.DERIVED_FROM, replaces)] if replaces else []
        artifact = self.app.ledger.record(
            data=data, stored=stored, kind=_LEDGER_KIND.get(found.family, "document"), title=clean,
            media_type=found.media_type, relations=relations,
            provenance={"project_id": project_id, "member_id": by, "execution_id": "", "hermes_session_id": "",
                        "segment_seq": 0, "route": {}, "executed_tool": origin,
                        "contract": ArtifactContract(purpose=note or "brought into the project"),
                        "extra": {"uploaded_by": by, "device": device, "original_name": str(name)[:300]}})
        self.store.add(artifact_id=artifact.id, project_id=project_id, name=clean, original_name=str(name)[:300],
                       role=role, state=K.CURRENT, origin=origin, system=system, note=note,
                       access=_access(access), detected=_detected(found), source={"by": by, "device": device,
                                                                                    **(source or {})},
                       replaces=replaces)
        if replaces:
            self.store.update(replaces, state=K.SUPERSEDED)
        return self.card(artifact.id)

    def adopt(self, artifact_id: str, *, role: str = "", system: str = "", turn_id: str = "", note: str = "",
              relation_actor: str = ""):
        """Make an artifact made inside Verdell (an agent's submit, Show Me, an image backend) a material, keeping its
        provenance. Idempotent: a second call only fills in what the first did not know."""
        row = self._ensure(artifact_id)
        changes = {}
        if role and role in K.ROLES and row.role != role:
            changes["role"] = role
        if system and not row.system:
            changes["system"] = system
        if turn_id and not row.source.get("turn_id"):
            changes["source"] = {**row.source, "turn_id": turn_id}
        if note and not row.note:
            changes["note"] = note
        if changes:
            row = self.store.update(artifact_id, **changes)
        if turn_id:
            self.store.link(artifact_id=artifact_id, project_id=row.project_id, subject_kind="turn", subject_id=turn_id,
                            relation=PRODUCED, actor=relation_actor)
        return row

    def replace(self, artifact_id: str, *, data: bytes, name: str = "", declared_type: str = "",
                by: str = "human:chris", note: str = "") -> dict:
        """A new version of a material. The original is kept and marked superseded; lineage records the change."""
        old = self._ensure(artifact_id)
        return self.add(old.project_id, data=data, name=name or old.name, declared_type=declared_type, by=by,
                        system=old.system, role=old.role, note=note or old.note, access=old.access,
                        origin="replace", replaces=artifact_id, source={"replaces": artifact_id})

    def update(self, artifact_id: str, *, role: str | None = None, state: str | None = None, note: str | None = None,
               name: str | None = None, access: dict | None = None) -> dict:
        self._ensure(artifact_id)
        if role is not None and role not in K.ROLES:
            raise ValueError(f"Unknown role {role!r}.")
        if state is not None and state not in K.STATES:
            raise ValueError(f"Unknown state {state!r}.")
        self.store.update(artifact_id, role=role, state=state, note=note,
                          name=K.safe_name(name) if name is not None else None,
                          access=_access(access) if access is not None else None)
        return self.card(artifact_id)

    # ── who may have it ──────────────────────────────────────────────────────
    def readable(self, project_id: str, artifact_id: str, *, actor: str, system: str = "") -> tuple[bool, str]:
        """Whether ``actor`` (a member id, Verdell, or a human) working on ``project_id`` in ``system`` may read the
        material. The project always comes first: a material is never readable from another project."""
        try:
            artifact = self.app.ledger.get(artifact_id)
        except LookupError:
            return False, "there is no such material"
        if artifact.project_id != project_id:
            return False, "that material belongs to another project"
        row = self._ensure(artifact_id)
        human = actor.startswith("human:")
        access = row.access or {"scope": "project"}
        scope = access.get("scope", "project")
        if human:
            return True, ""
        if scope == "private":
            return False, f"Chris keeps {row.name} private"
        systems = access.get("systems") or []
        if systems and system and system not in systems:
            return False, f"{row.name} is only for the {' and '.join(systems)} side of this project"
        if scope == "members" and actor != VERDELL_ID and actor not in (access.get("members") or []):
            return False, f"{row.name} was shared only with {self._names(access.get('members') or [])}"
        return True, ""

    def check(self, binding, artifact_id: str) -> None:
        """The gate every Verdell tool that hands material bytes to an agent goes through."""
        project_id = _real(binding.project_id)
        ok, why = self.readable(project_id, artifact_id, actor=binding.member_id,
                                system=self._system_of(binding.execution_id))
        if not ok:
            self._refused(artifact_id, project_id, binding.execution_id, binding.member_id, why)
            raise MaterialRefused(f"Not available to you: {why}.")

    def _refused(self, artifact_id: str, project_id: str, execution_id: str, actor: str, why: str) -> None:
        try:
            if self.app.ledger.get(artifact_id).project_id == project_id:
                self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="execution",
                                subject_id=execution_id, relation=REFUSED, actor=actor, note=why)
        except LookupError:
            pass

    # ── to an agent ──────────────────────────────────────────────────────────
    def attach(self, project_id: str, artifact_ids, *, conversation_id: str, message_id: str = "",
               actor: str = "human:chris", pending: bool = True) -> list[str]:
        """Chris attached materials to a message. They are handed to the next execution in that conversation (or
        given directly with :meth:`give` when the caller knows the execution)."""
        attached = []
        for artifact_id in dict.fromkeys(artifact_ids or []):
            ok, _ = self.readable(project_id, artifact_id, actor="human:chris")
            if not ok:
                raise LookupError(f"{artifact_id} is not a material of this project")
            if message_id:
                self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="message",
                                subject_id=message_id, relation=ATTACHED, actor=actor)
            if pending:
                self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="conversation",
                                subject_id=conversation_id, relation=ATTACHED, actor=actor, pending=True)
            attached.append(artifact_id)
        return attached

    def give(self, artifact_ids, *, execution_id: str, actor: str = "system:verdell", note: str = "") -> dict:
        """Hand materials to one execution, if its member may have them. Returns what was given and refused."""
        record = self.app.executions.get(execution_id)
        project_id = _real(record.project_id)
        system = self._system_of(execution_id)
        given, refused = [], []
        for artifact_id in dict.fromkeys(artifact_ids or []):
            ok, why = self.readable(project_id, artifact_id, actor=record.member_id, system=system)
            if ok:
                if not any(l.artifact_id == artifact_id for l in self.store.links_for("execution", execution_id, GIVEN)):
                    self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="execution",
                                    subject_id=execution_id, relation=GIVEN, actor=actor, note=note)
                given.append(artifact_id)
            else:
                self._refused(artifact_id, project_id, execution_id, record.member_id, why)
                refused.append({"id": artifact_id, "why": why})
        return {"given": given, "refused": refused}

    def deliver(self, record) -> tuple[tuple[Root, ...], str]:
        """What an execution about to launch has been handed: a read-only folder per material and the prompt lines
        naming them. Materials attached to its conversation since the last launch are given to it now."""
        if record.conversation_id:
            pending = self.store.take_pending("conversation", record.conversation_id)
            if pending:
                self.give([l.artifact_id for l in pending], execution_id=record.id, actor=pending[0].actor,
                          note="attached by Chris")
        given = self.store.links_for("execution", record.id, GIVEN)
        if not given:
            return (), ""
        project_id = _real(record.project_id)
        system = self._system_of(record.id)
        roots, lines = [], []
        for link in given:
            ok, _ = self.readable(project_id, link.artifact_id, actor=record.member_id, system=system)
            if not ok:
                continue  # access was narrowed after it was given
            path = self.materialize(link.artifact_id)
            roots.append(Root(path.parent, READ))
            lines.append(self._prompt_line(link.artifact_id, path))
        if not lines:
            return (), ""
        return tuple(roots), (
            "Project materials handed to you for this (read-only copies; refer to each by its name or id, never by "
            "the path, when you talk to Chris; `verdell_look` shows images and video, `verdell_materials` reads, "
            "finds or places one; to change one, make a new file and file it with verdell_artifact_submit):\n"
            + "\n".join(lines))

    def bring(self, binding, artifact_id: str) -> dict:
        """An agent asks for a material by id or name mid-task (``verdell_materials bring``)."""
        artifact_id = self.resolve(_real(binding.project_id), artifact_id)
        self.check(binding, artifact_id)
        path = self.materialize(artifact_id)
        root = Root(path.parent, READ)
        if root not in binding.roots:
            binding.roots = tuple(binding.roots) + (root,)
        self.store.link(artifact_id=artifact_id, project_id=_real(binding.project_id), subject_kind="execution",
                        subject_id=binding.execution_id, relation=GIVEN, actor=binding.member_id, note="asked for it")
        return {**self._agent_view(artifact_id), "path": str(path)}

    def place(self, binding, artifact_id: str, destination: str, *, replace: bool = False) -> dict:
        """Put a material's bytes into the execution's workspace (an import: "put the GLB in the scene"). Needs write
        permission in this task, stays inside the workspace, respects a craft's file scope, and never overwrites a
        file unless asked to."""
        if not binding.tool_policy.allows(Capability.WORKSPACE_WRITE):
            raise MaterialRefused("You cannot change the project in this task, so you cannot place material in it. "
                                  "Say what should go where; someone with the craft for it will place it.")
        project_id = _real(binding.project_id)
        artifact_id = self.resolve(project_id, artifact_id)
        self.check(binding, artifact_id)
        workspace = Path(binding.workspace).resolve()
        rel = str(destination or "").strip().removeprefix("res://").lstrip("/")
        if not rel:
            rel = self._ensure(artifact_id).name
        target = (workspace / rel).resolve()
        if workspace not in target.parents:
            raise MaterialRefused("The destination must be inside the project you are working in.")
        rel = str(target.relative_to(workspace))
        scope = self._write_scope(binding.execution_id)
        if scope is not None and not any(fnmatch.fnmatch(rel, p) for p in scope.writes):
            raise MaterialRefused(f"{rel} is outside the files your craft may change here ({', '.join(scope.writes)}).")
        if target.exists() and not replace:
            raise MaterialRefused(f"{rel} already exists. Pass replace to put a new version there (it is checkpointed).")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.verdell-tmp")
        shutil.copyfile(self._content_path(artifact_id), tmp)
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
        self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="execution",
                        subject_id=binding.execution_id, relation=PLACED, actor=binding.member_id, note=rel)
        row = self._ensure(artifact_id)
        if row.role in (K.REFERENCE, K.GENERATED, K.WORKING):
            self.store.update(artifact_id, role=K.ASSET)
        return {"placed": rel, "material": self._agent_view(artifact_id)}

    def materialize(self, artifact_id: str) -> Path:
        """A read-only copy of one material's bytes, in a folder of its own (so a grant can cover exactly it)."""
        row = self._ensure(artifact_id)
        folder = self.files / artifact_id
        path = folder / row.name
        if not path.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f".{row.name}.tmp"
            shutil.copyfile(self._content_path(artifact_id), tmp)
            os.chmod(tmp, 0o444)  # never executable, never edited in place
            os.replace(tmp, path)
        return path

    def _prompt_line(self, artifact_id: str, path: Path) -> str:
        row = self._ensure(artifact_id)
        artifact = self.app.ledger.get(artifact_id)
        by = self._by(artifact.created_by_member_id)
        family = row.detected.get("family") or K.family_of(artifact.media_type, row.name)
        extra = f"; {row.note}" if row.note else ""
        active = family == "web" or artifact.media_type == "image/svg+xml"
        warn = (" — a program: never run it" if row.detected.get("executable") else
                " — active content: read its source; for a picture use verdell_materials render (scripts and network "
                "off); never open it in your browser or run it" if active else "")
        return (f"- {row.name} (id {artifact_id}): {family}, {artifact.media_type}, {row.role}, from {by}{extra}{warn}"
                f"; at {path}")

    def render(self, binding, ref: str, *, width: int = 1280, height: int = 800) -> dict:
        """A picture of an HTML page or SVG, made in the sandboxed renderer (:mod:`.render`): scripts and network
        off unless Chris marked this material trusted. Returns a path to look at with verdell_look."""
        from . import render as R
        project_id = _real(binding.project_id)
        artifact_id = self.resolve(project_id, ref)
        self.check(binding, artifact_id)
        artifact = self.app.ledger.get(artifact_id)
        if artifact.media_type not in R.RENDERABLE:
            raise ValueError(f"Only HTML pages and SVG images are rendered; this is {artifact.media_type}. "
                             "Look at images with verdell_look.")
        trust = (self._ensure(artifact_id).access or {}).get("trust") or {}
        folder = Path(self.app.data_dir) / "materials" / "renders" / artifact_id
        out = folder / f"render-{int(time.time() * 1000)}.png"
        size = (max(320, min(int(width), 2560)), max(240, min(int(height), 2560)))
        facts = R.render(self.app.ledger.bytes_of(artifact_id), artifact.media_type, out,
                         scripts=bool(trust.get("scripts")), network=bool(trust.get("network")),
                         width=size[0], height=size[1])
        root = Root(folder, READ)
        if root not in binding.roots:
            binding.roots = tuple(binding.roots) + (root,)
        self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind="execution",
                        subject_id=binding.execution_id, relation=GIVEN, actor=binding.member_id,
                        note=f"rendered, scripts {'on' if facts['scripts'] else 'off'}, network "
                             f"{'on' if facts['network'] else 'off'}")
        # The picture is itself project material (a working draft of how the page looks), so Chris can open it
        # by name from any client instead of being handed a path.
        picture = self.app.ledger.record(
            data=out.read_bytes(), kind="image", title=f"{Path(self._ensure(artifact_id).name).stem} (rendered).png",
            media_type="image/png", relations=[(RelationKind.DERIVED_FROM, artifact_id)],
            provenance={"project_id": project_id, "member_id": binding.member_id, "execution_id": binding.execution_id,
                        "hermes_session_id": getattr(binding, "session_id", ""), "segment_seq": 0, "route": {},
                        "executed_tool": "verdell_materials", "contract": ArtifactContract(purpose="a sandboxed render"),
                        "extra": {"rendered_from": artifact_id, "scripts": facts["scripts"], "network": facts["network"]}})
        self.store.add(artifact_id=picture.id, project_id=project_id, name=K.safe_name(picture.title),
                       original_name=picture.title, role=K.WORKING, state=K.CURRENT, origin="render",
                       system=self._system_of(binding.execution_id),
                       note=f"rendered with scripts {'on' if facts['scripts'] else 'off'} and network "
                            f"{'on' if facts['network'] else 'off'}",
                       detected={"family": "image"}, source={"by": binding.member_id}, replaces="")
        return {"image": f"MEDIA:{out}", "scripts": facts["scripts"], "network": facts["network"],
                "material": {"id": picture.id, "name": K.safe_name(picture.title)},
                "how_to_see": "verdell_look with the MEDIA path. To show Chris, name the material (it is filed); "
                              "never paste a path or MEDIA line into your answer"}

    def _content_path(self, artifact_id: str) -> Path:
        return self.app.ledger.content.path_of(self.app.ledger.get(artifact_id).content_hash)

    # ── what a project has ───────────────────────────────────────────────────
    def list(self, project_id: str, *, role: str = "", family: str = "", query: str = "", state: str = "",
             limit: int = 50, before: float | None = None, actor: str = "human:chris", system: str = "") -> dict:
        self._project(project_id)
        self._adopt_all(project_id)
        rows = [r for r in reversed(self.store.for_project(project_id))
                if (not role or r.role == role) and (not family or r.detected.get("family") == family)
                and (not state or self._state(r) == state) and (before is None or r.created_at < before)
                and self.readable(project_id, r.artifact_id, actor=actor, system=system)[0]]
        if query:
            rows = [r for _, r in sorted(((self._score(r, query), r) for r in rows), key=lambda x: -x[0]) if _ > 0]
        page = rows[:max(1, min(limit, 200))]
        return {"materials": [self.card(r.artifact_id) for r in page],
                "next": page[-1].created_at if len(rows) > len(page) and not query else None}

    def find(self, project_id: str, query: str, *, actor: str = "human:chris", limit: int = 6) -> list[dict]:
        return self.list(project_id, query=query, actor=actor, limit=limit)["materials"]

    def resolve(self, project_id: str, ref: str) -> str:
        """An id or a name (exact, then partial) of a material in this project."""
        ref = str(ref or "").strip()
        if ref.startswith("art_"):
            return ref
        self._adopt_all(project_id)
        wanted = ref.casefold()
        rows = list(reversed(self.store.for_project(project_id)))
        for match in (lambda r: r.name.casefold() == wanted, lambda r: wanted and wanted in r.name.casefold()):
            hit = next((r for r in rows if match(r) and r.state != K.SUPERSEDED), None) or \
                next((r for r in rows if match(r)), None)
            if hit is not None:
                return hit.artifact_id
        raise LookupError(f"No material called {ref!r} in this project.")

    def card(self, artifact_id: str) -> dict:
        """Everything a client needs about one material. No filesystem path: ids and URLs only."""
        row = self._ensure(artifact_id)
        artifact = self.app.ledger.get(artifact_id)
        links = self.store.links_of(artifact_id)
        family = row.detected.get("family") or K.family_of(artifact.media_type, row.name)
        replaced_by = next((r.artifact_id for r in self.store.for_project(row.project_id)
                            if r.replaces == artifact_id), "")
        base = f"/v1/materials/{artifact_id}"
        return {
            "id": artifact_id, "project_id": row.project_id, "name": row.name, "original_name": row.original_name,
            "media_type": artifact.media_type, "family": family, "size": artifact.size_bytes,
            "content_hash": artifact.content_hash, "role": row.role, "state": self._state(row, artifact),
            "origin": row.origin, "system": row.system, "note": row.note,
            "by": {"id": artifact.created_by_member_id, "name": self._by(artifact.created_by_member_id),
                   "kind": "person" if artifact.created_by_member_id.startswith("human:") else
                           "verdell" if artifact.created_by_member_id == VERDELL_ID else "member"},
            "made_in": {k: v for k, v in {"turn_id": row.source.get("turn_id", ""), "execution_id": artifact.execution_id,
                                           "device": row.source.get("device", "")}.items() if v},
            "created_at": artifact.created_at, "updated_at": row.updated_at,
            "access": _access_summary(row.access, self._names), "replaces": row.replaces, "replaced_by": replaced_by,
            "detected": {k: v for k, v in row.detected.items() if k in ("mismatch", "executable")},
            "history": [l.as_product() for l in links if l.relation != REFUSED][-12:],
            "previewable": family in ("image", "video", "audio", "document", "text", "code", "data", "web")
                           and artifact.media_type not in ("application/octet-stream",),
            "urls": {"self": base, "content": f"{base}/content", "download": f"{base}/content?download=1"},
        }

    def _agent_view(self, artifact_id: str) -> dict:
        card = self.card(artifact_id)
        return {k: card[k] for k in ("id", "name", "media_type", "family", "size", "role", "state", "note", "by",
                                     "replaces", "replaced_by")}

    def read_for_agent(self, binding, ref: str) -> dict:
        project_id = _real(binding.project_id)
        artifact_id = self.resolve(project_id, ref)
        self.check(binding, artifact_id)
        view = self._agent_view(artifact_id)
        artifact = self.app.ledger.get(artifact_id)
        if K.family_of(artifact.media_type) in ("text", "code", "data", "web") or artifact.media_type.startswith("text/"):
            view["content"] = self.app.ledger.content.head(artifact.content_hash, MAX_INLINE_TEXT).decode("utf-8", "replace")
        elif artifact.media_type.startswith(("image/", "video/")):
            view["how_to_see"] = "use verdell_look with this id"
        else:
            view["how_to_use"] = "use `bring` for a read-only copy you can open with your tools"
        return view

    def list_for_agent(self, binding, *, query: str = "", role: str = "", family: str = "") -> list[dict]:
        cards = self.list(_real(binding.project_id), query=query, role=role, family=family, limit=20,
                          actor=binding.member_id, system=self._system_of(binding.execution_id))["materials"]
        return [self._agent_view(card["id"]) for card in cards]

    # ── what the Brain and the prompts see ───────────────────────────────────
    def context_block(self, project_id: str, *, limit: int = CONTEXT_LIMIT, exclude=frozenset(), actor: str = "",
                      system: str = "") -> str:
        """The project's materials that matter, for any system's prompt: accepted and current references, sources,
        deliverables, assets, and the newest evidence. Names and ids, never bytes."""
        try:
            self._adopt_all(project_id)
        except Exception:
            return ""
        rows = [r for r in reversed(self.store.for_project(project_id)) if r.state not in (K.SUPERSEDED, K.SET_ASIDE)
                and r.role != K.WORKING and r.artifact_id not in exclude
                and (not actor or self.readable(project_id, r.artifact_id, actor=actor, system=system)[0])]
        order = {K.SOURCE: 0, K.REFERENCE: 1, K.DELIVERABLE: 2, K.ASSET: 3, K.GENERATED: 4, K.EVIDENCE: 5}
        rows.sort(key=lambda r: (self._state(r) != ACCEPTED_STATE, order.get(r.role, 9), -r.created_at))
        if not rows:
            return ""
        lines = []
        for row in rows[:limit]:
            artifact = self.app.ledger.get(row.artifact_id)
            when = time.strftime("%Y-%m-%d", time.localtime(artifact.created_at))
            state = self._state(row, artifact)
            lines.append(f"- {row.name} (id {row.artifact_id}) — {row.role}, {row.detected.get('family', 'file')}, from "
                         f"{self._by(artifact.created_by_member_id)}, {when}"
                         + (f", {state}" if state != K.CURRENT else "") + (f": {row.note}" if row.note else ""))
        more = len(rows) - limit
        return ("Project materials (files the project holds; refer to them by name; `verdell_materials` finds, reads "
                "or brings one in; Chris can attach more):\n" + "\n".join(lines)
                + (f"\n- … and {more} more (verdell_materials list)" if more > 0 else ""))

    def session_block(self, project_id: str, since: float) -> str:
        """What happened to materials during a session, for consolidation: attached, made, given, reviewed, placed."""
        links = [l for l in self.store.links_since(project_id, since)
                 if l.relation in (ATTACHED, PRODUCED, GIVEN, REVIEWED, PLACED) and not l.pending]
        seen: dict[tuple[str, str], str] = {}
        for link in links:
            key = (link.artifact_id, link.relation)
            if key in seen:
                continue
            row = self._ensure(link.artifact_id)
            who = self._by(link.actor) if link.actor and not link.actor.startswith("system:") else ""
            what = {ATTACHED: "attached by Chris", PRODUCED: "made during the session", GIVEN: "handed to " + (
                self._by(self.app.executions.get(link.subject_id).member_id) if link.subject_kind == "execution"
                and _exists(self.app.executions, link.subject_id) else "an agent"),
                    REVIEWED: f"reviewed by {who or 'someone'}", PLACED: f"placed at {link.note}"}[link.relation]
            seen[key] = f"- {row.name} (id {link.artifact_id}, {row.role}): {what}" + (
                f" — {link.note}" if link.relation == REVIEWED and link.note else "")
        if not seen:
            return ""
        return ("Project materials this session (when a memory is about one, name it and give its id in "
                "`materials`):\n" + "\n".join(seen.values()))

    def remembered(self, memory_id: str, project_id: str, artifact_ids) -> list[str]:
        """A memory is about these materials. Only this project's materials are kept as pointers."""
        kept = []
        for artifact_id in artifact_ids or []:
            try:
                if self.app.ledger.get(str(artifact_id)).project_id != project_id:
                    continue
            except LookupError:
                continue
            self._ensure(str(artifact_id))
            self.store.link(artifact_id=str(artifact_id), project_id=project_id, subject_kind="brain_memory",
                            subject_id=memory_id, relation=REMEMBERED, actor="system:consolidation")
            kept.append(str(artifact_id))
        return kept

    def reviewed(self, artifact_ids, *, project_id: str, actor: str, note: str = "", subject_kind: str = "turn",
                 subject_id: str = "") -> None:
        for artifact_id in artifact_ids or []:
            try:
                if self.app.ledger.get(artifact_id).project_id != project_id:
                    continue
            except LookupError:
                continue
            self._ensure(artifact_id)
            self.store.link(artifact_id=artifact_id, project_id=project_id, subject_kind=subject_kind,
                            subject_id=subject_id, relation=REVIEWED, actor=actor, note=note[:400])

    def for_message(self, message_id: str) -> list[dict]:
        return [self.card(l.artifact_id) for l in self.store.links_for("message", message_id, ATTACHED)]

    # ── helpers ──────────────────────────────────────────────────────────────
    def _ensure(self, artifact_id: str):
        row = self.store.get(artifact_id)
        if row is not None:
            return row
        artifact = self.app.ledger.get(artifact_id)
        marks = self.app.ledger.marks(artifact_id)
        human = artifact.created_by_member_id.startswith("human:")
        family = K.family_of(artifact.media_type, artifact.title)
        role = (K.REFERENCE if {"prime", "reference"} & set(marks) else K.DELIVERABLE if "deliverable" in marks
                else K.WORKING if "exploratory" in marks else None)
        if role is None:
            role = _default_role(family, artifact.created_by_member_id) if human else (
                K.EVIDENCE if self._is_evidence(artifact) else K.REFERENCE if artifact.kind == "reference"
                else K.GENERATED)
        name = K.safe_name(artifact.title, fallback=artifact_id)
        if "." not in name and artifact.media_type in _EXT_FOR_TYPE:
            name += _EXT_FOR_TYPE[artifact.media_type]
        system = ""
        if artifact.execution_id:
            system = "lab" if self._system_of(artifact.execution_id) == "lab" else "collective"
        return self.store.add(artifact_id=artifact_id, project_id=artifact.project_id, name=name,
                              original_name=artifact.title, role=role, state=K.CURRENT,
                              origin="upload" if human else "agent", system=system,
                              detected={"family": family}, source={"by": artifact.created_by_member_id})

    def _adopt_all(self, project_id: str) -> None:
        known = {r.artifact_id for r in self.store.for_project(project_id)}
        for artifact in self.app.ledger.list_project(project_id):
            if artifact.id not in known:
                self._ensure(artifact.id)

    def _is_evidence(self, artifact) -> bool:
        evidence = getattr(self.app, "evidence", None)
        if evidence is None or not artifact.project_id:
            return False
        return any(artifact.id in e.artifact_ids for e in evidence.for_project(artifact.project_id, limit=200)
                   if e.kind in ("shown", "proof"))

    def _state(self, row, artifact=None) -> str:
        artifact = artifact or self.app.ledger.get(row.artifact_id)
        if row.state == K.CURRENT and artifact.status is ArtifactStatus.ACCEPTED:
            return ACCEPTED_STATE
        if artifact.status is ArtifactStatus.SUPERSEDED:
            return K.SUPERSEDED
        return row.state

    def _score(self, row, query: str) -> float:
        words = [w for w in re.findall(r"[a-z0-9]+", query.casefold()) if len(w) > 1]
        hay = " ".join([row.name, row.original_name, row.note, row.role, row.detected.get("family", ""),
                        self.app.ledger.get(row.artifact_id).media_type]).casefold()
        score = sum(2.0 if w in row.name.casefold() else 1.0 for w in words if w in hay)
        synonyms = {"image": ("png", "jpg", "jpeg", "webp", "picture", "photo", "render"),
                    "video": ("mp4", "webm", "mov", "clip", "recording"), "model": ("glb", "gltf", "fbx", "obj", "3d"),
                    "document": ("pdf", "spec", "specification", "doc"), "web": ("html", "prototype", "page")}
        for family, words_for in synonyms.items():
            if row.detected.get("family") == family and any(w in words for w in (family, *words_for)):
                score += 1.5
        if row.state == K.SUPERSEDED:
            score -= 0.5
        return score

    def _write_scope(self, execution_id: str):
        lab = getattr(self.app, "lab", None)
        return lab.write_scope(execution_id) if lab is not None and lab.owns(execution_id) else None

    def _system_of(self, execution_id: str) -> str:
        lab = getattr(self.app, "lab", None)
        if execution_id and lab is not None and lab.owns(execution_id):
            return "lab"
        return "collective"

    def _by(self, actor: str) -> str:
        if not actor or actor.startswith("human:"):
            return "Chris"
        if actor == VERDELL_ID or actor.startswith("system:"):
            return "Verdell"
        try:
            return self.app.work.name_of(actor)
        except Exception:
            return actor

    def _names(self, member_ids) -> str:
        return ", ".join(self._by(m) for m in member_ids) or "nobody"

    def _project(self, project_id: str):
        if not (project_id or "").startswith("prj_"):
            raise LookupError("Materials belong to a project.")
        return self.app.projects.get(project_id)


ACCEPTED_STATE = K.ACCEPTED


def _default_role(family: str, by: str) -> str:
    if not by.startswith("human:"):
        return K.GENERATED
    if family in ("image", "video", "audio", "web"):
        return K.REFERENCE
    if family in ("document", "text"):
        return K.SOURCE
    return K.ASSET


def _access(access: dict | None) -> dict:
    access = dict(access or {"scope": "project"})
    scope = access.get("scope", "project")
    if scope not in ("project", "members", "private"):
        raise ValueError("Access is project, members or private.")
    out = {"scope": scope}
    if scope == "members":
        out["members"] = [str(m) for m in access.get("members") or []]
    systems = [s for s in access.get("systems") or [] if s in ("lab", "collective")]
    if systems:
        out["systems"] = systems
    trust = access.get("trust") or {}
    if trust.get("scripts") or trust.get("network"):
        # Chris's explicit word that this content may run its scripts (or reach the network) when rendered.
        out["trust"] = {"scripts": bool(trust.get("scripts")), "network": bool(trust.get("network"))}
    return out


def _access_summary(access: dict, names) -> dict:
    scope = (access or {}).get("scope", "project")
    text = {"project": "Everyone working on this project", "private": "Only you",
            "members": f"Only {names(access.get('members') or [])}"}.get(scope, scope)
    if access.get("systems"):
        text += f" (in {' and '.join(s.upper() for s in access['systems'])})"
    if (access.get("trust") or {}).get("scripts"):
        text += "; you allowed its scripts to run when it is rendered"
    return {**access, "summary": text}


def _detected(found: K.Detected) -> dict:
    out = {"family": found.family}
    if found.mismatch:
        out["mismatch"] = found.mismatch
    if found.executable:
        out["executable"] = True
    return out


def _real(project_id: str) -> str:
    return project_id if (project_id or "").startswith("prj_") else ""


def _exists(executions, execution_id: str) -> bool:
    try:
        executions.get(execution_id)
        return True
    except LookupError:
        return False
