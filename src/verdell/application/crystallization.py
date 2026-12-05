"""Project crystallization: from Chris's creative seed to a proposal worth reacting to, and on to a project.

This is old Verdell's front-door brain (``echo_core/orchestration/product.py``: ``message``, ``propose``,
``constellation``, ``redirect_references``, ``approve``) on the new runtime. The judgement lives in
:mod:`verdell.creative.genesis`; the looking in :mod:`verdell.creative.research_browser`; this module decides *when*
to crystallize, runs the research in the background as a recorded run, keeps what it found, and turns an approved
proposal into a project that carries all of it.

The behavioural rule the Hermes migration lost: **when Chris gives a coherent creative seed, Verdell makes an informed
first proposal instead of interviewing him.** It answers at once with its read of the idea, then goes away and
thinks: reads the constraints, researches on the open web where useful, searches Google Images, looks at the grids,
assembles a reference constellation, synthesizes a direction and palette, names Prime Artifacts, proposes a
Collective and a first objective. Chris can approve, reroll, reroll with direction, or keep talking.

Every model call is a Verdell execution on the runner (Hermes). Nothing here starts a second scheduler or runtime.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..artifacts.ledger import MARK_PRIME, MARK_REFERENCE
from ..artifacts.models import ArtifactContract
from ..collective import Capability, IdentityKind, MemberNotFound, ToolPolicy
from ..creative.genesis import (
    DEFAULT_STRANGENESS, Genesis, ModelBusy, Probe, ReferenceDirection, StructuredCallFailed,
    describe_direction, prune_grids, strangeness_hint,
)
from ..creative.research_browser import ResearchBrowser, ResearchCancelled, ResearchUnavailable, crop, reap_orphans
from ..identity import VERDELL_ID, VERDELL_NAME
from ..projects import AestheticDirection
from .planning import Planner, executive_role
from .proposals import (
    APPROVED, AWAITING, CANCELLED, DEFERRED, DRAFT, FAILED, INTERRUPTED, READY, REROLLED, RUNNING, ProposalInvalid,
    ProposedMember, extract_json_object, parse_proposal_update,
)

log = logging.getLogger("verdell.crystallization")

INHERITED_POLICY = ToolPolicy("collective-inherit", frozenset())
#: Crystallization's web research may search and read the web, and nothing else.
RESEARCH_POLICY = ToolPolicy("verdell-research", frozenset({Capability.WEB_RESEARCH}))

REFINE_MARKER = "PROJECT PROPOSAL REFINE"
#: How many Google Images searches one crystallization makes. Modest and human-like, as old Verdell was.
SEARCHES = 4
PICKS_PER_GRID = 3
MAX_REFERENCES = 9
#: A whole research run (measured at a few minutes); past this it is stopped and the browser cleaned up.
RUN_DEADLINE = 20 * 60

_APPROVE = re.compile(r"^\s*(approve[d]?|yes|yes please|go ahead|let'?s (do|go with) it|let'?s go|do it|"
                      r"make it (a project|so)|ship it|looks good,? (approve|go))\s*[.!]*\s*$", re.I)
_REROLL = re.compile(r"^\s*re-?roll(\s+it)?\s*[.!]*\s*$", re.I)
_REROLL_WITH = re.compile(r"^\s*re-?roll(\s+it)?\s*(with|:|,|-)\s*(?P<direction>.+)$", re.I | re.S)
#: What a structured call returns when the provider refused it and the runtime was still waiting to retry.
_BUSY = re.compile(r"retrying API call after error|rate.?limit|HTTP 429|overloaded", re.I)
_SMALL_TALK = re.compile(r"^\s*(hi|hey|hello|thanks|thank you|ok|okay|cool|nice|good (morning|evening))\b[\s.!?]*$",
                         re.I)

REFINE_PROMPT = f"""You are Verdell updating an existing project proposal from Chris's latest message.

{REFINE_MARKER}

Chris is making a small edit to the proposal itself (title, a member, the first objective's wording). Apply only that
edit and return the full updated proposal. Do not invent a different idea. Do not name providers or models. 2–4 members.

Return ONLY JSON:
{{
  "changed": boolean,
  "proposal": null or {{
    "title": string,
    "summary": string,
    "direction": string,
    "members": [{{"name": string, "role": string, "personality": string, "rationale": string, "specialty": string,
                 "philosophy": string, "voice": string, "tension": string}}],
    "approach": [string]
  }}
}}
"""

CLASSIFY_MARKER = "PROPOSAL MESSAGE CLASSIFICATION"

CLASSIFY_PROMPT = CLASSIFY_MARKER + """

You are Verdell. Chris has {state} project proposal from you, and just wrote a new message.

The proposal: {title}
Proposition: {proposition}
Direction: {direction}
Collective: {collective}

Classify his message:
- approve: he accepts it — go ahead, make it a project.
- reroll: he wants a different take and gives no specific direction.
- direction: he is steering the creative direction, the references, the tone, the aesthetic, what to keep or change
  ("more 60s acid poster, less DMT geometry", "make it stranger", "keep the combat idea but change the visual
  language", "those references are too obvious", "less horror").
- edit: a small concrete edit to the proposal text itself (rename the project, rename or drop a member, reword the
  first objective) that needs no new research.
- resume: {resume_rule}
- chat: a question or conversation about the idea that does not ask for a new version.
{deferred_rule}
Return ONLY JSON: {{"kind": "approve|reroll|direction|edit|resume|chat", "reason": string}}"""


class _Run:
    def __init__(self, run_id: str) -> None:
        self.id = run_id
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None


class Crystallizer:
    def __init__(self, app, proposals, conversations) -> None:
        self.app = app
        self.proposals = proposals
        self.conversations = conversations
        self.planner = Planner(app, conversations)
        self._runs: dict[str, _Run] = {}
        self._lock = threading.Lock()
        #: True while a typed message (not a button) is being acted on: its action is not an independent human signal.
        self._text = threading.local()
        #: Tests replace these: a scripted Genesis, a stand-in research browser, and running jobs inline.
        self.genesis_factory = None
        self.browser_factory = None
        self.run_inline = False

    # ── where things live ────────────────────────────────────────────────────
    @property
    def research_root(self) -> Path:
        return self.app.data_dir / "research"

    def recover(self) -> None:
        """After a restart: research runs a dead process owned are interrupted, and their browsers are stopped."""
        try:
            reap_orphans(self.research_root / "browser")
        except Exception:
            log.exception("could not reap research browsers")
        for run in self.proposals.running_runs():
            if run["id"] in self._runs:
                continue
            self.proposals.update_run(run["id"], status=INTERRUPTED, stage="interrupted", finished_at=time.time(),
                                      error="Verdell restarted while this research was running.")
            try:
                self.conversations.add_message(
                    run["conversation_id"], "assistant",
                    "My research for this was interrupted when Verdell restarted. Nothing you said is lost — tell me "
                    "to pick it up again and I will.")
            except Exception:
                log.debug("could not note an interrupted run", exc_info=True)

    # ── the front door ───────────────────────────────────────────────────────
    def front_door(self, *, conversation, session_id: str, text: str) -> dict | None:
        """Before a no-project Verdell turn: shape a seed, or act on the open proposal. None = ordinary conversation."""
        if conversation.project_id.startswith("prj_"):
            return None
        if self.active_run(conversation.id) is not None:
            return None
        awaiting = self.proposals.awaiting_for(conversation.id)
        latest = self.proposals.latest_for(conversation.id)
        if awaiting is not None:
            return self._on_proposal(awaiting, conversation, session_id, text, deferred=False)
        if latest is not None and latest.status == DEFERRED:
            return self._on_proposal(latest, conversation, session_id, text, deferred=True)
        if latest is not None and latest.status == APPROVED:
            return None
        if _SMALL_TALK.match(text) or len(text.split()) < 4:
            return None
        messages = self.conversations.messages(conversation.id)
        transcript = _transcript(messages)
        last_run = self.proposals.latest_run(conversation.id)
        if last_run is not None and last_run["status"] in {INTERRUPTED, FAILED, CANCELLED} and latest is None:
            # An idea whose research stopped is still a seed: "pick it up again" means crystallize it now.
            transcript += ("\n\n(Studio note: Verdell's research and proposal for this idea stopped before it finished "
                           f"— {last_run['status']}. If Chris asks to continue, retry or pick it up, that is kind=seed "
                           "with the brief from the conversation above.)")
        try:
            reading = self._genesis(scope=conversation.id).read_seed(transcript, text)
        except Exception as exc:
            log.info("seed reading failed; ordinary conversation instead: %s", exc)
            return None
        if reading.kind != "seed":
            return None
        brief = reading.brief.strip() or text
        reply = reading.first_read.strip() or "There's a real project in that. Let me go and look for references."
        if reading.question.strip():
            reply += (f"\n\nOne thing that would change the direction: {reading.question.strip()} I'll go ahead with my "
                      "read in the meantime.")
        self.conversations.add_message(conversation.id, "user", text)
        self.conversations.add_message(conversation.id, "assistant", reply)
        run = self.start(conversation=conversation, session_id=session_id, mode="seed", brief=brief,
                         visual=reading.visual, web_focus=reading.web_research)
        return {"reply": reply, "member_name": VERDELL_NAME, "crystallizing": self.card(run), "artifacts": []}

    def _on_proposal(self, proposal, conversation, session_id: str, text: str, *, deferred: bool) -> dict | None:
        self._text.active = True
        try:
            return self._on_proposal_text(proposal, conversation, session_id, text, deferred=deferred)
        finally:
            self._text.active = False

    def _on_proposal_text(self, proposal, conversation, session_id: str, text: str, *, deferred: bool) -> dict | None:
        kind, direction = self._classify(proposal, text, deferred=deferred)
        if kind == "chat":
            return None
        self.conversations.add_message(conversation.id, "user", text)
        if kind == "resume":
            self.proposals.set_status(proposal.id, AWAITING)
            reply = f"Here's {proposal.title} again."
            self.conversations.add_message(conversation.id, "assistant", reply)
            return {"reply": reply, "member_name": VERDELL_NAME,
                    "proposal": self.app.product.enrich_proposal(proposal.as_product(session_id),
                                                                 conversation.project_id)}
        if kind == "approve":
            if deferred:
                self.proposals.set_status(proposal.id, AWAITING)
            return self.approve(session_id=session_id, proposal_id=proposal.id)
        if kind == "edit" and not deferred:
            updated = self._refine(proposal, self.conversations.messages(conversation.id))
            reply = "Done — I've updated the proposal."
            self.conversations.add_message(conversation.id, "assistant", reply)
            return {"reply": reply, "member_name": VERDELL_NAME, "proposal": updated}
        mode = "reroll" if kind == "reroll" else "direction"
        reply = _starting_reply(mode, direction or text)
        self.conversations.add_message(conversation.id, "assistant", reply)
        run = self.start(conversation=conversation, session_id=session_id, mode=mode, brief=proposal.brief,
                         direction="" if mode == "reroll" else (direction or text), parent=proposal)
        return {"reply": reply, "member_name": VERDELL_NAME, "crystallizing": self.card(run)}

    def _classify(self, proposal, text: str, *, deferred: bool) -> tuple[str, str]:
        if _APPROVE.match(text):
            return "approve", ""
        if _REROLL.match(text):
            return "reroll", ""
        match = _REROLL_WITH.match(text)
        if match:
            return "direction", match.group("direction").strip()
        creative = proposal.creative or {}
        proposition = creative.get("proposition") or proposal.summary
        collective = ", ".join(f"{m.name} ({m.role})" for m in proposal.members)
        kinds = {"approve": "is_approval", "reroll": "wants_reroll", "direction": "wants_direction",
                 "edit": "wants_edit", "chat": "is_chat"}
        if deferred:
            kinds["resume"] = "wants_resume"

        def generative() -> str:
            prompt = CLASSIFY_PROMPT.format(
                state="a deferred" if deferred else "an open", title=proposal.title, proposition=proposition,
                direction=proposal.direction, collective=collective,
                resume_rule="he asks to see the proposal again or to go back to it." if deferred else "not used here.",
                deferred_rule=("Chris chose to keep talking instead of deciding. Do not bring the proposal back or "
                               "start a new version unless he clearly asks, or he has changed the idea enough that a "
                               "revised proposal is plainly warranted (then: direction). Musing and questions are "
                               "chat.\n") if deferred else "")
            try:
                raw, _ = self.app.runner.complete_once(scope_key=f"classify-{proposal.conversation_id}",
                                                       system_prompt=prompt, message=f"Chris: {text}",
                                                       role="conversation", timeout=90, max_iterations=1)
                data = extract_json_object(raw) or {}
            except Exception as exc:
                log.info("proposal message classification failed: %s", exc)
                return "chat"
            kind = str(data.get("kind") or "chat").strip().lower()
            return kind if kind in {"approve", "reroll", "direction", "edit", "resume", "chat"} else "chat"

        return generative(), ""

    # ── buttons ──────────────────────────────────────────────────────────────
    def reroll(self, *, session_id: str, proposal_id: str, direction: str = "") -> dict:
        current = self._require_awaiting(proposal_id, session_id)
        conversation = self.conversations.get(current.conversation_id)
        existing = self.active_run(conversation.id)
        if existing is not None:
            return {"reply": "", "member_name": VERDELL_NAME, "crystallizing": self.card(existing),
                    "proposal": self.app.product.enrich_proposal(current.as_product(session_id),
                                                                 conversation.project_id)}
        direction = " ".join((direction or "").split())
        mode = "direction" if direction else "reroll"
        if direction:
            self.conversations.add_message(conversation.id, "user", direction)
        reply = _starting_reply(mode, direction)
        self.conversations.add_message(conversation.id, "assistant", reply)
        run = self.start(conversation=conversation, session_id=session_id, mode=mode, brief=current.brief,
                         direction=direction, parent=current)
        return {"reply": reply, "member_name": VERDELL_NAME, "crystallizing": self.card(run),
                "proposal": self.app.product.enrich_proposal(current.as_product(session_id), conversation.project_id)}

    def defer(self, *, session_id: str, proposal_id: str) -> dict:
        current = self._require_awaiting(proposal_id, session_id)
        messages = self.conversations.messages(current.conversation_id)
        user_turns = sum(1 for m in messages if m.role == "user")
        self.proposals.set_status(current.id, DEFERRED, quiet_until_turn=user_turns + 1)
        return {"reply": "", "member_name": VERDELL_NAME, "deferred": True}

    def cancel(self, *, session_id: str) -> dict:
        conversation = self.app.product._conversation_for_session(session_id)
        run = self.active_run(conversation.id) if conversation is not None else None
        if run is None:
            return {"cancelled": False}
        handle = self._runs.get(run["id"])
        if handle is not None:
            handle.cancel.set()
        return {"cancelled": True, "crystallizing": self.card(self.proposals.run(run["id"]))}

    # ── runs ─────────────────────────────────────────────────────────────────
    def active_run(self, conversation_id: str) -> dict | None:
        run = self.proposals.latest_run(conversation_id)
        return run if run is not None and run["status"] == RUNNING else None

    def card(self, run: dict | None) -> dict | None:
        if run is None:
            return None
        progress = run.get("progress") or {}
        return {"id": run["id"], "status": run["status"], "mode": run["mode"], "stage": run["stage"],
                "detail": run["detail"], "direction": run["direction"], "started_at": run["started_at"],
                "queries": list(progress.get("queries") or []), "looked_at": int(progress.get("looked_at", 0)),
                "found": int(progress.get("found", 0)), "error": run["error"]}

    def start(self, *, conversation, session_id: str, mode: str, brief: str, direction: str = "", parent=None,
              visual: bool = True, web_focus: str = "") -> dict:
        run = self.proposals.start_run(conversation_id=conversation.id, session_id=session_id, mode=mode,
                                       direction=direction, parent_proposal_id=parent.id if parent else "")
        handle = _Run(run["id"])
        with self._lock:
            self._runs[run["id"]] = handle
        work = lambda: self._execute(handle, conversation.id, session_id, mode, brief, direction, parent, visual,  # noqa: E731
                                     web_focus)
        if self.run_inline:
            work()
        else:
            handle.thread = threading.Thread(target=work, name=f"verdell-crystallize-{run['id']}", daemon=True)
            handle.thread.start()
        return self.proposals.run(run["id"])

    def wait(self, run_id: str, timeout: float = 900) -> dict:
        handle = self._runs.get(run_id)
        if handle is not None and handle.thread is not None:
            handle.thread.join(timeout)
        return self.proposals.run(run_id)

    def _execute(self, handle: _Run, conversation_id: str, session_id: str, mode: str, brief: str, direction: str,
                 parent, visual: bool, web_focus: str) -> None:
        progress = {"queries": [], "looked_at": 0, "found": 0}
        started = time.time()

        def stage(name: str, detail: str = "") -> None:
            if time.time() - started > RUN_DEADLINE:
                handle.cancel.set()
            if handle.cancel.is_set():
                raise ResearchCancelled("stopped")
            self.proposals.update_run(handle.id, stage=name, detail=detail, progress=progress)

        try:
            proposal = self._crystallize(handle, conversation_id, session_id, mode, brief, direction, parent, visual,
                                         web_focus, stage, progress)
            self.proposals.update_run(handle.id, status=READY, stage="ready", detail="", proposal_id=proposal.id,
                                      progress=progress, finished_at=time.time())
        except ResearchCancelled:
            self.proposals.update_run(handle.id, status=CANCELLED, stage="cancelled", finished_at=time.time(),
                                      progress=progress)
            self.conversations.add_message(conversation_id, "assistant",
                                           "I stopped the research. Your idea and anything already on the table "
                                           "are kept.")
        except Exception as exc:
            log.exception("crystallization %s failed", handle.id)
            self.proposals.update_run(handle.id, status=FAILED, stage="failed", error=str(exc)[:500],
                                      finished_at=time.time(), progress=progress)
            self.conversations.add_message(conversation_id, "assistant",
                                           "I couldn't finish shaping this just now"
                                           + (f" ({_plain(exc)})" if _plain(exc) else "")
                                           + ". Your idea is kept — tell me to try again.")
        finally:
            with self._lock:
                self._runs.pop(handle.id, None)
            try:
                prune_grids(self.research_root / "grids",
                            keep={r["id"] for r in self.proposals.running_runs()})
            except Exception:
                log.debug("could not prune research grids", exc_info=True)

    def _crystallize(self, handle, conversation_id, session_id, mode, brief, direction, parent, visual, web_focus,
                     stage, progress):
        conversation = self.conversations.get(conversation_id)
        scope = conversation.project_id
        genesis = self._genesis(scope=handle.id)
        previous = dict(parent.creative or {}) if parent is not None else {}
        brief = (parent.brief if parent is not None and parent.brief else "") or brief
        previous_refs = [dict(r) for r in previous.get("references") or []]
        strangeness = int(previous.get("strangeness", DEFAULT_STRANGENESS))
        rejected_titles = list(previous.get("rejected_titles") or [])
        starting_strangeness = strangeness
        preserve = ""
        keep_ids: set[str] = set()
        remove_ids: set[str] = set()
        reset = False

        if mode == "direction" and parent is not None:
            stage("reading", "Working out what to change")
            try:
                resolved = genesis.resolve_direction(direction, previous_refs, _proposal_view(parent))
            except StructuredCallFailed as exc:
                # Chris's words still stand as the direction; only the reference-by-reference reading is lost.
                log.info("direction resolution fell back to Chris's words: %s", exc)
                resolved = ReferenceDirection(direction=direction, strangeness=strangeness_hint(direction))
            keep_ids, remove_ids, reset = set(resolved.keep), set(resolved.remove), resolved.reset
            preserve = resolved.preserve
            strangeness = max(0, min(3, strangeness + resolved.strangeness))
            direction = resolved.direction or direction
        elif mode == "reroll":
            # A reroll is a different way in: everything Chris did not keep is set aside, never re-picked.
            pass

        kept = [r for r in previous_refs
                if r.get("origin") == "user" or ((r.get("kept") or r["id"] in keep_ids) and not reset)]
        kept = [r for r in kept if r["id"] not in remove_ids]
        for r in previous_refs:
            if r not in kept:
                rejected_titles.append(r.get("title", ""))
        rejected_titles = [t for t in dict.fromkeys(rejected_titles) if t][-24:]

        stage("reading", "Reading the brief")
        if mode == "reroll" and previous.get("constraints"):
            constraints = previous["constraints"]
        else:
            try:
                constraints = genesis.read_brief(brief, previous.get("constraints") or [], direction)
            except StructuredCallFailed as exc:
                log.info("brief constraints fell back to the ones already held: %s", exc)
                constraints = list(previous.get("constraints") or [])

        web = previous.get("research") if mode == "reroll" else None
        web_thread = None
        web_box: dict = {}
        focus = web_focus or (previous.get("research") or {}).get("focus", "")
        # The bounded test harness switches outside research off; a stand-in browser still runs the looking path.
        discovery_off = bool(os.environ.get("VERDELL_DISABLE_DISCOVERY")) and self.browser_factory is None
        if mode != "reroll" and focus and not discovery_off:
            def research():
                try:
                    web_box["result"] = genesis.research_web(brief if not direction else f"{brief}\n{direction}",
                                                             focus, policy=RESEARCH_POLICY)
                except Exception as exc:
                    log.info("web research did not complete: %s", exc)
            web_thread = threading.Thread(target=research, name=f"verdell-web-{handle.id}", daemon=True)
            web_thread.start()

        references = [dict(r, prime=False, prime_reason="") for r in kept]
        queries = list(previous.get("queries") or [])
        research_note = ""
        looked_at = 0
        new_queries: list[str] = []
        if visual:
            stage("searching", "Deciding what to look for")
            plan = genesis.plan_searches(brief, direction=direction, kept=kept, constraints=constraints,
                                         strangeness=strangeness, previous_queries=queries,
                                         rejected=rejected_titles, count=SEARCHES)
            if plan.creative and plan.probes and discovery_off:
                research_note = "Visual research is switched off here."
            elif plan.creative and plan.probes:
                route, note = self._looking_route()
                if route is None:
                    research_note = note
                else:
                    genesis.looking_route = route
                    found, looked_at, new_queries = self._look(handle, genesis, plan.probes[:SEARCHES], brief,
                                                               direction, constraints, strangeness, scope, stage,
                                                               progress, room=MAX_REFERENCES - len(references),
                                                               kept=[r.get("title", "") for r in references],
                                                               conversation_id=conversation_id)
                    references += found
                    if not found:
                        research_note = "Google Images searches ran, but nothing I looked at was worth keeping."
        if web_thread is not None:
            stage("researching", "Finishing the open-web research")
            web_thread.join(timeout=240)
            web = web_box.get("result")

        synthesis = None
        if references:
            stage("synthesizing", f"Reading {len(references)} references together")
            synthesis = genesis.synthesize(brief, references=references, constraints=constraints, direction=direction,
                                           research_notes=(web or {}).get("notes", "")).model_dump()
            primes = {p["id"]: p.get("why", "") for p in synthesis.get("primes", [])}
            for ref in references:
                ref["prime"] = ref["id"] in primes
                ref["prime_reason"] = primes.get(ref["id"], "")

        stage("casting", "Proposing a Collective and a first move")
        draft = genesis.compose(
            brief, synthesis=synthesis, references=references, constraints=constraints, direction=direction,
            preserve=preserve, research=web, previous=_proposal_view(parent) if parent is not None else None,
            reroll=mode == "reroll", research_note=research_note, production_available=self._production_words())

        creative = {
            "proposition": draft.proposition,
            "references": references,
            "relationship": (synthesis or {}).get("relationship", ""),
            "aesthetic": (synthesis or {}).get("aesthetic", {}),
            "constraint_conflict": (synthesis or {}).get("constraint_conflict", ""),
            "constraints": constraints,
            "queries": (queries + new_queries)[-24:],
            "attempt_queries": new_queries,
            "looked_at": looked_at,
            "strangeness": strangeness,
            "strangeness_raised": strangeness > starting_strangeness,
            "research": web or {},
            "research_note": research_note,
            "first_objective": draft.first_objective.model_dump(),
            "production": draft.production,
            "rejected_titles": rejected_titles,
            "directions": list(previous.get("directions") or []) + ([direction] if direction else []),
            "mode": mode,
            "synthesis_stale": False,
        }
        members = tuple(ProposedMember(
            name=m.name.strip()[:40], role=m.role.strip()[:60], personality=m.personality.strip()[:400],
            rationale=m.reason.strip()[:500], specialty=m.specialty.strip()[:300], philosophy=m.philosophy.strip()[:400],
            voice=m.voice.strip()[:240], tension=m.tension.strip()[:600]) for m in draft.members[:4])
        approach = tuple(step[:400] for step in draft.approach) or (draft.first_objective.outcome[:400] or
                                                                    draft.first_objective.title,)
        with self._lock:
            if handle.cancel.is_set():
                raise ResearchCancelled("stopped")
            if parent is not None:
                current = self.proposals.get(parent.id)
                if current.status in {AWAITING, DRAFT, DEFERRED}:
                    self.proposals.set_status(parent.id, REROLLED)
            record = self.proposals.record(
                conversation_id=conversation_id, session_id=session_id, title=draft.title.strip()[:80],
                summary=draft.summary.strip()[:900], direction=(draft.direction or "").strip()[:400] or
                (synthesis or {}).get("aesthetic", {}).get("summary", "")[:400], members=members, approach=approach,
                status=AWAITING, parent_id=parent.id if parent is not None else "", brief=brief, creative=creative)
        self.conversations.add_message(conversation_id, "assistant", _landed_reply(mode, record, creative, direction))
        return record

    def _look(self, handle, genesis, probes: list[Probe], brief, direction, constraints, strangeness, scope, stage,
              progress, *, room: int, kept=(), conversation_id: str = "") -> tuple[list[dict], int, list[str]]:
        """Search Google Images, look at each grid, cut out and keep what is worth keeping."""
        grids = self.research_root / "grids" / handle.id
        grids.mkdir(parents=True, exist_ok=True)
        factory = self.browser_factory or (lambda cancel: ResearchBrowser(self.research_root / "browser",
                                                                          cancel=cancel))
        found: list[dict] = []
        looked = 0
        searched: list[str] = []
        futures = []
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix=f"verdell-look-{handle.id}") as pool:
            try:
                with factory(handle.cancel) as browser:
                    for number, probe in enumerate(probes, 1):
                        stage("looking", f"Searching Google Images for “{probe.query}”")
                        slug = re.sub(r"[^a-z0-9]+", "-", probe.query.lower()).strip("-")[:50] or "search"
                        try:
                            capture = browser.capture_grid(probe.query, grids / f"{number}-{slug}.png")
                            if not capture.tiles and probe.fallback and probe.fallback != probe.query:
                                capture = browser.capture_grid(probe.fallback,
                                                               grids / f"{number}-{slug}-fallback.png")
                        except ResearchCancelled:
                            raise
                        except Exception as exc:
                            # One search that fails (a slow page, a challenge) costs that search, not the proposal.
                            log.info("Google Images search %r failed: %s", probe.query, exc)
                            progress.setdefault("failed", []).append(probe.query)
                            continue
                        searched.append(capture.query)
                        progress["queries"] = list(searched)
                        if capture.tiles:
                            futures.append((probe, capture, pool.submit(
                                genesis.inspect_grid, capture, brief, direction=direction, constraints=constraints,
                                strangeness=strangeness, probe=probe)))
                    # The browser is done once the grids are captured; looking and cutting out work from the files.
            except ResearchUnavailable as exc:
                progress["unavailable"] = str(exc)
                log.info("visual research unavailable: %s", exc)
            taken_titles: set[str] = set()
            for probe, capture, future in futures:
                stage("looking", f"Looking at the results for “{capture.query}”")
                try:
                    reading = future.result(timeout=360)
                except ResearchCancelled:
                    raise
                except Exception as exc:
                    log.info("looking at the grid for %r failed: %s", capture.query, exc)
                    continue
                looked += 1
                progress["looked_at"] = looked
                if reading.blocked and not reading.picks:
                    progress.setdefault("blocked", []).append(capture.query)
                    continue
                taken: set[int] = set()
                candidates = reading.picks[:PICKS_PER_GRID]
                for pick in candidates:
                    if len(found) >= room:
                        break
                    tile = capture.tile(pick.index)
                    if tile is None or pick.index in taken or pick.title.casefold() in taken_titles:
                        continue
                    try:
                        image = crop(capture.screenshot, grids / f"{capture.screenshot.stem}-result-{pick.index}.png",
                                     tile)
                    except Exception:
                        log.exception("could not cut result %d out of the grid", pick.index)
                        continue
                    taken.add(pick.index)
                    taken_titles.add(pick.title.casefold())
                    record = genesis.pick_to_reference(capture, pick, image_path=image)
                    record["id"] = self._record_reference(scope, record, image, handle.id)
                    record["artifact_id"] = record["id"]
                    record["seeking"] = probe.seeking
                    record["bridge"] = probe.bridge
                    record["kept"] = False
                    found.append(record)
                    progress["found"] = len(found)
        return found, looked, searched

    def _record_reference(self, scope: str, record: dict, image: Path, run_id: str) -> str:
        extra = {key: record.get(key) for key in ("source", "source_label", "query", "result_number", "result_rect",
                                                   "original_page_unresolved", "attribution")}
        extra.update({"url": record.get("source_url", ""), "research_run": run_id, "found_by": "crystallization"})
        artifact = self.app.ledger.record(
            data=image.read_bytes(), kind="reference", title=record["title"] or "Reference", media_type="image/png",
            provenance={"project_id": scope, "member_id": VERDELL_ID, "execution_id": "", "hermes_session_id": "",
                        "segment_seq": 0, "route": {}, "executed_tool": "google_images",
                        "contract": ArtifactContract(purpose="a reference found while crystallizing a project"),
                        "extra": extra})
        return artifact.id

    def _looking_route(self):
        """The model that looks at the grids: the vision route when Chris set one, else one of Verdell's own configured
        routes whose model takes images. Recorded in the run; never a route nobody configured."""
        from ..routing import RouteUnavailable

        app = self.app
        try:
            app.backend.set_vision_models(app.product_settings.vision_models())
        except Exception:
            pass
        try:
            route = app.route_resolver.resolve_role("", "vision")
            if route is not None:
                return route, ""
        except RouteUnavailable as exc:
            return None, f"I couldn't look at images: the vision route is unusable ({exc.reason})."
        for role in ("conversation", "planning", "worker"):
            try:
                route = app.route_resolver.resolve(None, "", role=role)
            except Exception:
                continue
            provider = app.product_settings._provider_for_account(route.account or route.route.provider)
            if app.backend.native_vision(provider, route.route.model) or app.backend.native_vision(
                    route.route.provider, route.route.model):
                return route, ""
        return None, ("I couldn't look at images this time: none of the models I use can see. Choose one in "
                      "Settings → Models → Vision and I'll bring references next time.")

    def _production_words(self) -> str:
        parts = []
        parts.append("Godot for games (if a Godot project is set up)")
        parts.append("written design, code and research")
        return "; ".join(parts)

    def _genesis(self, *, scope: str) -> Genesis:
        if self.genesis_factory is not None:
            return self.genesis_factory(scope)
        runner = self.app.runner

        def ask(system, message, *, role, route, images, timeout, policy, max_iterations, purpose):
            text, _snapshot = runner.complete_once(
                scope_key=f"genesis-{scope}", system_prompt=system, message=message, role=role, route=route,
                images=tuple(images), timeout=timeout, max_iterations=max_iterations, policy=policy)
            if not (text or "").strip():
                raise StructuredCallFailed(f"{purpose}: no answer")
            if _BUSY.search(text) and len(text) < 400:
                raise ModelBusy(f"{purpose}: {text.strip()[:160]}")
            return text

        return Genesis(ask, reasoning_role=executive_role(self.app), direction_role="conversation")

    # ── editing an open proposal ─────────────────────────────────────────────
    def _refine(self, current, messages) -> dict:
        try:
            text, snapshot = self.app.runner.complete_once(
                scope_key=current.session_id, system_prompt=REFINE_PROMPT,
                message=_transcript(messages) + "\n\nCurrent proposal:\n" + json_preview(current),
                role=executive_role(self.app), timeout=90, max_iterations=1)
            payload = parse_proposal_update(text)
        except (ProposalInvalid, Exception):
            return self.app.product.enrich_proposal(current.as_product(), self._scope(current))
        if payload is None:
            return self.app.product.enrich_proposal(current.as_product(), self._scope(current))
        updated = self.proposals.update_content(
            current.id, title=payload["title"], summary=payload["summary"], direction=payload["direction"],
            members=payload["members"], approach=payload["approach"], route_snapshot=snapshot)
        return self.app.product.enrich_proposal(updated.as_product(), self._scope(current))

    def _scope(self, proposal) -> str:
        return self.conversations.get(proposal.conversation_id).project_id

    def recohere(self, proposal_id: str) -> None:
        """After Chris removes or adds a reference by hand: re-read the constellation it is now (in the background)."""
        proposal = self.proposals.get(proposal_id)
        creative = dict(proposal.creative or {})
        creative["synthesis_stale"] = True
        self.proposals.update_creative(proposal.id, creative)

        def work():
            try:
                refs = creative.get("references") or []
                if not refs:
                    creative.update({"relationship": "", "aesthetic": {}, "synthesis_stale": False})
                else:
                    synthesis = self._genesis(scope=f"recohere-{proposal.id}").synthesize(
                        proposal.brief or proposal.summary, references=refs,
                        constraints=creative.get("constraints") or []).model_dump()
                    primes = {p["id"]: p.get("why", "") for p in synthesis.get("primes", [])}
                    for ref in refs:
                        ref["prime"] = ref["id"] in primes
                        ref["prime_reason"] = primes.get(ref["id"], "")
                    creative.update({"relationship": synthesis["relationship"], "aesthetic": synthesis["aesthetic"],
                                     "constraint_conflict": synthesis["constraint_conflict"],
                                     "synthesis_stale": False})
                latest = self.proposals.get(proposal.id)
                if latest.status in {AWAITING, DRAFT}:
                    merged = dict(latest.creative or {})
                    merged.update({k: creative[k] for k in ("relationship", "aesthetic", "constraint_conflict",
                                                              "synthesis_stale") if k in creative})
                    refs_by_id = {r["id"]: r for r in creative.get("references") or []}
                    for ref in merged.get("references") or []:
                        if ref["id"] in refs_by_id:
                            ref["prime"] = refs_by_id[ref["id"]].get("prime", False)
                            ref["prime_reason"] = refs_by_id[ref["id"]].get("prime_reason", "")
                    self.proposals.update_creative(proposal.id, merged)
            except Exception:
                log.warning("could not re-read the constellation after an edit", exc_info=True)

        if self.run_inline:
            work()
        else:
            threading.Thread(target=work, name=f"verdell-recohere-{proposal.id}", daemon=True).start()

    # ── approval ─────────────────────────────────────────────────────────────
    def approve(self, *, session_id: str, proposal_id: str) -> dict:
        current = self._require_awaiting(proposal_id, session_id)
        conversation = self.conversations.get(current.conversation_id)
        creative = dict(current.creative or {})
        aesthetic = creative.get("aesthetic") or {}
        swatches = tuple(s.get("hex", "") for s in aesthetic.get("swatches") or [] if s.get("hex"))
        statement = current.direction or aesthetic.get("summary", "")
        project = self.app.projects.create(
            title=current.title, brief=current.summary,
            direction=AestheticDirection(statement, swatches, (aesthetic["avoid"],) if aesthetic.get("avoid") else ()),
        )
        created = []
        for proposed in current.members:
            member = self._adopt_or_create(proposed)
            self.app.members.associate_project(project.id, member.id, role=proposed.role, rationale=proposed.rationale)
            created.append((member, proposed))
        references = [dict(r) for r in creative.get("references") or []]
        used = {r.get("artifact_id") or r.get("id") for r in references}
        # Research cut-outs from earlier versions of this proposal stay with the idea; everything else Chris or
        # Verdell made in this conversation moves into the project, as it always did.
        discarded = frozenset(a.id for a in self.app.ledger.list_project(conversation.project_id)
                              if a.id not in used and self.app.ledger.provenance(a.id).executed_tool == "google_images")
        self.app.ledger.rebind_project(conversation.project_id, project.id, exclude=discarded)
        self.app.materials.store.rebind_project(conversation.project_id, project.id, exclude=discarded)
        for ref in references:
            artifact_id = ref.get("artifact_id") or ref.get("id")
            try:
                self.app.ledger.mark(artifact_id, MARK_REFERENCE, note=ref.get("contribution") or "",
                                     marked_by="verdell:crystallization")
                if ref.get("prime"):
                    self.app.ledger.mark(artifact_id, MARK_PRIME, note=ref.get("prime_reason") or
                                         ref.get("contribution") or "", marked_by="verdell:crystallization")
                elif ref.get("origin") != "user":
                    self.app.ledger.unmark(artifact_id, MARK_PRIME)
            except LookupError:
                continue
        creative["references"] = references
        self.app.projects.set_creative(project.id, proposal_id=current.id, brief=current.brief or current.summary,
                                       creative=creative)
        self.conversations.bind_project(conversation.id, project.id)
        if conversation.execution_id:
            try:
                self.app.executions.bind_project(conversation.execution_id, project.id)
            except LookupError:
                pass
        self.proposals.set_status(current.id, APPROVED, project_id=project.id)
        concept = self.app.product.concepting.after_approval(
            project=project, proposal=current, conversation=conversation)
        names = ", ".join(m.name for m, _ in created)
        primes = sum(1 for r in references if r.get("prime"))
        carried = ""
        if references:
            carried = (f" The Collective — {names} — has the direction, the palette and {len(references)} references"
                       + (f", {primes} of them Prime Artifacts" if primes else "") + ".")
        else:
            carried = f" The Collective — {names} — has the direction."
        reply = (f"{current.title} is now a project.{carried} "
                 "I'll make concepts you can actually experience before we produce.")
        if concept and concept.get("status") == "presenting":
            titles = ", ".join(c["title"] for c in concept.get("candidates") or [])
            if titles:
                reply = (f"{current.title} is now a project.{carried} "
                         f"Here is what this actually becomes, before production: {titles}. "
                         "What do you think?")
        self.conversations.add_message(conversation.id, "assistant", reply)
        return {
            "reply": reply,
            "member_name": VERDELL_NAME,
            "project_id": project.id,
            "collective": [{"id": m.id, "name": m.name, "role": m.role} for m, _ in created],
            "concept": concept,
            "objective": None,
        }

    def _require_awaiting(self, proposal_id: str, session_id: str):
        current = self.proposals.get(proposal_id)
        if current.status not in {AWAITING, DRAFT}:
            raise ValueError("This proposal is no longer waiting on a decision.")
        if session_id and current.session_id not in {session_id, ""} and not session_id.startswith("prj_"):
            conversation = self.conversations.get(current.conversation_id)
            if conversation.project_id not in {session_id, current.session_id}:
                raise LookupError(proposal_id)
        return current

    def _adopt_or_create(self, proposed: ProposedMember):
        try:
            return self.app.members.by_name(proposed.name)
        except MemberNotFound:
            pass
        directives = f"On this project you are {proposed.role}."
        if proposed.rationale:
            directives += f" Why you are here: {proposed.rationale}"
        if proposed.tension:
            directives += f" Expect productive disagreement: {proposed.tension}"
        identity = {
            IdentityKind.TEMPERAMENT: proposed.personality,
            IdentityKind.PHILOSOPHY: proposed.philosophy or proposed.rationale,
            IdentityKind.AESTHETIC: proposed.specialty,
            IdentityKind.VOICE: proposed.voice,
            IdentityKind.DIRECTIVES: directives,
        }
        return self.app.members.create(
            name=proposed.name, role=proposed.role, identity={k: v for k, v in identity.items() if v},
            default_route_id="", tool_policy=INHERITED_POLICY,
        )


def describe_idea_for_verdell(app, conversation_id: str) -> str:
    """Where an unapproved idea stands, for Verdell's own conversation prompt (Keep Talking continuity)."""
    proposals = app.proposals
    run = proposals.latest_run(conversation_id)
    latest = proposals.latest_for(conversation_id)
    lines = []
    if run is not None and run["status"] in {INTERRUPTED, FAILED, CANCELLED} and latest is None:
        lines.append("Your research for this idea stopped before a proposal was ready. If Chris wants to continue, say "
                     "you'll pick it up; the studio restarts the research when he asks.")
    if run is not None and run["status"] == RUNNING:
        lines.append(f"You are researching this idea right now ({run['stage']}: {run['detail']}). Studio reference "
                     "discovery is already running — do not start your own image search; talk with Chris about the "
                     "idea while it runs.")
    if latest is not None and latest.status in {AWAITING, DRAFT, DEFERRED}:
        creative = latest.creative or {}
        state = "on the table, waiting for Chris's decision" if latest.status != DEFERRED else \
            "set aside while Chris keeps talking (do not push it; he can ask for it back)"
        lines.append(f"Your proposal \"{latest.title}\" is {state}.")
        if creative.get("proposition"):
            lines.append("Proposition: " + creative["proposition"])
        lines.append("Collective: " + ", ".join(f"{m.name} ({m.role})" for m in latest.members))
        first = creative.get("first_objective") or {}
        if first.get("title"):
            lines.append("First objective: " + first["title"])
        text = describe_direction(creative)
        if text:
            lines.append(text)
        lines.append("If Chris wants a different version, a reroll, stranger references or a change of direction, "
                     "say you'll rework it; the studio does the research. Do not re-send the whole proposal.")
    return "\n".join(lines)


def _proposal_view(proposal) -> dict:
    creative = proposal.creative or {}
    return {"title": proposal.title, "summary": proposal.summary, "proposition": creative.get("proposition", ""),
            "members": [m.as_dict() for m in proposal.members], "first_objective": creative.get("first_objective") or {}}


def _starting_reply(mode: str, direction: str) -> str:
    if mode == "reroll":
        return "I'll find a different way into it — new references, a different framing and Collective. Give me a few minutes."
    return ("Got it — " + _shorten(direction, 140).rstrip(".") + ". I'm reworking the references and the direction around that, "
            "keeping what you wanted kept.")


def _landed_reply(mode: str, record, creative: dict, direction: str) -> str:
    references = creative.get("references") or []
    primes = [r for r in references if r.get("prime")]
    queries = creative.get("attempt_queries") or []
    opener = {"reroll": f"Here's a different way in: {record.title}.",
              "direction": f"Reworked: {record.title}."}.get(mode, f"Here's what I'd make of it: {record.title}.")
    parts = [opener]
    if creative.get("proposition"):
        parts.append(creative["proposition"])
    if references:
        parts.append(f"I searched Google Images for {len(queries)} things"
                     + (f" ({', '.join('“' + q + '”' for q in queries[:4])})" if queries else "")
                     + f" and kept {len(references)} references"
                     + (f"; {len(primes)} of them are Prime Artifacts" if primes else "") + ".")
    elif creative.get("research_note"):
        parts.append(creative["research_note"])
    if creative.get("strangeness_raised"):
        parts.append("I reached for less obvious references this time.")
    first = creative.get("first_objective") or {}
    if first.get("title"):
        parts.append(f"First move: {first['title']}.")
    parts.append("Approve it, reroll it, or tell me what to push.")
    return " ".join(parts)


def _shorten(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _plain(exc: Exception) -> str:
    """Why a run failed, in Chris's terms. Never a step name, id or stack detail."""
    if isinstance(exc, ModelBusy):
        return "the model I think with is rate-limited right now"
    if isinstance(exc, StructuredCallFailed):
        return "the model's answers kept coming back unusable"
    if isinstance(exc, ResearchUnavailable):
        return str(exc)
    return ""


def _transcript(messages) -> str:
    lines = []
    for message in messages[-16:]:
        who = "Chris" if message.role == "user" else "Verdell"
        lines.append(f"{who}: {message.content}")
    return "\n\n".join(lines) or "(no conversation yet)"


def json_preview(proposal) -> str:
    members = ", ".join(f"{m.name} ({m.role})" for m in proposal.members)
    steps = "; ".join(proposal.approach)
    return (f"Title: {proposal.title}\nSummary: {proposal.summary}\n"
            f"Direction: {proposal.direction}\nCollective: {members}\nFirst move: {steps}")
