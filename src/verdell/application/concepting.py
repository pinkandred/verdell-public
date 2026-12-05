"""Concept Phase orchestration: from an approved proposal to a felt creative direction.

Proposal answers “what are we making?”. Concept Phase answers “what does this actually become?”
by making the smallest, highest-signal set of medium-appropriate Concept Artifacts and asking
Chris to react before production planning begins.

This is lifecycle, not a new specialist. Existing crafts, runtime image backends, writing, and the
ledger do the making. Failure follows the autonomy ladder; it is not immediately NEEDS YOU.
"""

from __future__ import annotations

import logging
import re
import threading
import time

from pathlib import Path

from ..artifacts.ledger import MARK_EXPLORATORY, MARK_PRIME, MARK_REFERENCE
from ..artifacts.models import ArtifactContract, ArtifactStatus, RelationKind
from ..autonomy import NEEDS_YOU, RETRY, VARY, classify_failure, next_step
from ..executions import Author, WorkKind
from ..identity import VERDELL_ID, VERDELL_NAME
from ..review import Decision
from .concept_production import (
    ConceptChoice, GODOT_PROTOTYPE, image_prompt, inventory, is_raster,
    offers_for_prompt, producer_member, select_capability,
)
from .concepts import (
    ACCEPTED, CANDIDATE, ESTABLISHED, EXPLORING, FAILED, INTERRUPTED, ITERATING, PRESENTING,
    REJECTED, SUPERSEDED, ConceptStore,
)
from .planning import Planner, executive_role
from .proposals import extract_json_object, _clean

log = logging.getLogger("verdell.concepting")

PLAN_MARKER = "CONCEPT PHASE PLAN"
MAKE_MARKER = "CONCEPT ARTIFACT"
CLASSIFY_MARKER = "CONCEPT MESSAGE CLASSIFICATION"

_APPROVE = re.compile(
    r"^\s*(approve[d]?|yes|yes please|go ahead|let'?s (do|go with) it|let'?s go|do it|"
    r"this (one|direction)|concept [a-d]( is (it|closest|the one))?)\s*[.!]*\s*$", re.I)
_REROLL = re.compile(r"^\s*re-?roll(\s+it)?\s*[.!]*\s*$", re.I)
_REROLL_WITH = re.compile(r"^\s*re-?roll(\s+it)?\s*(with|:|,|-)\s*(?P<direction>.+)$", re.I | re.S)
_VARY = re.compile(r"^\s*(variations?|vary|another take|try another)\b", re.I)
_COMBINE = re.compile(r"^\s*combine\b", re.I)
_REDIRECT = re.compile(r"^\s*(redirect|start over|different direction|wrong direction)\b", re.I)
_LABELS = "ABCDEFGH"

PLAN_PROMPT = f"""You are Verdell deciding which Concept Artifacts to make for an approved proposal.

{PLAN_MARKER}

Chris approved the proposal. That answers what we are making. Do not ask whether to start concepting.
Do not plan production, chapters, or a workbench. Do not name providers, models, or tools.

A Concept Artifact is the smallest thing that lets Chris SEE, READ, HEAR, PLAY, or EXPERIENCE whether
the proposed direction works. Prefer a real native medium (a generated image, a written passage, a tiny
playable prototype) over a symbolic placeholder. Do not ask for a full production: one or two strong
studies, not every character, not a screenplay, not a whole level.

Decide from the proposal:
- which aspects are still abstract
- which unresolved creative decisions would propagate most strongly downstream
- what Chris needs to see, hear, read, play, or experience to evaluate the idea
- what can be explored inexpensively now
- whether one concept is enough, or several meaningfully different directions would inform the choice

Use the smallest set that creates meaningful information. Sometimes one strong artifact. Sometimes
comparison. Never a fixed count. Never mechanical internals (call a model, save JSON, run a tool).

Return ONLY JSON:
{{
  "exploring": string,
  "rationale": string,
  "artifacts": [
    {{
      "key": string,
      "title": string,
      "purpose": string,
      "kind": string,
      "medium": "visual" or "writing" or "gameplay" or "audio" or "ui",
      "owner": string,
      "experience": "see" or "read" or "hear" or "play" or "experience",
      "uncertainty": string
    }}
  ]
}}
"""

MAKE_PROMPT = f"""You are Verdell making one Concept Artifact so Chris can experience the direction.

{MAKE_MARKER}

This is exploration, not production. Make something concrete and specific in the requested form.
Carry forward any retained qualities and user direction. Do not name providers, models, or tools.

If form is svg: return a complete, well-formed SVG (xmlns, viewBox) that reads as a study, not a
finished illustration. If form is text: return the concept itself (outline, passage, treatment,
motif description) — not a description of what you would write.

Return ONLY JSON:
{{
  "title": string,
  "body": string,
  "media": "image/svg+xml" or "text/plain"
}}
"""

CLASSIFY_PROMPT = CLASSIFY_MARKER + """

You are Verdell. Chris is reacting to Concept Artifacts for an approved project.

The concepts: {concepts}
Accumulated direction: {direction}

Classify his message:
- approve: he accepts this concept / direction (optionally naming which: "concept B", "the outline").
- reroll: generate another concept while incorporating his feedback. Preserve accepted qualities.
- vary: keep the core direction, explore specific alternatives.
- combine: preserve selected elements from more than one concept and synthesize them.
- redirect: reject the current direction; he is giving a substantially different one.
- chat: a question or conversation that does not ask for a new concept or a decision.

Return ONLY JSON: {{"kind": "approve|reroll|vary|combine|redirect|chat", "direction": string,
"retain": string, "labels": [string]}}
"""


class ConceptInvalid(ValueError):
    """Structured output could not become a concept plan or artifact."""


class _Run:
    def __init__(self, phase_id: str) -> None:
        self.id = phase_id
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None


class Concepting:
    def __init__(self, app, store: ConceptStore, conversations, planner: Planner) -> None:
        self.app = app
        self.store = store
        self.conversations = conversations
        self.planner = planner
        self._runs: dict[str, _Run] = {}
        self._lock = threading.Lock()
        #: True while a typed message (not a button) is being acted on: its action is not an independent human signal.
        self._text = threading.local()
        self.run_inline = False
        #: Tests inject an inventory so selection is deterministic; live runs discover from the app.
        self._inventory = None
        #: Tests inject `(prompt, references, capability) -> {data, media_type, extra}`.
        self._produce_image = None
        #: Tests inject `(item, capability) -> {data, media_type, extra, kind}`.
        self._produce_prototype = None

    # ── lifecycle ────────────────────────────────────────────────────────────
    def recover(self) -> None:
        """After a restart: resume Concept Phase work that was in flight. Proposal approval already
        authorised concepting; do not ask Chris for a second permission."""
        for phase in self.store.interrupted():
            if phase.id in self._runs:
                continue
            try:
                self.store.update(phase.id, status=INTERRUPTED, error="Verdell restarted while concepting.")
                self._begin(self.store.get(phase.id), reason="resume")
            except Exception:
                log.exception("could not resume Concept Phase for %s", phase.project_id)

    def after_approval(self, *, project, proposal, conversation) -> dict:
        """Enter Concept Phase. Proposal approval is permission to concept; production is not."""
        phase = self.store.start(project_id=project.id, proposal_id=getattr(proposal, "id", "") or "")
        self._begin(phase, reason="approval")
        self.wait(phase.id, timeout=180)
        return self.card(project.id) or {"status": EXPLORING, "candidates": [], "accepted": []}

    def card(self, project_id: str) -> dict | None:
        phase = self.store.for_project(project_id)
        if phase is None:
            return None
        return phase.as_product(self.store.candidates(phase.id))

    def production_eligible(self, project_id: str) -> bool:
        return self.store.production_eligible(project_id)

    # ── Chris's reaction ─────────────────────────────────────────────────────
    def decide(self, project_id: str, *, action: str, direction: str = "", retain: str = "",
               candidate_ids: list[str] | None = None, labels: list[str] | None = None) -> dict:
        phase = self.store.for_project(project_id)
        if phase is None:
            raise LookupError(project_id)
        if phase.status == ESTABLISHED:
            return self._established_payload(phase)
        action = (action or "").strip().lower()
        if action not in {"approve", "reroll", "vary", "combine", "redirect"}:
            raise ValueError(f"unknown concept action {action!r}")
        selected = self._resolve_selected(phase, candidate_ids, labels)
        direction = " ".join((direction or "").split())
        retain = " ".join((retain or "").split())
        conversation = self.conversations.for_member(project_id, VERDELL_ID)
        if action == "approve":
            return self._approve(phase, selected, direction=direction, conversation=conversation)
        kind = {"reroll": "reroll", "vary": "vary", "combine": "combine", "redirect": "redirect"}[action]
        if not direction and kind in {"combine", "redirect", "reroll"}:
            if kind == "reroll":
                direction = ""
            elif kind == "combine":
                direction = "Combine the selected concepts."
            else:
                raise ValueError("a redirect needs a new creative direction")
        entry = {"at": time.time(), "kind": kind, "text": direction, "retain": retain,
                 "from": [c.id for c in selected]}
        self.store.append_direction(phase.id, entry)
        if conversation is not None and direction:
            self.conversations.add_message(conversation.id, "user", direction)
        next_status = ITERATING
        if kind == "redirect":
            self.store.set_round_status(phase.id, from_status=CANDIDATE, to_status=REJECTED)
            self._reject_artifacts(self.store.candidates(phase.id), rationale="redirected")
        else:
            self.store.set_round_status(phase.id, from_status=CANDIDATE, to_status=SUPERSEDED)
        phase = self.store.update(phase.id, status=next_status, error="")
        reply = _iteration_reply(kind, direction, retain)
        if conversation is not None:
            self.conversations.add_message(conversation.id, "assistant", reply)
        self._begin(phase, reason=kind, selected=selected, retain=retain, direction=direction)
        if self.run_inline:
            self.wait(phase.id, timeout=180)
        payload = {"reply": reply, "member_name": VERDELL_NAME, "project_id": project_id,
                   "concept": self.card(project_id)}
        return payload

    def on_message(self, *, project, text: str) -> dict | None:
        """Before a project Verdell turn: act on an open Concept Phase. None = ordinary conversation."""
        self._text.active = True
        try:
            return self._on_message(project=project, text=text)
        finally:
            self._text.active = False

    def _on_message(self, *, project, text: str) -> dict | None:
        phase = self.store.for_project(project.id)
        if phase is None or phase.status == ESTABLISHED:
            return None
        if phase.status in {EXPLORING, ITERATING}:
            return None
        if phase.status in {FAILED, INTERRUPTED}:
            lowered = text.lower()
            if any(word in lowered for word in ("try again", "retry", "pick it up", "continue", "resume")):
                self.store.update(phase.id, status=ITERATING if phase.iteration else EXPLORING, error="")
                self._begin(self.store.get(phase.id), reason="retry")
                reply = "I'll try the concepts again."
                conversation = self.conversations.for_member(project.id, VERDELL_ID)
                if conversation is not None:
                    self.conversations.add_message(conversation.id, "user", text)
                    self.conversations.add_message(conversation.id, "assistant", reply)
                return {"reply": reply, "member_name": VERDELL_NAME, "project_id": project.id,
                        "concept": self.card(project.id), "artifacts": [], "pending": False}
            return None
        kind, direction, retain, labels = self._classify(phase, text)
        if kind == "chat":
            return None
        conversation = self.conversations.for_member(project.id, VERDELL_ID)
        if conversation is not None:
            self.conversations.add_message(conversation.id, "user", text)
        result = self.decide(project.id, action=kind, direction=direction or text, retain=retain,
                             labels=labels)
        return {**result, "artifacts": [], "pending": False}

    def _classify(self, phase, text: str) -> tuple[str, str, str, list[str]]:
        if _APPROVE.match(text):
            return "approve", "", "", _labels_in(text)
        if _REROLL.match(text):
            return "reroll", "", "", []
        match = _REROLL_WITH.match(text)
        if match:
            return "reroll", match.group("direction").strip(), "", []
        if _COMBINE.match(text):
            return "combine", text, "", _labels_in(text)
        if _REDIRECT.match(text):
            return "redirect", text, "", []
        if _VARY.match(text):
            return "vary", text, "", []
        current = self.store.current_candidates(phase.id)
        listing = "; ".join(
            f"{c.label or c.title}: {c.title} ({c.kind}, {c.medium})" for c in current) or "(none yet)"
        held = "; ".join(
            f"{d.get('kind', '')}: {d.get('text', '')}" + (f" keep {d['retain']}" if d.get("retain") else "")
            for d in phase.direction) or "(none)"
        details: dict = {"direction": "", "retain": ""}

        def generative() -> str:
            prompt = CLASSIFY_PROMPT.format(concepts=listing, direction=held)
            try:
                raw, _ = self.app.runner.complete_once(
                    scope_key=f"classify-concept-{phase.project_id}", system_prompt=prompt,
                    message=f"Chris: {text}", role="conversation", timeout=90, max_iterations=1)
                data = extract_json_object(raw) or {}
            except Exception as exc:
                log.info("concept message classification failed: %s", exc)
                return "chat"
            kind = str(data.get("kind") or "chat").strip().lower()
            if kind not in {"approve", "reroll", "vary", "combine", "redirect", "chat"}:
                kind = "chat"
            details.update(direction=str(data.get("direction") or "").strip(), retain=str(data.get("retain") or "").strip(),
                           labels=[str(x).strip().upper()[:1] for x in (data.get("labels") or []) if str(x).strip()])
            return kind

        kind = generative()
        return kind, details["direction"], details["retain"], details.get("labels", [])

    # ── runs ─────────────────────────────────────────────────────────────────
    def _begin(self, phase, *, reason: str, selected=(), retain: str = "", direction: str = "") -> None:
        handle = _Run(phase.id)
        with self._lock:
            self._runs[phase.id] = handle
        work = lambda: self._execute(handle, phase.id, reason, tuple(selected), retain, direction)  # noqa: E731
        if self.run_inline:
            work()
        else:
            handle.thread = threading.Thread(target=work, name=f"verdell-concept-{phase.id}", daemon=True)
            handle.thread.start()

    def wait(self, phase_id: str, timeout: float = 180) -> None:
        handle = self._runs.get(phase_id)
        if handle is not None and handle.thread is not None:
            handle.thread.join(timeout)

    def _execute(self, handle: _Run, phase_id: str, reason: str, selected, retain: str, direction: str) -> None:
        try:
            self._run_round(handle, phase_id, reason, selected, retain, direction)
        except Exception as exc:
            log.exception("concepting %s failed", phase_id)
            self._failed(phase_id, exc)
        finally:
            with self._lock:
                self._runs.pop(handle.id, None)

    def _run_round(self, handle, phase_id: str, reason: str, selected, retain: str, direction: str) -> None:
        phase = self.store.get(phase_id)
        project = self.app.projects.get(phase.project_id)
        proposal = None
        if phase.proposal_id:
            try:
                proposal = self.app.proposals.get(phase.proposal_id)
            except LookupError:
                proposal = None
        autonomy = self.app.work.autonomy(project.id)
        attempts = 0
        last_error = ""
        failed_ids: list[str] = []
        while True:
            if handle.cancel.is_set():
                self.store.update(phase.id, status=INTERRUPTED, error="stopped")
                return
            attempts += 1
            phase = self.store.update(phase.id, attempts=attempts, error="")
            try:
                plan = self._plan(project, proposal, phase, reason, selected, retain, direction,
                                  self.app.members.list_assignments(project.id))
                made = []
                for index, item in enumerate(plan["artifacts"]):
                    artifact, candidate_fields, choice = self._make(
                        project, proposal, phase, item, reason, selected, retain, direction,
                        exclude=tuple(failed_ids))
                    label = _LABELS[index] if len(plan["artifacts"]) > 1 else ""
                    candidate = self.store.add_candidate(
                        phase_id=phase.id, project_id=project.id, artifact_id=artifact.id,
                        label=label, title=candidate_fields["title"], purpose=item["purpose"],
                        kind=item["kind"], medium=item["medium"], form=choice.capability.form,
                        owner=item["owner"], iteration=phase.iteration + 1,
                        retain=retain, direction=direction)
                    made.append((candidate, choice))
                phase = self.store.update(
                    phase.id, status=PRESENTING, exploring=plan["exploring"], rationale=plan["rationale"],
                    iteration=phase.iteration + 1, error="")
                self._presented(phase, [c for c, _ in made], choices=[ch for _, ch in made])
                return
            except Exception as exc:
                last_error = str(exc)[:500]
                failed_id = getattr(exc, "capability_id", "") or ""
                if failed_id and failed_id not in failed_ids:
                    failed_ids.append(failed_id)
                failure = classify_failure(last_error)
                step = next_step(autonomy, attempts=attempts, failure=failure, handoff_available=False)
                log.info("concept round %s attempt %s failed (%s): %s", phase.id, attempts, step, last_error)
                if step == RETRY:
                    continue
                if step == VARY:
                    direction = (direction + " Try a different inexpensive form of the same question.").strip()
                    continue
                if step == NEEDS_YOU:
                    self._needs_you(phase, last_error, failure)
                    return
                self.store.update(phase.id, status=FAILED, error=last_error)
                self._blocked(phase, last_error)
                return

    def capabilities_for(self, project_id: str):
        if self._inventory is not None:
            return list(self._inventory)
        return inventory(self.app, project_id)

    def _plan(self, project, proposal, phase, reason, selected, retain, direction, assignments) -> dict:
        text, _ = self.app.runner.complete_once(
            scope_key=project.id, system_prompt=PLAN_PROMPT,
            message=_plan_context(project, proposal, phase, reason, selected, retain, direction, assignments,
                                  capabilities=self.capabilities_for(project.id)),
            project_id=project.id, role=executive_role(self.app, project.id), timeout=90, max_iterations=1)
        return parse_plan(text)

    def _make(self, project, proposal, phase, item, reason, selected, retain, direction, *,
              exclude: tuple[str, ...] = ()):
        choice = select_capability(
            item, self.capabilities_for(project.id), selected=selected, reason=reason, exclude=exclude)
        try:
            if choice.capability.producer == "image":
                artifact, payload = self._make_image(
                    project, proposal, phase, item, reason, selected, retain, direction, choice)
            elif choice.capability.producer == "prototype":
                artifact, payload = self._make_prototype(
                    project, proposal, phase, item, reason, selected, retain, direction, choice)
            else:
                artifact, payload = self._make_authored(
                    project, proposal, phase, item, reason, selected, retain, direction, choice)
        except Exception as exc:
            if not getattr(exc, "capability_id", ""):
                try:
                    exc.capability_id = choice.capability.id
                except Exception:
                    pass
            raise
        return artifact, payload, choice

    def _make_authored(self, project, proposal, phase, item, reason, selected, retain, direction, choice):
        planned = dict(item)
        planned["form"] = choice.capability.form
        text, _ = self.app.runner.complete_once(
            scope_key=project.id, system_prompt=MAKE_PROMPT,
            message=_make_context(project, proposal, phase, planned, reason, selected, retain, direction),
            project_id=project.id, role=executive_role(self.app, project.id), timeout=90, max_iterations=1)
        payload = parse_artifact(text, planned)
        media = payload["media"]
        kind = "svg_concept" if media.startswith("image/") else "design_note"
        extra = _concept_extra(item, phase, retain, direction, choice)
        return self._record_concept(
            project, payload["title"], payload["body"].encode("utf-8"), media, kind, item, selected, extra), payload

    def _make_image(self, project, proposal, phase, item, reason, selected, retain, direction, choice):
        prompt = image_prompt(project, proposal, item, retain=retain, direction=direction, selected=selected)
        references = self._reference_paths(project, selected, choice)
        extra = _concept_extra(item, phase, retain, direction, choice)
        extra["prompt"] = prompt
        if self._produce_image is not None:
            produced = self._produce_image(prompt=prompt, references=references, capability=choice.capability,
                                           edit=choice.edit)
        else:
            produced = self._produce_runtime_image(project, prompt, choice, references)
        data = produced["data"]
        media = produced.get("media_type") or "image/png"
        extra.update(produced.get("extra") or {})
        extra["producer"] = extra.get("producer") or choice.capability.id
        artifact = self._record_concept(
            project, (produced.get("title") or item.get("title") or "Concept")[:200],
            data, media, "image", item, selected, extra,
            member_id=producer_member(self.app, choice.capability, owner=item.get("owner") or ""),
            execution_id=str(produced.get("execution_id") or ""),
            executed_tool=str(produced.get("executed_tool") or choice.capability.id))
        return artifact, {"title": artifact.title, "body": "", "media": media}

    def _make_prototype(self, project, proposal, phase, item, reason, selected, retain, direction, choice):
        extra = _concept_extra(item, phase, retain, direction, choice)
        if self._produce_prototype is not None:
            produced = self._produce_prototype(item=item, capability=choice.capability, retain=retain,
                                               direction=direction)
            data = produced["data"]
            media = produced.get("media_type") or "text/plain"
            kind = produced.get("kind") or "scene"
            extra.update(produced.get("extra") or {})
            artifact = self._record_concept(
                project, (produced.get("title") or item.get("title") or "Prototype")[:200],
                data, media, kind, item, selected, extra,
                member_id=producer_member(self.app, choice.capability, owner=item.get("owner") or ""),
                executed_tool=str(produced.get("executed_tool") or GODOT_PROTOTYPE))
            return artifact, {"title": artifact.title, "body": "", "media": media}
        raise ConceptInvalid(
            "a playable prototype is the right concept, but no prototype producer is available")

    def _produce_runtime_image(self, project, prompt: str, choice: ConceptChoice, references: list[str]) -> dict:
        result = self.app.backend.generate_image(
            prompt, provider=choice.capability.backend, references=tuple(references), aspect_ratio="square")
        path = Path(result["path"])
        data = path.read_bytes()
        media = "image/png"
        if path.suffix.lower() in {".jpg", ".jpeg"}:
            media = "image/jpeg"
        elif path.suffix.lower() == ".webp":
            media = "image/webp"
        return {"data": data, "media_type": media, "executed_tool": "image_generate",
                "extra": {"runtime_provider": result.get("provider"), "model": result.get("model"),
                          "source_path": str(path)}}

    def _reference_paths(self, project, selected, choice: ConceptChoice) -> list[str]:
        if not choice.edit and not choice.reference_ids:
            return []
        folder = Path(project.workspace) / "concept-refs"
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for candidate in selected:
            artifact_id = getattr(candidate, "artifact_id", "")
            if not artifact_id:
                continue
            try:
                artifact = self.app.ledger.get(artifact_id)
            except LookupError:
                continue
            if not is_raster(artifact.media_type):
                continue
            suffix = { "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp",
                       "image/gif": ".gif" }.get(artifact.media_type.split(";")[0], ".png")
            path = folder / f"{artifact.id}{suffix}"
            if not path.exists():
                path.write_bytes(self.app.ledger.bytes_of(artifact.id))
            paths.append(str(path))
        return paths

    def _record_concept(self, project, title: str, data: bytes, media: str, kind: str, item: dict,
                        selected, extra: dict, *, member_id: str = VERDELL_ID, execution_id: str = "",
                        executed_tool: str = "concept_phase"):
        relations = []
        prior = [c for c in selected if getattr(c, "artifact_id", "")]
        if prior:
            relations.append((RelationKind.VARIANT_OF, prior[0].artifact_id))
        artifact = self.app.ledger.record(
            data=data, kind=kind, title=title[:200], media_type=media,
            provenance={"project_id": project.id, "member_id": member_id or VERDELL_ID,
                        "execution_id": execution_id, "hermes_session_id": "", "segment_seq": 0,
                        "route": {}, "executed_tool": executed_tool,
                        "input_artifact_ids": tuple(c.artifact_id for c in prior),
                        "contract": ArtifactContract(purpose=item.get("purpose") or "Concept Artifact"),
                        "extra": extra},
            relations=relations)
        self.app.ledger.mark(artifact.id, MARK_EXPLORATORY, note=item.get("purpose") or "Concept Artifact",
                             marked_by="verdell:concepting")
        return artifact

    def _presented(self, phase, made, choices=()) -> None:
        self.app.attention.resolve_key(f"concept:{phase.project_id}", "new-round")
        conversation = self.conversations.for_member(phase.project_id, VERDELL_ID)
        names = ", ".join((c.label + " · " if c.label else "") + c.title for c in made) or "a concept"
        reply = (f"Here is what this actually becomes, before we produce: {names}. "
                 "Approve the direction, reroll with what to keep and change, ask for variations, "
                 "combine what you like, or redirect.")
        notes = [ch.note for ch in (choices or ()) if getattr(ch, "fidelity_drop", False) and ch.note]
        if notes:
            reply += " " + " ".join(notes)
        if conversation is not None:
            self.conversations.add_message(conversation.id, "assistant", reply)
        self.app.attention.record_outcome(
            kind="concept", title="Concepts ready", summary=reply, project_id=phase.project_id,
            artifact_ids=tuple(c.artifact_id for c in made if c.artifact_id))

    def _failed(self, phase_id: str, exc: Exception) -> None:
        try:
            self.store.update(phase_id, status=FAILED, error=str(exc)[:500])
            self._blocked(self.store.get(phase_id), str(exc)[:500])
        except Exception:
            log.exception("could not record concept failure for %s", phase_id)

    def _blocked(self, phase, error: str) -> None:
        self.app.attention.raise_item(
            kind="blocked", title="Concepting needs another approach",
            detail=error or "The concepts could not be made this time. The project is still here.",
            needs_user=False, project_id=phase.project_id, dedupe_key=f"concept-blocked:{phase.id}")
        conversation = self.conversations.for_member(phase.project_id, VERDELL_ID)
        if conversation is not None:
            self.conversations.add_message(
                conversation.id, "assistant",
                "I couldn't finish the concepts just now. The project is still here — tell me to try again.")

    def _needs_you(self, phase, error: str, failure: str) -> None:
        self.store.update(phase.id, status=FAILED, error=error)
        title = "A credential is needed to concept" if failure == "credential" else \
            "A model setting doesn't work for concepting"
        self.app.attention.raise_item(
            kind="credential", title=title, detail=error, needs_user=True,
            project_id=phase.project_id, dedupe_key=f"concept-credential:{phase.project_id}")

    # ── approval → production ────────────────────────────────────────────────
    def _approve(self, phase, selected, *, direction: str, conversation) -> dict:
        current = self.store.current_candidates(phase.id)
        if not current:
            raise ValueError("there are no concepts to approve yet")
        chosen = selected or current
        chosen_ids = {c.id for c in chosen}
        self.store.append_direction(phase.id, {
            "at": time.time(), "kind": "approve", "text": direction,
            "from": [c.id for c in chosen]})
        accepted_artifacts = []
        for candidate in current:
            if candidate.id in chosen_ids:
                self.store.set_candidate_status(candidate.id, ACCEPTED)
                self._authorise(candidate)
                accepted_artifacts.append(candidate)
            else:
                self.store.set_candidate_status(candidate.id, REJECTED)
                self._reject_one(candidate, "not the approved direction")
        self._write_direction(phase, accepted_artifacts, direction)
        phase = self.store.update(phase.id, status=ESTABLISHED, established_at=time.time(), error="")
        project = self.app.projects.get(phase.project_id)
        proposal = None
        if phase.proposal_id:
            try:
                proposal = self.app.proposals.get(phase.proposal_id)
            except LookupError:
                proposal = None
        objective = self.planner.after_approval(project=project, proposal=proposal, conversation=conversation)
        titles = ", ".join(c.title for c in accepted_artifacts) or "the concept"
        reply = (f"The direction is established from {titles}. "
                 "Production can begin from that evidence rather than from the proposal alone.")
        if objective is not None:
            reply += f" First we're working toward {objective.title}."
        if conversation is not None:
            self.conversations.add_message(conversation.id, "assistant", reply)
        return {
            "reply": reply, "member_name": VERDELL_NAME, "project_id": project.id,
            "concept": self.card(project.id),
            "objective": objective.as_product() if objective is not None else None,
        }

    def _authorise(self, candidate) -> None:
        if not candidate.artifact_id:
            return
        try:
            self.app.review.decide(
                artifact_id=candidate.artifact_id, decision=Decision.APPROVE,
                reviewer=Author("human", "chris"),
                rationale="Approved Concept Artifact; established creative direction.")
        except Exception:
            log.info("could not accept concept artifact %s", candidate.artifact_id, exc_info=True)
        try:
            self.app.ledger.unmark(candidate.artifact_id, MARK_EXPLORATORY)
            self.app.ledger.mark(
                candidate.artifact_id, MARK_PRIME,
                note=candidate.purpose or "Approved concept direction",
                marked_by="verdell:concepting")
            self.app.ledger.mark(
                candidate.artifact_id, MARK_REFERENCE,
                note=candidate.purpose or "Approved concept direction",
                marked_by="verdell:concepting")
        except LookupError:
            pass

    def _reject_one(self, candidate, rationale: str) -> None:
        if not candidate.artifact_id:
            return
        try:
            artifact = self.app.ledger.get(candidate.artifact_id)
            if artifact.status is ArtifactStatus.ACCEPTED:
                return
            self.app.review.decide(
                artifact_id=candidate.artifact_id, decision=Decision.REJECT,
                reviewer=Author("system", "verdell"), rationale=rationale)
        except Exception:
            log.info("could not reject concept artifact %s", candidate.artifact_id, exc_info=True)
        try:
            self.app.ledger.unmark(candidate.artifact_id, MARK_PRIME)
            self.app.ledger.unmark(candidate.artifact_id, MARK_EXPLORATORY)
        except LookupError:
            pass

    def _reject_artifacts(self, candidates, *, rationale: str) -> None:
        for candidate in candidates:
            if candidate.status == ACCEPTED:
                continue
            if candidate.status == CANDIDATE:
                self._reject_one(candidate, rationale)

    def _write_direction(self, phase, accepted, direction: str) -> None:
        project_id = phase.project_id
        creative = dict(self.app.projects.creative(project_id) or {})
        lines = [c.purpose or c.title for c in accepted]
        if direction:
            lines.append(direction)
        held = [d.get("text", "") for d in phase.direction if d.get("text")]
        summary = " ".join(part for part in (
            creative.get("proposition") or "",
            "; ".join(c.title for c in accepted),
            direction,
        ) if part)
        creative["concept"] = {
            "phase_id": phase.id,
            "established": True,
            "titles": [c.title for c in accepted],
            "artifact_ids": [c.artifact_id for c in accepted if c.artifact_id],
            "kinds": [c.kind for c in accepted],
            "summary": summary,
            "direction": list(phase.direction) + (
                [{"kind": "approve", "text": direction}] if direction else []),
        }
        brief = creative.get("brief") or ""
        proposal_id = creative.get("proposal_id") or phase.proposal_id
        self.app.projects.set_creative(project_id, proposal_id=proposal_id, brief=brief, creative=creative)
        content = (phase.rationale or phase.exploring or summary or "Concept direction established.")
        if held:
            content += "\n\nDirection along the way:\n- " + "\n- ".join(held[-8:])
        source = accepted[0].artifact_id if accepted else ""
        try:
            self.app.canon.add(
                project_id=project_id, title="Established concept direction",
                content=content[:8000], category="Direction",
                source_artifact_id=source, proposed_by="verdell:concepting",
                decided_by="human:chris")
        except Exception:
            log.info("could not file concept direction as Canon", exc_info=True)

    def _established_payload(self, phase) -> dict:
        objective = self.app.workbench.current_objective(phase.project_id)
        return {
            "reply": "The concept direction is already established.",
            "member_name": VERDELL_NAME, "project_id": phase.project_id,
            "concept": self.card(phase.project_id),
            "objective": objective.as_product() if objective is not None else None,
        }

    def _resolve_selected(self, phase, candidate_ids, labels) -> list:
        current = self.store.current_candidates(phase.id)
        if candidate_ids:
            wanted = set(candidate_ids)
            found = [c for c in self.store.candidates(phase.id) if c.id in wanted]
            if not found:
                raise LookupError("no such concept")
            return found
        if labels:
            wanted = {str(x).strip().upper()[:1] for x in labels}
            found = [c for c in current if c.label.upper() in wanted]
            return found
        return []

    def attention_decided(self, item, response: str) -> dict:
        """Chris answered the Concept Phase attention item."""
        project_id = item.project_id
        choice = (response or "").strip().lower()
        if choice in {"approve", "yes", "accept", "this one"}:
            action, direction = "approve", ""
        elif choice.startswith("reroll"):
            action, direction = "reroll", response.partition(" ")[2].strip()
        elif choice.startswith("vary"):
            action, direction = "vary", response.partition(" ")[2].strip() or response
        elif choice.startswith("combine"):
            action, direction = "combine", response.partition(" ")[2].strip() or response
        elif choice.startswith("redirect"):
            action, direction = "redirect", response.partition(" ")[2].strip() or response
        else:
            action, direction = "reroll", response
        self.app.attention.resolve(item.id, action)
        return self.decide(project_id, action=action, direction=direction)


def project_id_of(phase) -> str:
    return phase.project_id if str(phase.project_id).startswith("prj_") else ""


def parse_plan(text: str) -> dict:
    data = extract_json_object(text)
    if not data:
        raise ConceptInvalid("structured output was not a JSON object")
    exploring = _clean(data.get("exploring") or data.get("abstract") or data.get("question"), 400)
    rationale = _clean(data.get("rationale") or data.get("why"), 600)
    raw = data.get("artifacts") or data.get("concepts") or []
    if not isinstance(raw, list) or not raw:
        raise ConceptInvalid("concepting needs at least one Concept Artifact")
    artifacts = []
    seen = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        key = _clean(item.get("key") or item.get("id") or f"c{index + 1}", 40)
        title = _clean(item.get("title"), 120)
        purpose = _clean(item.get("purpose") or item.get("reveals") or item.get("why"), 400)
        kind = _clean(item.get("kind") or item.get("type"), 80) or "study"
        medium = _clean(item.get("medium"), 40) or "writing"
        owner = _clean(item.get("owner") or item.get("member"), 40)
        form = str(item.get("form") or item.get("format") or "").strip().lower()
        experience = _clean(item.get("experience") or item.get("sense"), 20)
        uncertainty = _clean(item.get("uncertainty") or purpose, 400)
        if form not in {"svg", "text", "image", "prototype", ""}:
            form = ""
        if not key or not title or key.casefold() in seen:
            continue
        seen.add(key.casefold())
        artifacts.append({
            "key": key, "title": title, "purpose": purpose, "kind": kind, "medium": medium,
            "owner": owner, "form": form, "experience": experience, "uncertainty": uncertainty,
        })
        if len(artifacts) == 4:
            break
    if not artifacts:
        raise ConceptInvalid("concepting needs at least one Concept Artifact")
    return {"exploring": exploring, "rationale": rationale, "artifacts": tuple(artifacts)}


def parse_artifact(text: str, item: dict) -> dict:
    data = extract_json_object(text)
    if not data:
        body = (text or "").strip()
        if not body:
            raise ConceptInvalid("concept artifact was empty")
        media = "image/svg+xml" if item.get("form") == "svg" or body.lstrip().startswith("<svg") else "text/plain"
        return {"title": item.get("title") or "Concept", "body": body, "media": media}
    title = _clean(data.get("title") or item.get("title"), 120) or "Concept"
    body = str(data.get("body") or data.get("content") or data.get("svg") or data.get("text") or "").strip()
    if not body:
        raise ConceptInvalid("concept artifact was empty")
    media = str(data.get("media") or data.get("media_type") or "").strip().lower()
    if media.startswith("image/svg") or (item.get("form") == "svg" and "<svg" in body.lower()):
        media = "image/svg+xml"
        if "<svg" not in body.lower():
            raise ConceptInvalid("an svg concept must be an SVG")
    else:
        media = "text/plain"
    return {"title": title, "body": body, "media": media}


def describe_concept_for_verdell(app, project_id: str) -> str:
    """Where Concept Phase stands, for Verdell's project conversation prompt."""
    store = getattr(app, "concepts", None)
    if store is None:
        return ""
    phase = store.for_project(project_id)
    if phase is None:
        return ""
    if phase.status == ESTABLISHED:
        accepted = store.accepted(phase.id)
        names = ", ".join(c.title for c in accepted) or "the approved concepts"
        return ("Concept direction is established. Production may proceed from "
                f"{names}. Rejected experiments are historical only — do not treat them as the direction.")
    if phase.status in {EXPLORING, ITERATING}:
        return ("This project is in Concept Phase. You are making inexpensive Concept Artifacts so Chris can "
                "experience the direction before production. Do not start a workbench, chapters, or broad "
                "production. Do not ask permission to concept — the approved proposal already did.")
    if phase.status == PRESENTING:
        current = store.current_candidates(phase.id)
        listing = _candidate_line(current)
        held = "; ".join(d.get("text", "") for d in phase.direction if d.get("text")) or "none yet"
        return ("This project is in Concept Phase. Concepts are on the table for Chris to react to:\n"
                f"{listing}\nAccumulated direction: {held}\n"
                "He may approve, reroll with direction (preserve what he wants kept), ask for variations, "
                "combine, or redirect. Do not start production until the direction is established.")
    if phase.status in {FAILED, INTERRUPTED}:
        return ("Concepting stopped before a direction was established. If Chris asks to continue, retry. "
                "Do not start production. Do not treat this as NEEDS YOU unless a credential is missing.")
    return ""


def _plan_context(project, proposal, phase, reason, selected, retain, direction, assignments=(),
                  capabilities=()) -> str:
    people = []
    for assignment in assignments or ():
        member = getattr(assignment, "member", assignment)
        role = getattr(assignment, "role", "") or getattr(member, "role", "")
        people.append(f"- {member.name} ({role})")
    parts = [
        f"Project title: {project.title}",
        f"Brief: {project.brief}",
        f"Direction: {project.direction.statement}",
        f"This round's reason: {reason}",
        "Collective:\n" + ("\n".join(people) or "- (none)"),
    ]
    if proposal is not None:
        parts.append(f"Approved proposal summary: {proposal.summary}")
        parts.append(f"Approved direction: {proposal.direction}")
        creative = getattr(proposal, "creative", None) or {}
        if creative.get("proposition"):
            parts.append("Proposition: " + creative["proposition"])
        if proposal.approach:
            parts.append("Immediate approach: " + "; ".join(proposal.approach))
        from ..creative.genesis import describe_direction
        described = describe_direction(creative)
        if described:
            parts.append("The creative direction (references, aesthetic, palette):\n" + described)
    if retain:
        parts.append("Retain these qualities: " + retain)
    if direction:
        parts.append("Change along these dimensions: " + direction)
    if selected:
        parts.append("Selected previous concepts:\n" + "\n".join(
            f"- {c.label + ' ' if c.label else ''}{c.title} ({c.kind}, {c.medium}): {c.purpose}"
            for c in selected))
    if phase.direction:
        parts.append("Accumulated user direction:\n" + "\n".join(
            f"- {d.get('kind', '')}: {d.get('text', '')}"
            + (f" (keep {d['retain']})" if d.get("retain") else "")
            for d in phase.direction))
    if capabilities:
        parts.append(offers_for_prompt(capabilities))
    return "\n\n".join(parts)


def _make_context(project, proposal, phase, item, reason, selected, retain, direction) -> str:
    parts = [
        f"Project: {project.title}",
        f"Brief: {project.brief}",
        f"Make this Concept Artifact: {item['title']}",
        f"Kind: {item['kind']}",
        f"Medium: {item['medium']}",
        f"Form: {item['form']}",
        f"What it should reveal: {item['purpose']}",
        f"Round reason: {reason}",
    ]
    if proposal is not None:
        parts.append(f"Proposal: {proposal.summary}")
        parts.append(f"Direction: {proposal.direction}")
    if retain:
        parts.append("Preserve: " + retain)
    if direction:
        parts.append("Change: " + direction)
    if selected:
        parts.append("Carry forward from:\n" + "\n".join(
            f"- {c.title}: {c.purpose}" + (f" / {c.retain}" if c.retain else "") for c in selected))
    if phase.direction:
        parts.append("User direction so far: " + " | ".join(
            d.get("text", "") for d in phase.direction if d.get("text")))
    return "\n\n".join(parts)


def _candidate_line(candidates) -> str:
    lines = []
    for candidate in candidates:
        prefix = f"Concept {candidate.label}: " if candidate.label else ""
        lines.append(f"{prefix}{candidate.title} — {candidate.kind} ({candidate.medium}). {candidate.purpose}".strip())
    return "\n".join(lines)


def _labels_in(text: str) -> list[str]:
    found = re.findall(r"\b(?:concept\s+)?([A-D])\b", text, re.I)
    return [x.upper() for x in found]


def _concept_extra(item: dict, phase, retain: str, direction: str, choice: ConceptChoice) -> dict:
    extra = {
        "concept": True, "kind": item.get("kind"), "medium": item.get("medium"),
        "iteration": phase.iteration + 1, "retain": retain, "direction": direction,
        "capability": choice.capability.id, "producer": choice.capability.id,
        "craft": choice.capability.craft, "backend": choice.capability.backend,
        "fidelity": choice.capability.fidelity, "fidelity_drop": choice.fidelity_drop,
        "preferred_capability": choice.preferred_id, "fidelity_note": choice.note,
        "edit": choice.edit, "reference_artifact_ids": list(choice.reference_ids),
    }
    return extra


def _iteration_reply(kind: str, direction: str, retain: str) -> str:
    if kind == "redirect":
        return "Understood — setting the last direction aside and exploring the new one."
    if kind == "combine":
        return "I'll keep what you picked and synthesize it into the next concept."
    if kind == "vary":
        return "Keeping the core direction and exploring that variation."
    if retain and direction:
        return f"Keeping {retain.rstrip('.')}, changing {direction.rstrip('.')}."
    if direction:
        return f"Got it — {direction.rstrip('.')}. I'll carry that into the next concept."
    return "I'll try another concept, carrying forward what already worked."
