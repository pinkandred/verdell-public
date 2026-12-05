"""The Project Brain: what a project knows, kept across working sessions and working systems.

The project owns memory; conversations are disposable sessions around it. When a session ends it is archived (and
indexed so Remember can find it), and one structured call suggests what the project should keep. Code applies the
suggestion: unknown entries, duplicates and anything Chris pinned are refused, and nothing is ever deleted.

A working system (LAB, COLLECTIVE) supplies what only it knows about a session — what changed, what was proven, what
was made — and reads :meth:`ProjectBrain.prompt_block` into its own prompts.
"""

from __future__ import annotations

import logging
import threading
import time

from ..identity import VERDELL_ID as _VERDELL
from .store import ACTIVE, DEMOTED, MEMORY_KINDS, BrainStore

log = logging.getLogger("verdell.brain")

CONSOLIDATION_MARKER = "PROJECT SESSION CONSOLIDATION"

CONSOLIDATION_PROMPT = f"""You are Verdell closing a working session on one of Chris's projects.

{CONSOLIDATION_MARKER}

You receive the session transcript, what the session produced and how each piece of work ended, and the project's
current memory (each entry with its id). Keep the project's memory small, true and useful to the next session, whatever
kind of project this is.

Keep what a new session could not cheaply rediscover: what the work now guarantees and why, a decision and its reason,
a constraint Chris stated ("no new dependencies", "keep the palette warm"), a convention, where a piece of work stopped,
how this project shows work is done. Never a diary line ("added a docstring", "made an image"): a small cosmetic
session usually settles nothing, so return no operations. "proof" means how this project shows work is done (a
command, a review, a look at the result), not that a check passed once. Skip anything already in memory. The final
outcomes listed for the work are the truth, whatever the conversation sounded like.

Chris's acceptances ("that's the brass I meant", "keep it") are evidence the project already keeps. An acceptance
becomes a decision only when it settles something later work must follow — a direction ("the board is a brass ship's
clock"), a constraint, a choice between alternatives — and then write the decision itself, not "Chris accepted X". A
plain "looks good" on one piece of work settles nothing.

Operations:
- add: new knowledge (kind is one of decision, convention, state, thread, constraint, discovery, proof)
- update: an existing entry is still right but needs better wording or new detail (give its id and the full new text)
- supersede: an existing entry is no longer true; give its id and the text that replaces it
- demote: an existing entry no longer matters day to day (it stays in the archive); give its id
- practice: a method this session proved (and anything that failed before it), in the fields of a practice:
  {{"op": "practice", "title": "...", "situation": "...", "method": "...", "applies_when": "...",
    "avoid": [{{"do_not": "...", "because": "..."}}], "triggers": ["..."]}}. Only when the session shows it worked
  (proof, acceptance, Chris saying so); never for a small change that merely passed. Skip what Current practices
  already say.
- canon: suggest project-wide truth for Canon (kind is ignored). Only for something Chris himself stated or accepted
  that every future piece of work, in every system, must stay true to, and that is not already Canon. It is only a
  suggestion: it waits for Chris. At most two.

Project materials (files: images, video, documents, models, evidence) are kept by the project itself; memory never
holds their contents. When knowledge is about a material ("walk_anchor.png is the accepted movement reference", "the
spec is hud_spec.pdf"), name the material in the text and list its id in `materials`, so the next session can find
the file itself. Only ids listed under "Project materials this session" or already in memory.

At most 8 operations. Each text is one or two plain sentences, specific enough to act on.

Return ONLY JSON:
{{
  "title": "what this session was about (max 8 words)",
  "summary": "two or three sentences a person would want to read tomorrow",
  "operations": [{{"op": "add", "kind": "decision", "text": "...", "why": "...", "id": "", "materials": []}}]
}}
"""


#: A session nobody has spoken in for this long is archived the next time the project is looked at.
IDLE_SESSION_SECONDS = 8 * 3600


class ProjectBrain:
    def __init__(self, app) -> None:
        self.app = app
        self.store = BrainStore(app.db)
        #: Run consolidation in the calling thread (tests); the served app runs it in the background.
        self.run_inline = False
        #: What each working system knows about a session's outcomes: system -> fn(project_id, conversation_id,
        #: since) -> text. Consolidation hears from every system the project is worked in.
        self._contributors: dict[str, object] = {}
        from .practice import PracticeService
        #: Practice Memory: how the project has learned to succeed (see brain/practice.py).
        self.practices = PracticeService(app, self)

    def contribute(self, system: str, fn) -> None:
        self._contributors[system] = fn

    # ── reading ──────────────────────────────────────────────────────────────
    def memories(self, project_id: str):
        return self.store.memories(project_id)

    def view(self, project_id: str) -> dict:
        """Everything the project knows, whichever system learned it: Canon (accepted truth, kept in the Collective's
        Canon), memory, evidence, and what Chris decided."""
        everything = self.store.memories(project_id, status=None)
        return {"active": [self._with_materials(m) for m in everything if m.status == ACTIVE],
                "history": [self._with_materials(m) for m in everything if m.status != ACTIVE],
                "canon": [e.as_product() for e in self.app.canon.list(project_id)],
                "evidence": [e.as_product() for e in self.app.evidence.for_project(project_id, limit=20)],
                "decisions": [_decision(i) for i in self.app.attention.decided(project_id, limit=20)],
                "sessions": [s.as_product() for s in self.store.sessions(project_id)],
                "systems": sorted(self.app.projects.systems(project_id)),
                "practices": [self.practices.view(p) for p in self.practices.store.list(project_id)],
                "practice_history": [self.practices.view(p) for p in self.practices.store.list(project_id, status=None)
                                     if p.status != "active"],
                "kinds": list(MEMORY_KINDS)}

    def _with_materials(self, memory) -> dict:
        """A memory as the product shows it, with the materials it is about (a pointer to the real file)."""
        out = memory.as_product()
        ids = [i for i in (memory.source or {}).get("materials", []) if isinstance(i, str)]
        cards = []
        for artifact_id in ids:
            try:
                card = self.app.materials.card(artifact_id)
            except LookupError:
                continue
            cards.append({k: card[k] for k in ("id", "name", "family", "role", "state", "media_type", "urls")})
        out["materials"] = cards
        return out

    def context_block(self, project_id: str, *, include_canon: bool = True, recent: bool = True,
                      empty: str = "", material_exclude=frozenset(), task: str = "", execution_id: str = "",
                      focused: bool = False) -> str:
        """The project's shared context for any working system's prompt: what it knows, what has been shown, what
        Chris decided, and (``recent``) what was said lately in either system. The Collective's prompt already carries
        Canon, so it passes ``include_canon=False``.

        ``focused`` is for a small, bounded task: Canon, what the project knows, the practices that fit and the
        materials stay (they are constraints); old evidence, past answers and recent chatter are left out."""
        parts = []
        if include_canon:
            canon = self.app.context.canon_text(project_id, task)
            if canon:
                parts.append("Canon (accepted project truth, recorded on Chris's word; stay true to it):\n" + canon)
        memory = self.prompt_block(project_id, empty=empty)
        if memory:
            parts.append(memory)
        practices = self.practice_block(project_id, task, execution_id=execution_id)
        if practices:
            parts.append(practices)
        materials = getattr(self.app, "materials", None)
        if materials is not None:
            actor, system = self._actor_of(execution_id)
            # A file this execution may not have is not even named to it.
            block = materials.context_block(project_id, exclude=material_exclude, actor=actor or "verdell",
                                            system=system)
            if block:
                parts.append(block)
        evidence = [] if focused else self.app.evidence.for_project(project_id, limit=6)
        if evidence:
            parts.append("What has been shown or proven (newest first):\n" + "\n".join(e.line() for e in evidence))
        decided = [] if focused else self.app.attention.decided(project_id, limit=6)
        if decided:
            parts.append("What Chris decided when asked (newest first):\n"
                         + "\n".join(f"- {i.title}: {i.response}" for i in decided))
        if recent and not focused:
            block = self.recent_block(project_id)
            if block:
                parts.append(block)
        return "\n\n".join(parts)

    def practice_block(self, project_id: str, task: str, *, execution_id: str = "") -> str:
        """The project's proven practices that fit this task, for the prompt of whoever does it (any system, any
        member or agent). Evidence the execution may not see is not named."""
        if not task:
            return ""
        actor, system = self._actor_of(execution_id)
        chosen = self.practices.for_task(project_id, task, execution_id=execution_id)
        # The project's own practices first; a reusable technique from elsewhere only when it clearly fits and the
        # project has nothing of its own for this kind of task. It never names where it was learned.
        shared = self.practices.library.for_task(project_id, task, local=chosen, execution_id=execution_id)
        return "\n\n".join(b for b in (self.practices.block(chosen, actor=actor, system=system),
                                        self.practices.library.block(shared)) if b)

    def _actor_of(self, execution_id: str) -> tuple[str, str]:
        """Who an execution is (member or Verdell) and which system it runs in, for what it may be told."""
        if not execution_id:
            return "", ""
        try:
            record = self.app.executions.get(execution_id)
        except LookupError:
            return "", ""
        lab = getattr(self.app, "lab", None)
        return record.member_id, "lab" if lab is not None and lab.owns(execution_id) else "collective"

    def recent_block(self, project_id: str, limit: int = 10) -> str:
        """The live session's latest words, whichever system they were said in. Each system has its own runtime
        session, so this is how one hears what was said in the other."""
        conversation = self.app.conversations.for_member(project_id, _VERDELL)
        if conversation is None:
            return ""
        messages = self.app.conversations.messages(conversation.id)[-limit:]
        if not messages:
            return ""
        return "This session so far, in either working system (one conversation):\n" + "\n".join(
            f"{'Chris' if m.role == 'user' else (m.author or 'Verdell')}: {' '.join(m.content.split())[:280]}"
            for m in messages)

    def prompt_block(self, project_id: str, *, empty: str = "") -> str:
        """What the project knows and anything recalled for this session, for any working system's prompt."""
        parts = []
        brain = self.store.memories(project_id)
        if brain:
            parts.append("What this project knows (its memory; trust it, and say so if you find it wrong):\n"
                         + "\n".join(f"- [{m.kind}] {m.text}" + _material_ids(m) for m in brain))
        elif empty:
            parts.append(empty)
        recalled = self.recalled(project_id)
        if recalled:
            parts.append("Recovered from earlier sessions because Chris asked Verdell to remember:\n"
                         + "\n".join(f"- {r}" for r in recalled))
        return "\n\n".join(parts)

    # ── Chris's edits ────────────────────────────────────────────────────────
    def edit(self, memory_id: str, **fields) -> dict:
        memory = self.store.memory(memory_id)
        allowed = {k: v for k, v in fields.items() if k in ("text", "pinned", "status", "kind") and v is not None}
        if "status" in allowed and allowed["status"] not in (ACTIVE, DEMOTED):
            raise ValueError("A memory can be kept active or set aside.")
        if "kind" in allowed and allowed["kind"] not in MEMORY_KINDS:
            raise ValueError("Unknown kind of memory.")
        if "text" in allowed and allowed["text"].strip() != memory.text:
            # A correction keeps its history: the old wording is superseded, not overwritten.
            return self.store.add_memory(project_id=memory.project_id, kind=allowed.get("kind", memory.kind),
                                         text=allowed["text"], why="Corrected by Chris", source={"by": "chris"},
                                         replaces=memory.id, pinned=bool(allowed.get("pinned", memory.pinned))
                                         ).as_product()
        return self.store.set_memory(memory_id, **allowed).as_product()

    def add(self, project_id: str, *, text: str, kind: str = "decision") -> dict:
        if not text.strip():
            raise ValueError("Say what to remember.")
        return self.store.add_memory(project_id=project_id, kind=kind, text=text, why="Told by Chris",
                                     source={"by": "chris"}, pinned=True).as_product()

    # ── Remember ─────────────────────────────────────────────────────────────
    def remember(self, project_id: str, query: str = "", limit: int = 10) -> dict:
        """Search the project's archived sessions (from every system). The default query is what the live
        conversation is about."""
        if not query.strip():
            conversation = self.app.conversations.for_member(project_id, _VERDELL)
            recent = [m.content for m in self.app.conversations.messages(conversation.id)][-6:] if conversation else []
            query = " ".join(recent)[-1500:]
        hits = self.store.search_archive(project_id, query, limit=limit)
        sessions = {s.id: s for s in self.store.sessions(project_id, limit=200)}
        results = []
        for hit in hits:
            session = sessions.get(hit["session_id"])
            results.append({"message_id": hit["message_id"], "role": hit["role"], "at": hit["at"],
                            "snippet": hit["snip"], "text": hit["content"][:1200],
                            "session": session.title if session else "An earlier session",
                            "session_id": hit["session_id"]})
        found = []
        materials = getattr(self.app, "materials", None)
        if materials is not None and query.strip():
            hits = {c["id"]: c for c in materials.find(project_id, query, limit=6)}
            # A memory that matches and points at a material brings that material back too.
            words = {w for w in query.casefold().split() if len(w) > 3}
            for memory in self.store.memories(project_id, status=None):
                if any(w in memory.text.casefold() for w in words):
                    for artifact_id in (memory.source or {}).get("materials", []):
                        try:
                            hits.setdefault(artifact_id, materials.card(artifact_id))
                        except LookupError:
                            pass
            for card in list(hits.values())[:8]:
                about = [m.text for m in self.store.memories(project_id, status=None)
                         if card["id"] in (m.source or {}).get("materials", [])]
                found.append({**{k: card[k] for k in ("id", "name", "family", "role", "state", "media_type", "by",
                                                      "created_at", "urls")}, "memories": about[:3]})
        return {"query": query[:200], "results": results, "materials": found,
                "practices": self.practices.remember(project_id, query) if query.strip() else []}

    def use(self, project_id: str, *, texts=(), materials=()) -> dict:
        """Bring what Remember found into the live session: recovered words into the prompt, recovered materials
        handed to whoever answers next."""
        recalled = self.use_recalled(project_id, list(texts or [])) if texts else self.recalled(project_id)
        attached = []
        if materials:
            conversation = self.app.conversations.open(project_id=project_id, member_id=_VERDELL)
            ids = self.app.materials.attach(project_id, list(materials), conversation_id=conversation.id)
            attached = [self.app.materials.card(i) for i in ids]
            recalled = self.use_recalled(project_id, [f"Chris brought back {c['name']} (material id {c['id']})"
                                                      for c in attached])
        return {"recalled": recalled, "attached": attached}

    def use_recalled(self, project_id: str, texts: list[str]) -> list[str]:
        current = self.recalled(project_id)
        for text in texts:
            text = " ".join(str(text).split())[:1200]
            if text and text not in current:
                current.append(text)
        self.app.settings.put(f"brain:recalled:{project_id}", current[-8:])
        return current[-8:]

    def keep_recalled(self, project_id: str, *, text: str, kind: str = "discovery", session_id: str = "",
                      message_id: str = "") -> dict:
        """Promote recovered knowledge into live memory: it mattered more than Verdell thought."""
        return self.store.add_memory(project_id=project_id, kind=kind, text=" ".join(text.split())[:600],
                                     why="Recovered with Remember and kept by Chris",
                                     source={"session_id": session_id, "message_id": message_id, "by": "remember"}
                                     ).as_product()

    def recalled(self, project_id: str) -> list[str]:
        value = self.app.settings.get(f"brain:recalled:{project_id}") or []
        return [str(v) for v in value] if isinstance(value, list) else []

    def clear_recalled(self, project_id: str) -> None:
        self.app.settings.put(f"brain:recalled:{project_id}", [])

    # ── sessions ─────────────────────────────────────────────────────────────
    def close_session(self, project_id: str, *, system: str) -> object | None:
        """Archive the project's live conversation (shared by every system) and start clean. Each system the project
        is worked in says what the session changed; what mattered is consolidated in the background."""
        conversation = self.app.conversations.for_member(project_id, _VERDELL)
        if conversation is None:
            return None
        messages = self.app.conversations.messages(conversation.id)
        if not messages:
            return None
        context = self.session_context(project_id, conversation.id, messages[0].created_at)
        # The conversation leaves the project's live scope, so the next message opens a fresh one (and fresh runtime
        # sessions); its executions keep their records.
        self.app.conversations.bind_project(conversation.id, f"archive:{conversation.id}")
        return self.end_session(project_id=project_id, system=system, conversation=conversation, messages=messages,
                                context=context)

    def close_if_idle(self, project_id: str, *, system: str, busy=lambda: False) -> None:
        conversation = self.app.conversations.for_member(project_id, _VERDELL)
        if conversation is None or time.time() - conversation.updated_at < IDLE_SESSION_SECONDS or busy():
            return
        self.close_session(project_id, system=system)

    def session_context(self, project_id: str, conversation_id: str, since: float) -> str:
        """What every system knows about the session, plus the decisions Chris made during it."""
        parts = []
        for system, fn in self._contributors.items():
            if system not in self.app.projects.systems(project_id):
                continue
            try:
                text = fn(project_id, conversation_id, since)
            except Exception:
                log.exception("the %s system could not describe the session", system)
                continue
            if text:
                parts.append(text)
        materials = getattr(self.app, "materials", None)
        if materials is not None:
            block = materials.session_block(project_id, since)
            if block:
                parts.append(block)
        decided = self.app.attention.decided(project_id, since=since)
        if decided:
            parts.append("What Chris decided when asked during the session:\n"
                         + "\n".join(f"- {i.title}: {i.response}" for i in decided))
        shown = self.app.evidence.for_project(project_id, since=since)
        accepted = [e for e in shown if e.kind == "review"]
        others = [e for e in shown if e.kind != "review"]
        if others:
            parts.append("Evidence recorded during the session:\n" + "\n".join(e.line() for e in others))
        if accepted:
            parts.append("Chris's judgements of work during the session (evidence already kept; a decision only if one "
                         "settles a lasting direction or constraint):\n" + "\n".join(e.line() for e in accepted))
        return "\n\n".join(parts)

    def end_session(self, *, project_id: str, system: str, conversation, messages, context: str = ""):
        """Archive a finished session and consolidate it (in the background unless ``run_inline``). ``context`` is
        what the working system knows about the session's outcomes and the project's current state."""
        first = next((m.content for m in messages if m.role == "user"), "A session")
        session = self.store.archive_session(project_id=project_id, system=system, conversation_id=conversation.id,
                                             title=" ".join(first.split())[:80], started_at=messages[0].created_at,
                                             messages=messages)
        self.clear_recalled(project_id)
        self._later(lambda: self.consolidate(session.id, context=context))
        return session

    def reconsolidate(self, session_id: str, *, context: str = ""):
        """Read an archived session again. Additions already known are skipped, so reading twice never duplicates."""
        session = self.store.session(session_id)
        self.store.set_session_outcome(session.id, summary=session.summary, consolidation={})
        self._later(lambda: self.consolidate(session.id, context=context))
        return self.store.session(session.id)

    def consolidate(self, session_id: str, *, context: str = "") -> None:
        session = self.store.session(session_id)
        project = self.app.projects.get(session.project_id)
        messages = self.app.conversations.messages(session.conversation_id)
        transcript = "\n\n".join(f"{'Chris' if m.role == 'user' else (m.author or 'Verdell')}: {m.content}"
                                  for m in messages)
        memories = self.store.memories(session.project_id)
        canon = self.app.context.canon_text(session.project_id, transcript[-2000:])
        message = "\n\n".join(part for part in [
            f"Project: {project.title}",
            ("Canon (accepted truth kept separately; never add it again as memory):\n" + canon) if canon else "",
            "Current memory:\n" + ("\n".join(f"- {m.id} [{m.kind}] {m.text}" for m in memories) or "- (empty)"),
            "Current practices:\n" + ("\n".join(f"- {p.id}: {p.title}" for p in self.practices.store.list(session.project_id))
                                     or "- (none)"),
            context,
            "Transcript:\n" + transcript[-24000:],
        ] if part)
        try:
            text, route = self.app.runner.complete_once(scope_key=f"consolidate-{session.id}",
                                                        system_prompt=CONSOLIDATION_PROMPT, message=message,
                                                        project_id=session.project_id, timeout=120)
        except Exception as exc:
            log.warning("consolidating %s failed: %s", session.id, exc)
            self.store.set_session_outcome(session.id, summary="", consolidation={"error": str(exc)[:300]})
            return
        from ..application.proposals import extract_json_object
        data = extract_json_object(text) or {}
        applied = self.apply_operations(session, data.get("operations") or [], memories)
        self.store.set_session_outcome(session.id, title=" ".join(str(data.get("title") or "").split())[:80],
                                       summary=" ".join(str(data.get("summary") or "").split())[:900],
                                       consolidation={"applied": applied, "model": route.get("model", "")})

    def apply_operations(self, session, operations: list, memories) -> list[dict]:
        """Validate and apply the model's suggested memory changes. Code decides what is allowed: unknown ids,
        unknown kinds, empty text, duplicates and pinned entries are refused; nothing is ever deleted."""
        known = {m.id: m for m in memories}
        source = {"session_id": session.id, "by": "consolidation"}
        applied = []
        suggested = 0
        for op in operations[:8]:
            if not isinstance(op, dict):
                continue
            pointers = [str(i) for i in (op.get("materials") or []) if isinstance(i, str)][:6]
            op_source = source
            if pointers and getattr(self.app, "materials", None) is not None:
                kept = [i for i in pointers if _in_project(self.app, i, session.project_id)]
                op_source = {**source, "materials": kept} if kept else source
            kind = str(op.get("op") or "").lower()
            text = " ".join(str(op.get("text") or "").split())[:600]
            why = " ".join(str(op.get("why") or "").split())[:300]
            target = known.get(str(op.get("id") or ""))
            memory_kind = str(op.get("kind") or (target.kind if target else "discovery"))
            if memory_kind not in MEMORY_KINDS:
                memory_kind = "discovery"
            if kind == "add" and text:
                if any(m.text.casefold() == text.casefold() for m in known.values()):
                    continue
                made = self.store.add_memory(project_id=session.project_id, kind=memory_kind, text=text, why=why,
                                             source=op_source)
                self._point(made, op_source)
                known[made.id] = made
                applied.append({"op": "add", "id": made.id, "text": text, "kind": memory_kind})
            elif kind in ("update", "supersede") and target is not None and text and not target.pinned:
                carried = op_source if op_source is not source else (
                    {**source, "materials": target.source["materials"]} if (target.source or {}).get("materials")
                    else source)
                made = self.store.add_memory(project_id=session.project_id, kind=memory_kind, text=text,
                                             why=why or ("Updated" if kind == "update" else "No longer true"),
                                             source=carried, replaces=target.id)
                self._point(made, carried)
                applied.append({"op": kind, "id": made.id, "replaces": target.id, "text": text, "kind": memory_kind})
            elif kind == "canon" and text and suggested < 2:
                # Canon is accepted by Chris (or the Collective on his word), never written by consolidation.
                if any(e.title.casefold() == text[:160].casefold() or e.content.casefold() == text.casefold()
                       for e in self.app.canon.list(session.project_id)
                       + self.app.canon.list(session.project_id, "proposed")):
                    continue
                entry = self.app.canon.add(project_id=session.project_id, title=text[:80], content=text,
                                           category="Direction", status="proposed",
                                           proposed_by="verdell:consolidation")
                self.app.attention.raise_item(kind="canon", title=f"Make Canon: {entry.title}", needs_user=True,
                                              detail=f"Verdell suggests, from the session “{session.title}”: {text}"
                                                     + (f" ({why})" if why else ""),
                                              project_id=session.project_id, dedupe_key=f"canon:{entry.id}",
                                              payload={"canon_id": entry.id,
                                                       "materials": list(op_source.get("materials", []))})
                for artifact_id in op_source.get("materials", []):
                    # Canon about a material keeps a pointer to it, like memory does.
                    self.app.materials.store.link(artifact_id=artifact_id, project_id=session.project_id,
                                                  subject_kind="canon", subject_id=entry.id, relation="remembered",
                                                  actor="system:consolidation")
                suggested += 1
                applied.append({"op": "canon", "id": entry.id, "text": text, "kind": "canon"})
            elif kind == "practice" and str(op.get("method") or "").strip():
                # The session's lesson, applied by the same code as any other practice, with the session as source.
                evidence = [{"kind": "session", "ref": session.id, "note": session.title}] + [
                    {"kind": e.kind, "ref": e.id, "passed": e.passed, "note": e.title}
                    for e in self.app.evidence.for_project(session.project_id, since=session.started_at)]
                made = self.practices.apply(
                    {"project_id": session.project_id, "source": "consolidation", "evidence": evidence,
                     "provenance": {"session_id": session.id}, "materials": op_source.get("materials", [])},
                    {"op": "add", "practice": op})
                if made:
                    applied.append({"op": "practice", "id": made[0].id, "text": made[0].title, "kind": "practice"})
            elif kind == "demote" and target is not None and not target.pinned:
                self.store.set_memory(target.id, status=DEMOTED)
                applied.append({"op": "demote", "id": target.id, "text": target.text, "kind": target.kind})
        return applied

    def _point(self, memory, source: dict) -> None:
        if source.get("materials"):
            self.app.materials.remembered(memory.id, memory.project_id, source["materials"])

    def _later(self, fn) -> None:
        if self.run_inline:
            fn()
            return

        def run():
            try:
                fn()
            except Exception:
                log.exception("Project Brain background step failed")

        threading.Thread(target=run, name="verdell-brain", daemon=True).start()


def _decision(item) -> dict:
    return {"id": item.id, "kind": item.kind, "title": item.title, "response": item.response,
            "at": item.resolved_at}


def _material_ids(memory) -> str:
    ids = (memory.source or {}).get("materials") or []
    return f" (material {', '.join(ids)})" if ids else ""


def _in_project(app, artifact_id: str, project_id: str) -> bool:
    try:
        return app.ledger.get(artifact_id).project_id == project_id
    except LookupError:
        return False
