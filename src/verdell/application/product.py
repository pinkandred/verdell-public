"""Product snapshots and conversational turns over existing verdell-next stores."""

from __future__ import annotations

import time

import re

from ..artifacts.ledger import MARK_DELIVERABLE, MARK_PRIME, MARK_REFERENCE
from ..artifacts.models import ArtifactContract, ArtifactStatus
from ..collective import CollectiveMember, IdentityKind
from ..executions import Author, ExecutionState
from ..identity import VERDELL_ID, VERDELL_NAME
from ..evidence import REVIEW
from ..projects import COLLECTIVE, Project
from .concepting import Concepting
from .conversations import ConversationStore
from .crystallization import Crystallizer
from .proposals import AWAITING, DRAFT, VISIBLE, ProposalStore

_ID_LEAK = re.compile(r"\(?\b(?:id )?(?:art|exe|rte|vss|obj|hof|mem|prj|cnv|msg|prp|wpc|att|out|sch|cnn|cnc|cph|cnd|ltn|lag|pss|bmm|evd)_[0-9a-f]{16}\b\)?",
                      re.I)

CONVERSATION_CONTRACT = ArtifactContract(
    purpose="Work produced during a conversation with a Collective member",
    requirements=("register finished visual work as an SVG artifact",),
    checks=("svg.well_formed", "svg.viewbox", "svg.max_bytes:80000"),
    media_type="image/svg+xml",
)


def public_text(text: str) -> str:
    """Drop internal ids from anything shown in the product UI."""
    cleaned = _ID_LEAK.sub("", text or "")
    cleaned = re.sub(r"``|\(\s*\)|`\s*`", "", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


class MemberBusy(RuntimeError):
    pass


class ProductService:
    def __init__(self, app, conversations: ConversationStore, proposals: ProposalStore | None = None) -> None:
        self.app = app
        self.conversations = conversations
        self.proposals = proposals or ProposalStore(app.db)
        self.crystallizer = Crystallizer(app, self.proposals, conversations)
        self.planner = self.crystallizer.planner
        self.concepting = Concepting(app, app.concepts, conversations, self.planner)

    def current_member(self, project_id: str) -> CollectiveMember | None:
        assigned = [obj.assigned_member_id for obj in self.app.projects.list_objectives(project_id)]
        if assigned:
            return self.app.members.get(assigned[-1])
        members = self.app.members.list()
        return members[0] if members else None

    def snapshot(self, project: Project) -> dict:
        app = self.app
        brain = getattr(app, "brain", None)
        if brain is not None:
            brain.close_if_idle(project.id, system=COLLECTIVE, busy=lambda: bool(app.work.active(project.id)))
        members = {m.id: m for m in app.members.list()}
        objectives = app.projects.list_objectives(project.id)
        associated = app.members.list_project(project.id)
        current = app.workbench.current_objective(project.id)
        pieces = app.workbench.list_pieces(current.id) if current is not None else []
        artifacts = app.ledger.list_project(project.id)
        member_ids = list(dict.fromkeys(
            [m.id for m in associated]
            + [obj.assigned_member_id for obj in objectives]
            + [piece.owner_id for piece in pieces]
            + [a.created_by_member_id for a in artifacts]))
        active = app.work.active(project.id)
        busy = {row["name"]: row for row in active}
        collective = [{**self._member_card(members[mid], busy),
                       "crafts": app.crafts.crafts_for(mid, project.id)}
                      for mid in member_ids if mid in members]
        files = [self._file_card(a) for a in artifacts]
        pieces_by_id = {piece.id: piece for piece in pieces}
        workbench = [self._piece_card(piece, members, pieces_by_id) for piece in pieces]
        attention = [i for i in app.work.attention_items(project.id)]
        needs_you = attention + self._project_attention(project.id)
        asking = any(i.get("needs_user") for i in needs_you)
        deliverable_ids = {a.id for a in app.ledger.marked(project.id, MARK_DELIVERABLE)}
        piece_execs = {p.execution_id for p in pieces if p.execution_id}
        deliverables = [self._file_card(a) for a in artifacts
                        if a.id in deliverable_ids or (a.execution_id in piece_execs and a.kind != "reference"
                                                      and a.status is not ArtifactStatus.REJECTED
                                                      and a.status is not ArtifactStatus.SUPERSEDED
                                                      and self._latest_take(a))]
        return {
            "id": project.id,
            "name": project.title,
            "status": "active" if active else ("needs_user" if asking else "idle"),
            "objective": project.brief,
            "current_objective": current.as_product() if current is not None else None,
            "collective": collective,
            "workbench": workbench,
            "planning": {"status": app.workbench.planning_status(project.id)},
            "active": active,
            "needs_you": needs_you,
            "recent": app.work.recent(project.id),
            "files": files,
            "deliverables": deliverables,
            "councils": app.councils.for_project(project.id),
            "artifacts": self._project_references(project.id),
            **self._project_direction(project.id),
            "canon": [e.as_product() for e in app.canon.list(project.id)],
            "schedules": app.schedules.list(project.id),
            "autonomy": app.product_settings.project_autonomy(project.id),
            "production": self.production(project.id, live=False),
            "gameplay": app.gameplay.project_view(project.id),
            "concept": self.enrich_concept(self.concepting.card(project.id)),
            # The same project in other working systems (LAB: its folder), so the Collective can hand over.
            "systems": sorted(app.projects.systems(project.id)),
            "lab": ({"folder": app.lab.store.project(project.id).folder}
                    if getattr(app, "lab", None) is not None and app.lab.store.is_lab(project.id) else None),
        }

    def production(self, project_id: str, *, live: bool = True) -> dict:
        """Where the project's game lives (its Godot project)."""
        app = self.app
        app.projects.get(project_id)
        godot = app.godot.status(project_id) if live else {"project_path": app.godot.project_path(project_id)}
        return {"godot": godot}

    def set_production(self, project_id: str, *, godot_project_path: str | None = None) -> dict:
        self.app.projects.get(project_id)
        if godot_project_path is not None:
            if godot_project_path.strip():
                self.app.godot.set_project(project_id, godot_project_path)
            else:
                self.app.settings.put(f"godot:project:{project_id}", "")
        return self.production(project_id)

    def studio(self) -> dict:
        """The right-hand awareness column and schedules when no project is selected."""
        app = self.app
        artifacts = [a for a in app.ledger.list_project("")]
        # Work on projects the Collective does not work on is shown in LAB; the studio stays about its own projects.
        lab = frozenset(p.id for p in app.projects.list() if COLLECTIVE not in app.projects.systems(p.id))
        return {
            "active": [r for r in app.work.active(None) if r.get("project_id") not in lab],
            "needs_you": [i for i in app.work.attention_items(None) if i.get("project_id") not in lab],
            "recent": app.work.recent(None, exclude=lab),
            "schedules": app.schedules.list(),
            "files": [self._file_card(a) for a in artifacts],
        }

    def _anchors(self, project_id: str):
        seen, out = set(), []
        for artifact in self.app.ledger.marked(project_id, MARK_PRIME) + self.app.ledger.marked(project_id, MARK_REFERENCE):
            if artifact.id not in seen:
                seen.add(artifact.id)
                out.append(artifact)
        return out

    def _project_direction(self, project_id: str) -> dict:
        """The approved creative direction as the Workshop shows it (settled constellation, palette, constraints)."""
        creative = self.app.projects.creative(project_id)
        if not creative:
            return {}
        return {"aesthetic": creative.get("aesthetic") or {}, "relationship": creative.get("relationship", ""),
                "constraints": list(creative.get("constraints") or []), "proposition": creative.get("proposition", ""),
                "brief": creative.get("brief", ""), "first_objective": creative.get("first_objective") or None,
                "production_approach": list(creative.get("production") or [])}

    def _project_references(self, project_id: str) -> list[dict]:
        readings = {str(r.get("artifact_id") or r.get("id")): r
                    for r in (self.app.projects.creative(project_id).get("references") or [])}
        cards = []
        for artifact in self._anchors(project_id):
            card = self._reference_card(artifact)
            reading = readings.get(artifact.id)
            if reading:
                card.update(_reading_fields(reading))
                card["prime"] = MARK_PRIME in self.app.ledger.marks(artifact.id)
            cards.append(card)
        cards.sort(key=lambda c: (not c.get("prime"), 0))
        return cards

    def _reference_card(self, artifact) -> dict:
        prov = self.app.ledger.provenance(artifact.id)
        marks = self.app.ledger.marks(artifact.id)
        extra = prov.extra or {}
        image = artifact.media_type.startswith("image/")
        return {
            "id": artifact.id, "title": artifact.title, "kind": artifact.kind,
            "medium": "image" if image else "document", "contribution": marks.get(MARK_PRIME) or marks.get(MARK_REFERENCE, ""),
            "source": extra.get("source") or "", "source_url": extra.get("url") or "", "creator": extra.get("creator", ""),
            "licence": extra.get("licence", ""), "file_id": artifact.id if image else "",
            "kept": MARK_PRIME in marks, "prime": MARK_PRIME in marks,
            "description": "", "provenance": {"original_page_unresolved": not extra.get("url")},
        }

    def projects(self) -> list[dict]:
        # Every project the Collective works on, including ones also worked in LAB (one project, two systems).
        return [self.snapshot(project) for project in self.app.projects.in_system(COLLECTIVE)]

    def session_messages(self, session_id: str) -> list[dict]:
        conversation = self._conversation_for_session(session_id)
        if conversation is None:
            return []
        # A member who answered (in LAB or here) is named; the Collective shows the same conversation as LAB does.
        return [{"role": m.role, "content": m.content, **({"author": m.author} if m.author else {})}
                for m in self.conversations.messages(conversation.id)]

    def session_view(self, session_id: str) -> dict:
        conversation = self._conversation_for_session(session_id)
        messages = self.session_messages(session_id)
        proposal = None
        needs_you = []
        state = {"working": False, "activity": "", "work_id": ""}
        crystallizing = None
        if conversation is not None:
            current = self.proposals.awaiting_for(conversation.id)
            if current is not None and current.status in VISIBLE:
                proposal = self.enrich_proposal(current.as_product(session_id), conversation.project_id)
                needs_you = [current.attention()]
            state = self.conversation_state(conversation.id)
            crystallizing = self.crystallizer.card(self.crystallizer.active_run(conversation.id))
        concept = None
        if conversation is not None and conversation.project_id.startswith("prj_"):
            concept = self.enrich_concept(self.concepting.card(conversation.project_id))
            presenting = self.app.concepts.awaiting_reaction(conversation.project_id)
            if presenting is not None and not any(i.get("kind") == "concept" for i in needs_you):
                needs_you = needs_you + [presenting.attention()]
        return {"proposal": proposal, "messages": messages, "needs_you": needs_you, "crystallizing": crystallizing,
                "concept": concept, **state}

    def drafts(self) -> list[dict]:
        seen = set()
        out = []
        for proposal in self.proposals.list_awaiting():
            seen.add(proposal.conversation_id)
            out.append({
                "session": proposal.session_id, "id": proposal.id, "name": proposal.title,
                "objective": proposal.summary, "references": len((proposal.creative or {}).get("references") or []),
                "updated": proposal.updated_at, "turns": 0, "unproposed": False,
            })
        for conversation in self._unbound_conversations():
            if conversation.id in seen:
                continue
            messages = self.conversations.messages(conversation.id)
            if not messages:
                continue
            title = next((m.content for m in messages if m.role == "user"), "Untitled idea")
            out.append({
                "session": conversation.project_id, "id": "", "name": title[:80],
                "objective": "", "references": 0, "updated": conversation.updated_at,
                "turns": len(messages), "unproposed": True,
            })
        return out

    def open_conversation(self, *, project_id: str, member_id: str) -> dict:
        member = self.app.members.get(member_id)
        project = self.app.projects.get(project_id)
        last = _latest_execution(self.app, project.id, member.id)
        existing = self.conversations.for_member(project.id, member.id)
        conversation = self.conversations.open(
            project_id=project.id, member_id=member.id,
            execution_id=(existing.execution_id if existing else (last.id if last else "")),
        )
        return {
            "conversation_id": conversation.id,
            "session_id": f"{project.id}-{member.id}",
            "agent_id": member.id,
            "status": "ready",
            "member_name": member.name,
        }

    def _practice_moment(self, artifact, evidence, note: str = "") -> None:
        """Chris accepted a piece of work: the production method behind it (the prompt, the operation, the craft's
        steps) is offered to Practice Memory, which decides whether it is a reusable way of working."""
        try:
            prov = self.app.ledger.provenance(artifact.id)
        except LookupError:
            return
        extra = prov.extra or {}
        production = {k: extra[k] for k in ("production", "operation", "operation_label", "workflow", "prompt",
                                             "engine", "model", "settings", "recipe", "action", "sheet") if extra.get(k)}
        if artifact.execution_id:
            self.app.brain.practices.outcome(artifact.execution_id, success=True)
        messages = []
        if artifact.execution_id:
            try:
                record = self.app.executions.get(artifact.execution_id)
                if record.conversation_id:
                    messages = [m.content for m in self.app.conversations.messages(record.conversation_id)][-4:]
            except LookupError:
                pass
        self.app.brain.practices.consider({
            "project_id": artifact.project_id, "source": "acceptance", "task": prov.contract.purpose or artifact.title,
            "outcome": f"Chris accepted “{artifact.title}”" + (f": {note}" if note else ""),
            "detail": "\n---\n".join(messages)[-6000:], "production": production or None,
            "evidence": [{"kind": "review", "ref": evidence.id, "passed": True, "note": evidence.verdict}],
            "materials": [artifact.id],
            "provenance": {"execution_id": artifact.execution_id, "artifact_id": artifact.id}})

    def say(self, project_id: str, text: str, *, file_ids=()) -> dict:
        """Chris speaks to a Collective project (from any client): project materials attached to the words are
        handed to whoever answers, exactly as in LAB."""
        from ..identity import VERDELL_ID
        from ..work import WorkService
        ids = []
        for fid in file_ids or []:
            try:
                if self.app.ledger.get(fid).project_id == project_id:
                    ids.append(fid)
            except LookupError:
                continue
        conversation = self.app.conversations.open(project_id=project_id, member_id=VERDELL_ID)
        self.app.brain.practices.hear(project_id, text, conversation_id=conversation.id)
        if ids:
            # Whoever answers is handed them (named in its prompt); the words stay Chris's own.
            self.app.materials.attach(project_id, ids, conversation_id=conversation.id)
        started = time.time()
        reply = self.converse_verdell(session_id=project_id, text=text, project_id=project_id,
                                      author=Author("human", "chris"), role="conversation",
                                      timeout=WorkService.QUICK_WAIT)
        if ids:
            said = next((m for m in reversed(self.app.conversations.messages(conversation.id))
                         if m.role == "user" and m.created_at >= started - 1), None)
            if said is not None:
                self.app.materials.attach(project_id, ids, conversation_id=conversation.id, message_id=said.id,
                                          pending=False)
        return reply

    def converse_verdell(self, *, session_id: str, text: str, author: Author, project_id: str = "",
                         timeout: float = 180, max_iterations: int = 8, role: str = "conversation") -> dict:
        """Talk to Verdell. A project enriches context; it is never required to speak.

        ``timeout`` is how long this call waits for the reply. If the turn is still working (research, commands,
        tools), the call returns ``pending`` and the reply lands in the conversation when Hermes finishes.
        """
        project = self.app.projects.get(project_id) if project_id else None
        scope_key = project_id or session_id
        if project is not None:
            from ..steering.voice import focus_reply
            said = focus_reply(self.app, project.id, text)
            if said is None:
                from ..unattended import words as unattended_words
                library = unattended_words(self.app, project.id, text) or \
                    self.app.brain.practices.library.words(project.id, text)
                if library is not None:
                    # "Make this a general technique", "keep this here", "do we know how to…": from records.
                    conversation = self.conversations.open(project_id=project.id, member_id=VERDELL_ID)
                    self.conversations.add_message(conversation.id, "user", " ".join(text.split()))
                    self.conversations.add_message(conversation.id, "assistant", library["reply"])
                    said = library["reply"]
            if said is not None:
                # Objective words, or "what next?" in attention mode: from the project's state, no model call.
                return {"reply": said, "member_name": VERDELL_NAME, "artifacts": [], "pending": False,
                        "project_id": project.id}
            shaped = self.concepting.on_message(project=project, text=text)
            if shaped is not None:
                shaped.setdefault("artifacts", [])
                shaped.setdefault("pending", False)
                if shaped.get("concept"):
                    shaped["concept"] = self.enrich_concept(shaped["concept"])
                return shaped
        self.app.route_resolver.resolve(None, project.id if project else "", role=role)
        if project is None:
            conversation = self.conversations.open(project_id=scope_key, member_id=VERDELL_ID)
            if not self.conversation_state(conversation.id)["working"]:
                shaped = self.crystallizer.front_door(conversation=conversation, session_id=session_id, text=text)
                if shaped is not None:
                    shaped.setdefault("artifacts", [])
                    shaped.setdefault("pending", False)
                    if shaped.get("project_id"):
                        return shaped
                    current = self.proposals.awaiting_for(conversation.id)
                    if current is not None and "proposal" not in shaped:
                        shaped["proposal"] = self.enrich_proposal(current.as_product(session_id), conversation.project_id)
                    return shaped
        result = self.app.work.converse(scope_key=scope_key, member_id=VERDELL_ID, text=text, author=str(author),
                                        project_id=project.id if project else "", wait=timeout)
        payload = {"reply": "" if result.get("pending") else result.get("reply", ""), "member_name": VERDELL_NAME,
                   "artifacts": [], "pending": bool(result.get("pending"))}
        if result.get("steered"):
            payload["steered"] = True
        conversation = self.conversations.get(result["conversation_id"])
        if not result.get("pending"):
            artifacts = self.app.ledger.list_execution(result.get("execution_id", ""))
            payload["artifacts"] = [self._file_card(a) for a in artifacts]
        if project is not None:
            payload["project_id"] = project.id
        else:
            proposal = self.proposals.awaiting_for(conversation.id)
            if proposal is not None and not result.get("pending"):
                payload["proposal"] = self.enrich_proposal(proposal.as_product(session_id), conversation.project_id)
        return payload

    def after_verdell_turn(self, conversation_id: str) -> None:
        """After a front-door reply. Seeds are read before the turn (``Crystallizer.front_door``) with the whole
        conversation, so an idea that took several turns to form is caught on the next message; nothing to do here."""
        return None

    def converse(self, *, project_id: str, member_id: str, text: str, author: Author,
                 timeout: float = 180, max_iterations: int = 8, role: str = "") -> dict:
        member = self.app.members.get(member_id)
        project = self.app.projects.get(project_id)
        result = self.app.work.converse(scope_key=project.id, member_id=member.id, text=text, author=str(author),
                                        project_id=project.id, wait=timeout)
        artifacts = []
        if not result.get("pending"):
            artifacts = [self._file_card(a) for a in self.app.ledger.list_execution(result.get("execution_id", ""))]
        return {
            "reply": "" if result.get("pending") else result.get("reply", ""),
            "pending": bool(result.get("pending")),
            "project_id": project.id,
            "member_name": member.name,
            "artifacts": artifacts,
            "conversation_id": result.get("conversation_id", ""),
        }

    def conversation_state(self, conversation_id: str) -> dict:
        conversation = self.conversations.get(conversation_id)
        record = None
        if conversation.execution_id:
            try:
                record = self.app.executions.get(conversation.execution_id)
            except LookupError:
                record = None
        working = bool(record and record.state is ExecutionState.RUNNING)
        return {"working": working, "activity": (record.activity if working and record else ""),
                "work_id": record.id if working and record else ""}

    def artifact_bytes(self, project_id: str, artifact_id: str) -> tuple[bytes, str, str]:
        artifact = self.app.ledger.get(artifact_id)
        if artifact.project_id != project_id:
            raise LookupError(artifact_id)
        return self.app.ledger.bytes_of(artifact.id), artifact.media_type, artifact.title

    def agent_summaries(self) -> list[dict]:
        return [self.app.product_settings.agent_summary(m) for m in self.app.members.list()]

    def approve_proposal(self, *, session_id: str, proposal_id: str) -> dict:
        result = self.crystallizer.approve(session_id=session_id, proposal_id=proposal_id)
        if result.get("concept"):
            result["concept"] = self.enrich_concept(result["concept"])
        return result

    def current_objective(self, project_id: str) -> dict:
        project = self.app.projects.get(project_id)
        current = self.app.workbench.current_objective(project.id)
        return {
            "project_id": project.id,
            "objective": current.as_product() if current is not None else None,
            "planning": {"status": self.app.workbench.planning_status(project.id)},
        }

    def set_member_craft(self, member_id: str, *, specialist_id: str, project_id: str = "") -> dict:
        """Back a member with a craft ("" releases the backing) for one project, or everywhere."""
        self.app.members.get(member_id)
        if project_id:
            self.app.projects.get(project_id)
        routed = []
        if specialist_id:
            self.app.crafts.back(member_id, specialist_id, project_id=project_id)
            if project_id:
                # Work another craft was waiting for a specialist to exist now has someone to go to.
                routed = self.app.gameplay.route_pending(project_id, specialist_id)
        else:
            self.app.crafts.release(member_id, project_id=project_id)
        return {"member_id": member_id, "project_id": project_id, "routed": routed,
                "crafts": self.app.crafts.crafts_for(member_id, project_id)}

    def workbench(self, project_id: str) -> dict:
        snapshot = self.snapshot(self.app.projects.get(project_id))
        return {
            "project_id": snapshot["id"],
            "objective": snapshot["current_objective"],
            "workbench": snapshot["workbench"],
            "planning": snapshot["planning"],
        }

    def plan_objective(self, project_id: str) -> dict:
        project = self.app.projects.get(project_id)
        if not self.app.concepts.production_eligible(project.id):
            return {**self.workbench(project.id), "concept": self.enrich_concept(self.concepting.card(project.id))}
        current = self.app.workbench.current_objective(project.id)
        if current is None:
            proposal = self.proposals.latest_for_project(project.id)
            conversation = self.conversations.for_member(project.id, VERDELL_ID)
            try:
                self.planner.plan_project(
                    project=project, proposal=proposal, conversation=conversation,
                    source="explicit_plan")
            except Exception as exc:
                self.app.workbench.record_failure(project.id, str(exc), source="explicit_plan")
        return self.workbench(project.id)

    def decide_concept(self, project_id: str, *, action: str, direction: str = "", retain: str = "",
                       candidate_ids: list[str] | None = None, labels: list[str] | None = None) -> dict:
        self.app.projects.get(project_id)
        result = self.concepting.decide(
            project_id, action=action, direction=direction, retain=retain,
            candidate_ids=candidate_ids, labels=labels)
        if result.get("concept"):
            result["concept"] = self.enrich_concept(result["concept"])
        return result

    def enrich_concept(self, card: dict | None) -> dict | None:
        if not card:
            return None
        by_id = {}
        for group in ("candidates", "accepted", "history"):
            enriched = []
            for item in card.get(group) or []:
                row = dict(item)
                artifact_id = row.get("artifact_id") or ""
                if artifact_id:
                    try:
                        artifact = self.app.ledger.get(artifact_id)
                        row["file"] = self._file_card(artifact)
                        by_id[artifact_id] = row["file"]
                        extra = self.app.ledger.provenance(artifact_id).extra or {}
                        if extra.get("producer"):
                            row["producer"] = extra.get("producer")
                        if extra.get("capability"):
                            row["capability"] = extra.get("capability")
                        if extra.get("fidelity"):
                            row["fidelity"] = extra.get("fidelity")
                        if extra.get("fidelity_drop"):
                            row["fidelity_drop"] = True
                        if extra.get("fidelity_note"):
                            row["fidelity_note"] = extra.get("fidelity_note")
                        if extra.get("craft"):
                            row["craft"] = extra.get("craft")
                    except LookupError:
                        pass
                enriched.append(row)
            card[group] = enriched
        return card

    def _piece_card(self, piece, members, pieces_by_id) -> dict:
        owner = members.get(piece.owner_id)
        depends_on = []
        for dep_id in piece.dependency_ids:
            dep = pieces_by_id.get(dep_id)
            if dep is not None:
                depends_on.append({"id": dep.id, "title": dep.title, "status": dep.status})
        activity, running, file_ids = "", False, []
        if piece.execution_id:
            try:
                record = self.app.executions.get(piece.execution_id)
                running = record.state is ExecutionState.RUNNING
                activity = record.activity if running else ""
                file_ids = [a.id for a in self.app.ledger.list_execution(record.id)]
            except LookupError:
                pass
        # Queued work can start; stopped work (or work waiting on a setting Chris has since fixed) can try again.
        ready = piece.status in ("queued", "blocked", "needs_user") and all(
            pieces_by_id.get(d) is None or pieces_by_id[d].status == "complete" for d in piece.dependency_ids)
        return {
            "id": piece.id,
            "title": piece.title,
            "description": piece.description,
            "status": "active" if running else piece.status,
            "summary": public_text(piece.result) if piece.result else piece.artifact_expectation,
            "result": public_text(piece.result),
            "activity": activity,
            "collaborators": [piece.owner_id] if piece.owner_id else [],
            "file_ids": file_ids,
            "owner_id": piece.owner_id,
            "owner": owner.name if owner else "",
            "artifact_expectation": piece.artifact_expectation,
            "depends_on": depends_on,
            "sort_order": piece.sort_order,
            "can_run": ready and not running,
            "work_id": piece.execution_id if running else "",
        }

    def reroll_proposal(self, *, session_id: str, proposal_id: str, direction: str = "") -> dict:
        return self.crystallizer.reroll(session_id=session_id, proposal_id=proposal_id, direction=direction)

    def cancel_crystallization(self, *, session_id: str) -> dict:
        return self.crystallizer.cancel(session_id=session_id)

    def defer_proposal(self, *, session_id: str, proposal_id: str) -> dict:
        return self.crystallizer.defer(session_id=session_id, proposal_id=proposal_id)

    def _member_card(self, member: CollectiveMember, busy: dict) -> dict:
        row = busy.get(member.name)
        running = row is not None
        identity = member.identity
        return {
            "id": member.id,
            "name": member.name,
            "role": member.role,
            "specialty": identity.get(IdentityKind.AESTHETIC, ""),
            "personality": identity.get(IdentityKind.TEMPERAMENT, ""),
            "reason": identity.get(IdentityKind.PHILOSOPHY, ""),
            "philosophy": identity.get(IdentityKind.PHILOSOPHY, ""),
            "voice": identity.get(IdentityKind.VOICE, ""),
            "activity": (row.get("activity") or row.get("title") or "Working") if running else "Idle",
            "status": "active" if running else "idle",
        }

    def _agent_summary(self, member: CollectiveMember) -> dict:
        identity = member.identity
        return {
            "id": member.id,
            "name": member.name,
            "description": member.role,
            "enabled": True,
            "reasoning_route": "",
            "model": "",
            "provider": None,
            "philosophy": identity.get(IdentityKind.PHILOSOPHY, ""),
            "directives": identity.get(IdentityKind.DIRECTIVES, ""),
            "capabilities": sorted(c.value for c in member.tool_policy.capabilities),
            "created_at": member.created_at,
            "updated_at": member.created_at,
        }

    def _file_card(self, artifact) -> dict:
        media = artifact.media_type
        kind = ("image" if media.startswith("image/") else "video" if media.startswith("video/")
                else "audio" if media.startswith("audio/") else "doc")
        uploaded = artifact.created_by_member_id.startswith("human:")
        lineage = self._lineage(artifact)
        return {
            "id": artifact.id,
            "name": artifact.title,
            "kind": kind,
            "source": "user_upload" if uploaded else ("found" if artifact.kind == "reference" else "made"),
            "mime_type": media,
            "has_bytes": True,
            "status": artifact.status.value,
            "made_by": "" if uploaded else self.app.work.name_of(artifact.created_by_member_id),
            "artifact_kind": artifact.kind,
            "created_at": artifact.created_at,
            "size": artifact.size_bytes,
            **self._material_fields(artifact),
            **lineage,
        }

    def _material_fields(self, artifact) -> dict:
        """What the project's material layer knows about a file: what it is for, where it stands, who made it."""
        if not (artifact.project_id or "").startswith("prj_"):
            return {}
        try:
            card = self.app.materials.card(artifact.id)
        except Exception:
            return {}
        return {"material": {k: card[k] for k in ("role", "state", "family", "system", "note", "urls")}}

    def _latest_take(self, artifact) -> bool:
        """Of several takes of one piece of work, the latest is the deliverable (an accepted one is marked anyway)."""
        family = self.app.work._version_family(artifact.id)
        return len(family) <= 1 or family[-1].id == artifact.id

    def _lineage(self, artifact) -> dict:
        """How a made thing came to be, for the file card: which version it is and what produced it."""
        work = self.app.work
        try:
            extra = self.app.ledger.provenance(artifact.id).extra or {}
        except LookupError:
            extra = {}
        relations = self.app.ledger.relations(artifact.id)
        companion_of = next((r["to_artifact_id"] for r in relations if r["kind"] == "companion_of"
                             and r["from_artifact_id"] == artifact.id), "")
        sources = [r["to_artifact_id"] for r in relations if r["kind"] in ("derived_from", "variant_of")
                   and r["from_artifact_id"] == artifact.id]
        return {"version": work.version_label(artifact.id), "companion_of": companion_of, "sources": sources,
                "made_with": "",
                "directed_by": work.name_of(extra["directed_by"]) if extra.get("directed_by") else ""}

    def upload(self, project_id: str, *, name: str, data: bytes, media_type: str, author: str = "human:chris") -> dict:
        """A file Chris brings. Recorded as a Verdell artifact with his authorship; never a runtime output."""
        from ..artifacts.capture import media_type_for
        project_id = project_id if project_id.startswith("prj_") else project_id
        if project_id.startswith("prj_"):
            self.app.projects.get(project_id)
        if not data:
            raise ValueError("the file is empty")
        if len(data) > 25_000_000:
            raise ValueError("files over 25 MB are not accepted")
        media = media_type if media_type and media_type != "application/octet-stream" else media_type_for(name, "document")
        kind = "image" if media.startswith("image/") else "video" if media.startswith("video/") else \
            "audio" if media.startswith("audio/") else "document"
        if project_id.startswith("prj_"):
            # A project's file is a project material: one record, whichever system it was brought into.
            card = self.app.materials.add(project_id, data=data, name=name or "upload", declared_type=media_type,
                                          by=author, system=COLLECTIVE)
            return self._file_card(self.app.ledger.get(card["id"]))
        artifact = self.app.ledger.record(
            data=data, kind=kind, title=name[:200] or "upload", media_type=media,
            provenance={"project_id": project_id, "member_id": author, "execution_id": "", "hermes_session_id": "",
                        "segment_seq": 0, "route": {}, "executed_tool": "upload",
                        "contract": ArtifactContract(purpose="brought by Chris"), "extra": {"uploaded_by": author}})
        return self._file_card(artifact)

    # ── references Chris brings before a project exists ──────────────────────
    def contribute_reference(self, session_id: str, *, name: str, data: bytes, media_type: str, note: str = "") -> dict:
        conversation = self._conversation_for_session(session_id)
        scope = conversation.project_id if conversation is not None else session_id
        card = self.upload(scope, name=name, data=data, media_type=media_type)
        self.app.ledger.mark(card["id"], MARK_PRIME, note=note or "Your own reference")
        current = self.proposals.awaiting_for(conversation.id) if conversation is not None else None
        if current is not None:
            creative = dict(current.creative or {})
            references = list(creative.get("references") or [])
            references.append({
                "id": card["id"], "artifact_id": card["id"], "origin": "user", "kept": True, "prime": False,
                "title": name[:160] or "Your reference", "medium": "image" if media_type.startswith("image/") else "file",
                "source": "Provided by you", "source_url": "", "contribution": note or "Your own reference",
                "grounding": "You supplied this file; nothing about it is retrieved.", "interpretation": "",
                "hypothesis": note, "role": "anchor"})
            creative["references"] = references
            self.proposals.update_creative(current.id, creative)
            self.crystallizer.recohere(current.id)
        return {"proposal": self.proposal_card(session_id)}

    def reference_action(self, session_id: str, artifact_id: str, action: str) -> dict:
        from ..review import Decision
        artifact = self.app.ledger.get(artifact_id)
        conversation = self._conversation_for_session(session_id)
        scope = conversation.project_id if conversation is not None else session_id
        if artifact.project_id != scope:
            raise LookupError(artifact_id)
        if action not in {"keep", "release", "remove"}:
            raise ValueError(f"unknown reference action {action!r}")
        current = self.proposals.awaiting_for(conversation.id) if conversation is not None else None
        creative = dict(current.creative or {}) if current is not None else {}
        references = list(creative.get("references") or [])
        in_creative = any((r.get("artifact_id") or r.get("id")) == artifact.id for r in references)
        if in_creative:
            # Keep pins a reference across rerolls; it is Chris's judgement, separate from Verdell's Prime choice.
            if action in {"keep", "release"}:
                for ref in references:
                    if (ref.get("artifact_id") or ref.get("id")) == artifact.id:
                        ref["kept"] = action == "keep"
                creative["references"] = references
                self.proposals.update_creative(current.id, creative)
            else:
                removed = [r for r in references if (r.get("artifact_id") or r.get("id")) == artifact.id]
                creative["references"] = [r for r in references if r not in removed]
                creative["rejected_titles"] = list(creative.get("rejected_titles") or []) + [r.get("title", "")
                                                                                          for r in removed]
                self.proposals.update_creative(current.id, creative)
                self.app.review.decide(artifact_id=artifact.id, decision=Decision.REJECT,
                                       reviewer=Author("human", "chris"), rationale="removed from the draft")
                self.crystallizer.recohere(current.id)
        elif action == "keep":
            self.app.ledger.mark(artifact.id, MARK_PRIME, note="Kept by Chris")
        elif action == "release":
            self.app.ledger.unmark(artifact.id, MARK_PRIME)
            self.app.ledger.mark(artifact.id, MARK_REFERENCE, note="Released by Chris")
        else:
            self.app.review.decide(artifact_id=artifact.id, decision=Decision.REJECT,
                                   reviewer=Author("human", "chris"), rationale="removed from the draft")
        return {"proposal": self.proposal_card(session_id)}

    def proposal_card(self, session_id: str) -> dict | None:
        conversation = self._conversation_for_session(session_id)
        if conversation is None:
            return None
        proposal = self.proposals.awaiting_for(conversation.id)
        if proposal is None:
            return None
        return self.enrich_proposal(proposal.as_product(session_id), conversation.project_id)

    def enrich_proposal(self, card: dict, scope: str) -> dict:
        """The proposal card with its references: the crystallization record first (Verdell's reading of each), then
        anything Chris or Verdell marked in this idea that the record does not already hold."""
        references = []
        session = card.get("session") or scope
        seen: set[str] = set()
        proposal = None
        try:
            proposal = self.proposals.get(card["id"]) if card.get("id") else None
        except LookupError:
            proposal = None
        for reading in (proposal.creative or {}).get("references") or [] if proposal is not None else []:
            artifact_id = str(reading.get("artifact_id") or reading.get("id"))
            try:
                artifact = self.app.ledger.get(artifact_id)
            except LookupError:
                continue
            if artifact.status is ArtifactStatus.REJECTED:
                continue
            seen.add(artifact_id)
            url = f"/api/v1/product/references/{session}/{artifact_id}/content"
            image = artifact.media_type.startswith("image/")
            references.append({
                "id": artifact_id, "origin": reading.get("origin") or "discovered", "kept": bool(reading.get("kept")),
                "medium": "image" if image else "document", "title": reading.get("title") or artifact.title,
                "creator": "", "date": "", "domain": reading.get("source_label", ""), "culture": "",
                "description": reading.get("visual", ""), "licence": "", "source": reading.get("source", ""),
                "source_url": reading.get("source_url", ""), "image_url": url if image else "",
                "thumbnail_url": url if image else "", "file_id": artifact_id,
                "provenance": {"original_page_unresolved": bool(reading.get("original_page_unresolved")),
                               "query": reading.get("query", ""), "result_number": reading.get("result_number")},
                **_reading_fields(reading),
            })
        for artifact in self.app.ledger.list_project(scope):
            if artifact.id in seen:
                continue
            if artifact.status is ArtifactStatus.REJECTED:
                continue
            marks = self.app.ledger.marks(artifact.id)
            if not ({MARK_PRIME, MARK_REFERENCE} & set(marks)):
                continue
            image = artifact.media_type.startswith("image/")
            url = f"/api/v1/product/references/{card.get('session') or scope}/{artifact.id}/content"
            references.append({
                "id": artifact.id, "origin": "user" if artifact.created_by_member_id.startswith("human:") else "discovered",
                "kept": MARK_PRIME in marks, "medium": "image" if image else "document", "title": artifact.title,
                "creator": "", "date": "", "domain": "", "culture": "", "description": "", "licence": "",
                "source": "Provided by you" if artifact.created_by_member_id.startswith("human:") else "Found by Verdell",
                "source_url": "", "image_url": url if image else "", "thumbnail_url": url if image else "",
                "contribution": marks.get(MARK_PRIME) or marks.get(MARK_REFERENCE) or "", "role": "anchor",
            })
        references.sort(key=lambda r: (not r.get("prime"), not r.get("kept")))
        if references:
            card["artifacts"] = references
        return card

    def reference_bytes(self, session_id: str, artifact_id: str) -> tuple[bytes, str, str]:
        conversation = self._conversation_for_session(session_id)
        scope = conversation.project_id if conversation is not None else session_id
        artifact = self.app.ledger.get(artifact_id)
        if artifact.project_id not in (scope, session_id):
            raise LookupError(artifact_id)
        return self.app.ledger.bytes_of(artifact.id), artifact.media_type, artifact.title

    def respond_attention(self, item_id: str, response: str) -> dict:
        if item_id.startswith("prp_"):
            raise LookupError(item_id)
        from ..presence import mark
        try:
            mark(self.app, self.app.attention.get(item_id).project_id)
        except Exception:
            pass
        if item_id.startswith("cph_"):
            phase = self.app.concepts.get(item_id)
            result = self.concepting.decide(phase.project_id, action=response.split()[0].lower(),
                                            direction=response.partition(" ")[2].strip() or response)
            if result.get("concept"):
                result["concept"] = self.enrich_concept(result["concept"])
            return result
        return self.app.work.respond(item_id, response, "human:chris")

    def review_artifact(self, artifact_id: str, decision: str, note: str = "") -> dict:
        artifact = self.app.ledger.get(artifact_id)
        result = self.app.work.review_artifact(artifact.project_id, artifact.id, decision, note, "human:chris")
        if (artifact.project_id or "").startswith("prj_") and getattr(self.app, "evidence", None) is not None:
            # Chris looking at a piece of work and judging it is evidence the whole project keeps.
            verdict = {"accept": "Accepted by Chris", "revise": "Chris asked for a revision",
                       "reject": "Rejected by Chris"}.get(decision, decision)
            recorded = self.app.evidence.record(project_id=artifact.project_id, system=COLLECTIVE, kind=REVIEW,
                                                title=artifact.title, verdict=verdict + (f": {note}" if note else ""),
                                                passed={"accept": True, "reject": False}.get(decision),
                                                artifact_ids=[artifact.id], source=artifact.id)
            if decision == "accept":
                self._practice_moment(artifact, recorded, note)
        return result

    def _session_context(self, project_id: str, conversation_id: str, since: float) -> str:
        """What only the Collective knows about a session: what was made, and what became Canon."""
        lines = [f"- {o.title}" + (f": {' '.join(o.summary.split())[:200]}" if o.summary else "")
                 for o in self.app.attention.outcomes(project_id, limit=40) if o.created_at >= since]
        canon = [f"- Canon recorded: {e.title}" for e in self.app.canon.list(project_id) if e.created_at >= since]
        if not lines and not canon:
            return ""
        return "What the session made or settled in the Collective:\n" + "\n".join(list(reversed(lines))[:15] + canon)

    def mark_artifact(self, artifact_id: str, mark: str, on: bool = True, note: str = "") -> dict:
        artifact = self.app.ledger.get(artifact_id)
        if on:
            self.app.ledger.mark(artifact.id, mark, note=note)
        else:
            self.app.ledger.unmark(artifact.id, mark)
        return {"id": artifact.id, "marks": sorted(self.app.ledger.marks(artifact.id))}

    def make_canon(self, project_id: str, *, title: str, content: str, category: str = "Other",
                   source_artifact_id: str = "") -> dict:
        self.app.projects.get(project_id)
        if source_artifact_id and not content:
            data = self.app.ledger.bytes_of(source_artifact_id)
            content = data[:4000].decode("utf-8", errors="replace")
        entry = self.app.canon.add(project_id=project_id, title=title, content=content, category=category,
                                   source_artifact_id=source_artifact_id, decided_by="human:chris")
        self.app.attention.record_outcome(kind="canon", title=f"Canon: {entry.title}", summary=entry.content[:400],
                                          project_id=project_id)
        return entry.as_product()

    def _project_attention(self, project_id: str) -> list[dict]:
        items = []
        presenting = self.app.concepts.awaiting_reaction(project_id)
        if presenting is not None:
            items.append(presenting.attention())
        conversation = self.conversations.for_member(project_id, VERDELL_ID)
        if conversation is None:
            return items
        current = self.proposals.awaiting_for(conversation.id)
        if current is None:
            return items
        return items + [current.attention()]

    def _unbound_conversations(self):
        # A finished LAB session is archived under its own scope; it is not an idea waiting in the Collective.
        return [c for c in self.conversations.unbound_verdell(VERDELL_ID)
                if not c.project_id.startswith(("lab-archive:", "archive:"))]

    def _conversation_for_session(self, session_id: str):
        project_id, member_id = _parse_session(session_id)
        if project_id and member_id:
            return self.conversations.for_member(project_id, member_id)
        verdell = self.conversations.for_member(session_id, VERDELL_ID)
        if verdell is not None:
            return verdell
        try:
            return self.conversations.get(session_id)
        except LookupError:
            return None


def _latest_execution(app, project_id: str, member_id: str):
    """The member's latest conversational execution in a project (legacy objective runs count; work does not)."""
    records = [e for e in app.executions.list_project(project_id)
               if e.member_id == member_id and e.kind in ("member_chat", "conversation", "objective")]
    return records[-1] if records else None


def _collaboration_objective(app, project_id: str, member_id: str):
    assigned = [obj for obj in app.projects.list_objectives(project_id) if obj.assigned_member_id == member_id]
    if assigned:
        return assigned[-1]
    member = app.members.get(member_id)
    return app.projects.add_objective(
        project_id=project_id, title=f"Collaborate with {member.name}",
        description=f"Continue the project in conversation with {member.name}.",
        assigned_member_id=member.id, contract=CONVERSATION_CONTRACT,
    )


def _parse_session(session_id: str) -> tuple[str, str]:
    if "-mem_" in session_id:
        project_id, _, rest = session_id.partition("-mem_")
        return project_id, "mem_" + rest
    return "", ""


def _kind_label(kind: str) -> str:
    return {"svg_concept": "concept sheet", "design_note": "design note", "critique": "critique"}.get(kind, kind)


def _reading_fields(reading: dict) -> dict:
    """Verdell's judgement about one reference, as the card shows it. Kept apart from provenance."""
    return {"contribution": reading.get("contribution", ""), "grounding": reading.get("grounding", ""),
            "interpretation": reading.get("interpretation", ""), "hypothesis": reading.get("hypothesis", ""),
            "role": reading.get("role", "") or "anchor", "prime": bool(reading.get("prime")),
            "prime_reason": reading.get("prime_reason", ""), "seeking": reading.get("seeking", ""),
            "bridge": reading.get("bridge", "")}
