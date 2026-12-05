"""Project Time Machine: how a project got to where it is, answered from its own durable records.

Verdell already keeps what a project knows (the Brain, Practice Memory, Canon), what it showed (evidence), what it
made (materials) and what was done (LAB turns, checkpoints). The history index (:mod:`.events`) orders all of it and
keeps the moments that records overwrite (a memory set aside, a change put back, an experiment kept). This service
answers questions over that history:

- **what changed** with something, or in a window ("what happened since yesterday?");
- **why** something is the way it is: requirement, decision, implementation, proof, later correction, with the
  recorded reason, or the plain statement that the reason was not recorded;
- **what came before** a current practice or decision, what was rejected, and why;
- **when** something became current, and what evidence came with it;
- **what was true at a time**: a snapshot rebuilt from versions, supersession links and status events, never
  today's state shown next to an old checkpoint;
- **where a material came from**, and what the project looked like when it was made.

Deterministic retrieval decides what is true. A capable model may only phrase a "why" from the records it is given,
and its answer is dropped if it cites anything else. The fast decision layer is asked, in the shadow, what kind of
question an ambiguous one is. Nothing here changes project knowledge; putting code back is :mod:`.restore`.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import time

from ..brain.practice_control import terms as _words
from ..identity import VERDELL_ID
from . import events as ev
from . import when as when_mod
from .events import EXACT, HEADLINE, ORDINARY, EventStore, clean

log = logging.getLogger("verdell.history")


def terms(text: str) -> set[str]:
    """Salient words, with hyphenated and file-style names split: "sprite-sheet" and player_movement.gd count as
    their parts."""
    return _words(re.sub(r"[-_/.]+", " ", text or ""))


#: Words that shape a history question but are not its subject.
_SCAFFOLD = terms("""what changed happened happen why did does is was were when become became becomes current
currently replace replaced replacing try tried use used before after prior previous old approach method technique way
the with about this that these then true project code state version put back restore revert roll yesterday
today since last week ago morning night reason recorded know decided decision decisions practice practices anything
earlier originally first time during happening going thing things stuff it work worked working did done we our us
monday tuesday wednesday thursday friday saturday sunday hour hours day days recently lately""")
_BOILERPLATE_WHY = {"", "told by chris", "updated", "corrected by chris", "no longer true",
                    "recovered with remember and kept by chris"}
_REASON = re.compile(r"\b(?:because|so that|so we|since|to avoid|otherwise|in order to|the reason|due to|caused by|"
                     r"kept (?:breaking|failing)|was (?:breaking|failing|wrong|unreliable))\b", re.I)

INTENTS = ("restore", "said", "material", "why", "when", "before", "state_at", "changed")
_PATTERNS = {
    "restore": re.compile(r"\b(?:put|roll|revert|restore|reset)\b[^.?!]*\b(?:back|before|version|to how|"
                          r"to where|state)\b|^\s*(?:please\s+)?(?:restore|revert|undo)\b", re.I),
    "said": re.compile(r"\bwhat did (\w+(?: \w+)?) (?:say|think|suggest|recommend|find|report)\b", re.I),
    "why": re.compile(r"^\s*why\b|\bwhy (?:did|do|does|is|are|was|were|has|have)\b|\bwhat(?:'s| is| was) the reason\b|"
                      r"\bhow come\b|\bwhat led to\b", re.I),
    "when": re.compile(r"^\s*when (?:did|was|were|do)\b", re.I),
    "before": re.compile(r"\bwhat did we (?:try|use|do|have) (?:before|instead)\b|\bbefore (?:the |this |that )?"
                         r"(?:current|this|that|now)\b|\bprevious (?:approach|method|version|way|technique)\b|"
                         r"\b(?:old|earlier|original) (?:approach|method|way|technique|version)\b|"
                         r"\bwhat (?:was|did we have) before\b|\bwhat came before\b", re.I),
    "state_at": re.compile(r"\bwhat (?:was|were) (?:true|current|the (?:state|decisions?|canon|practices?|plan))\b|"
                           r"\b(?:decisions?|practices?|canon) (?:were )?current\b|\bshow me the project\b|"
                           r"\bthe project (?:at|as of|before|on|when)\b|\bwhat did we know\b|\bcurrent when\b|"
                           r"\bas (?:it|things) stood\b", re.I),
    "material": re.compile(r"\bwhat was (?:happening|going on)\b|\bwho (?:made|produced|created)\b|"
                           r"\bwhere did (?:this|that|it) come from\b|\bwhat produced\b|\bhow was (?:this|it) made\b",
                           re.I),
    "changed": re.compile(r"\bwhat (?:changed|happened|has changed|have we done)\b|\bcatch me up\b|\brecap\b|"
                          r"\bsince\b", re.I),
}
_MATERIAL_ID = re.compile(r"\bart_[0-9a-f]{8,}\b")
_THIS_MATERIAL = re.compile(r"\bthis (?:screenshot|image|capture|file|material|evidence|render|picture|video|sheet)\b",
                            re.I)

#: Event kinds that are about code reaching (or leaving) the real folder, and what the folder looked like after.
CODE_KINDS = ("work.proven", "work.unproven", "work.changed", "experiment.kept", "change.undone", "change.redone",
              "restore.performed", "restore.undone")
_ROLE = {"work.requested": "request", "needs_you.raised": "question", "needs_you.resolved": "your answer",
         "memory.added": "knowledge", "memory.replaced": "correction", "memory.corrected": "correction",
         "memory.set_aside": "set aside", "memory.restored": "brought back", "practice.captured": "practice",
         "practice.improved": "correction", "practice.corrected": "correction", "practice.avoid_recorded": "rejected",
         "practice.set_aside": "set aside", "canon.accepted": "canon", "canon.retired": "correction",
         "canon.edited": "correction", "work.proven": "implementation", "work.unproven": "implementation",
         "work.changed": "implementation", "experiment.kept": "implementation", "experiment.set_aside": "rejected",
         "change.undone": "correction", "proof.passed": "proof", "proof.failed": "proof", "work.shown": "proof",
         "work.not_shown": "proof", "evidence.shown": "proof", "review.accepted": "proof",
         "review.rejected": "rejected", "restore.performed": "correction", "member.contributed": "contribution",
         "provider.fallback": "routing", "provider.unavailable": "routing",
         "practice.promoted": "practice", "practice.reused": "practice", "practice.narrowed": "correction",
         "practice.retired": "set aside", "scheduled.created": "schedule", "scheduled.ran": "schedule",
         "scheduled.resumed": "schedule", "scheduled.completed": "schedule", "scheduled.blocked": "question",
         "scheduled.cancelled": "set aside", "scheduled.expired": "schedule"}


class TimeMachine:
    def __init__(self, app) -> None:
        self.app = app
        self.events = EventStore(app.db)
        from .restore import Restorer
        self.restore = Restorer(app, self)

    # ── the index, filled for records older than it ──────────────────────────
    def ensure_backfilled(self, project_id: str) -> None:
        """Index what happened before the history index existed, once per project, from the records themselves.
        Creation times are immutable, so those events are exact. A status change older than the index is known only
        from a mutable ``updated_at``: it is marked approximate."""
        key = f"backfilled:{project_id}"
        if self.events.meta(key):
            return
        from .backfill import backfill
        try:
            backfill(self.app, project_id, self.events.capture_since())
        except Exception:
            log.exception("indexing earlier history of %s failed", project_id)
            return
        self.events.set_meta(key, repr(time.time()))

    # ── reading ──────────────────────────────────────────────────────────────
    def timeline(self, project_id: str, *, since: float | None = None, until: float | None = None,
                 min_weight: int = ORDINARY, limit: int = 40, actor: str = "human:chris", system: str = "") -> dict:
        """What happened, in order, as a person would tell it: one line per piece of work, not per step."""
        self._project(project_id)
        self.ensure_backfilled(project_id)
        found = self._visible(self.events.list(project_id, since=since, until=until, min_weight=min_weight),
                              project_id, actor, system)
        items = _collapse(found)
        return {"events": [self._view(e, extra) for e, extra in items[-limit:]], "more": max(0, len(items) - limit)}

    def event(self, event_id: str, *, actor: str = "human:chris", system: str = "") -> dict:
        """One event with how Verdell knows it: the record it points at, related records, and what was current."""
        event = self.events.get(event_id)
        if not self._visible([event], event.project_id, actor, system):
            raise PermissionError("That is not something you can see.")
        out = self._view(event)
        out["provenance"] = self._provenance([event], event.project_id, actor, system)
        out["record"] = self._record(event, actor=actor, system=system)
        related = [e for e in self._related(event) if e.id != event.id]
        out["related"] = [self._view(e) for e in self._visible(related, event.project_id, actor, system)][:12]
        out["restorable"] = self.restore.points_of(event)
        return out

    def ask(self, project_id: str, question: str, *, material_id: str = "", actor: str = "human:chris",
            system: str = "", now: float | None = None, synthesize: bool = True) -> dict:
        """Answer a question about the project's history, with how Verdell knows."""
        project = self._project(project_id)
        self.ensure_backfilled(project_id)
        now = now or time.time()
        question = " ".join((question or "").split())[:2000]
        read = self.read_question(question, now=now, material_id=material_id)
        self._shadow_intent(project, question, read)
        compact = self._compact(project_id)
        handler = {"restore": self._ask_restore, "said": self._ask_said, "material": self._ask_material,
                   "why": self._ask_why, "when": self._ask_when, "before": self._ask_before,
                   "state_at": self._ask_state_at}.get(read["intent"], self._ask_changed)
        answer = handler(project_id, read, now=now, actor=actor, system=system, synthesize=synthesize)
        answer.setdefault("events", [])
        answer.setdefault("provenance", [])
        answer.setdefault("caveats", [])
        limit = 3 if compact else 8
        if len(answer["events"]) > limit:
            answer["more"] = answer.get("more", 0) + len(answer["events"]) - limit
            answer["events"] = answer["events"][-limit:] if read["intent"] == "changed" and not compact else \
                _most_important(answer["events"], limit)
        answer.setdefault("more", 0)
        if compact:
            answer["answer"] = _short(answer.get("answer", ""))
        return {"question": question, "intent": read["intent"], "subject": read["subject_text"],
                "window": read["window_label"], "compact": compact, **answer}

    # ── reading a question ───────────────────────────────────────────────────
    def read_question(self, question: str, *, now: float, material_id: str = "") -> dict:
        window = when_mod.read(question, now)
        found = [name for name in INTENTS if name in _PATTERNS and _PATTERNS[name].search(question)]
        material = material_id or next(iter(_MATERIAL_ID.findall(question)), "")
        if material and "material" not in found and not ({"restore", "state_at", "why"} & set(found)):
            found.insert(0, "material")
        if material_id and _THIS_MATERIAL.search(question) and "state_at" not in found and "restore" not in found \
                and "material" not in found:
            found.insert(0, "material")
        if window and "state_at" not in found and re.search(r"\bwhat (?:was|were) (?:true|current)\b", question, re.I):
            found.append("state_at")
        intent = next((name for name in INTENTS if name in found), "changed")
        rest = question
        if window and window.matched:
            rest = rest.replace(window.matched, " ")
        subject = sorted(terms(rest) - _SCAFFOLD)
        shown = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", rest) if terms(w) & set(subject)]
        said = _PATTERNS["said"].search(question)
        anchor = re.search(r"\b(before|after)\s+(?!(?:the |this |that )?(?:current|now)\b)(.+?)(?:[?.!]|$)", question,
                           re.I)
        return {"intent": intent, "matched": found, "ambiguous": not found or len(set(found) - {"changed"}) > 1,
                "window": window, "window_label": window.label if window else "", "subject": subject,
                "subject_text": " ".join(dict.fromkeys(shown)) or " ".join(subject), "material_id": material,
                "who": said.group(1) if said else "", "anchor": (anchor.group(1).lower(), anchor.group(2))
                if anchor else None, "text": question}

    def _shadow_intent(self, project, question: str, read: dict) -> None:
        """Ask the fast decision layer what kind of question this is, when the rule is unsure. Recorded for
        calibration only: the rule's reading is what runs."""
        if not read["ambiguous"]:
            return
        from ..steering.engine import safely
        engine = getattr(self.app, "decisions", None)
        verdict = safely(engine, "history_intent", {"project": project.title, "question": question},
                         origin="history.ask", project_id=project.id, subject=question[:120],
                         authority={"intent": read["intent"]})
        if engine is not None and verdict.ref:
            key = {"why": "asks_why", "restore": "asks_restore", "state_at": "asks_state_at",
                   "before": "asks_before"}.get(read["intent"], "asks_what_changed")
            engine.record(verdict, key, acted=False, acted_by="rule", authority=read["intent"])

    # ── what changed ─────────────────────────────────────────────────────────
    def _ask_changed(self, project_id, read, *, now, actor, system, **_) -> dict:
        window = read["window"]
        if read["subject"]:
            found = self.matching(project_id, read["subject"], since=window.since if window else None,
                                  until=window.until if window else None, actor=actor, system=system)
            found = [e for e in found if e.weight >= ORDINARY and not e.kind.startswith("session.")]
            # A piece of work that matched is told whole (what was asked, how it ended), even where only one of its
            # steps named the subject.
            turns = {e.refs["turn_id"] for e in found if e.refs.get("turn_id")}
            whole = [e for turn in turns for e in self.events.mentioning(project_id, "turn_id", turn)
                     if e.weight >= ORDINARY and (not window or (window.since is None or e.at >= window.since)
                                                  and (window.until is None or e.at <= window.until))]
            found = sorted({e.id: e for e in [*found, *self._visible(whole, project_id, actor, system)]}.values(),
                           key=lambda e: e.order)
            if not found:
                return {"answer": f"Nothing in this project's history mentions {read['subject_text']}"
                                  + (f" {window.label}." if window else ".")}
        else:
            found = self._visible(self.events.list(project_id, since=window.since if window else now - 86400 * 2,
                                                   until=window.until if window else None, min_weight=ORDINARY),
                                  project_id, actor, system)
            if not found:
                return {"answer": f"Nothing happened in this project {window.label if window else 'lately'}."}
        items = _collapse(found)
        views = [self._view(e, extra, now=now) for e, extra in items]
        headline = [v for v in views if v["weight"] >= HEADLINE] or views
        where = f" {window.label}" if window else ""
        about = f" with {read['subject_text']}" if read["subject"] else ""
        lead = f"{len(items)} thing{'s' if len(items) != 1 else ''} happened{about}{where}"
        latest = headline[-1]
        answer = f"{lead}. Most recent that mattered: {latest['summary']} ({latest['when']})."
        return {"answer": answer, "events": views, "provenance": self._provenance(found, project_id, actor, system),
                "next_step": self._next_step(project_id, [e for e, _ in items]), **self._precision(found)}

    # ── why ──────────────────────────────────────────────────────────────────
    def _ask_why(self, project_id, read, *, now, actor, system, synthesize=True) -> dict:
        if not read["subject"]:
            return {"answer": "Say what you want the reason for, e.g. “why does Show Me run off-screen?”"}
        found = self.matching(project_id, read["subject"], actor=actor, system=system)
        if not found:
            return {"answer": f"Nothing in this project's history mentions {read['subject_text']}, so there is no "
                              "recorded reason."}
        chain, reasons = [], []
        for event in found:
            role = _ROLE.get(event.kind)
            if role is None:
                continue
            record = self._record(event, actor=actor, system=system)
            for reason in _reasons(event, record):
                if reason not in [r["text"] for r in reasons]:
                    reasons.append({"text": reason, "event": event.id, "at": event.at, "kind": event.kind})
            chain.append((event, role))
        # One step further along the recorded reasons: a decision's "why" names the problem that led to it (a
        # discovery or constraint recorded earlier), even where that record never names the subject.
        reason_words = set().union(*(terms(r["text"]) for r in reasons)) - _SCAFFOLD if reasons else set()
        if reason_words:
            seen = {e.id for e, _ in chain}
            latest = max(e.at for e, _ in chain)
            for event in self._visible(self.events.search(project_id, sorted(reason_words), limit=60), project_id,
                                       actor, system):
                if event.id in seen or event.at > latest or \
                        event.refs.get("memory_kind") not in ("discovery", "constraint", "thread"):
                    continue
                if len(reason_words & terms(self.events.text_of(event.id))) >= 2:
                    chain.append((event, "problem"))
            chain.sort(key=lambda item: item[0].order)
        chain = _dedupe_chain(chain)
        archived = []
        if not reasons:
            # Durable records say what happened but not why: an archived session may hold the rationale. It is cited
            # as a passage, never offered as old chat to browse.
            archived = self._archived_reasons(project_id, read["subject"])
        views = [{**self._view(e, now=now), "role": role} for e, role in chain]
        provenance = self._provenance([e for e, _ in chain], project_id, actor, system)
        for passage in archived:
            provenance.append({"kind": "archived_session", "id": passage["session_id"], "at": passage["at"],
                               "label": f"Archived session “{passage['session']}” ({passage['who']})",
                               "excerpt": passage["text"]})
        if reasons:
            answer = "Recorded reason" + ("s" if len(reasons) > 1 else "") + ": " + " ".join(
                _sentence(r["text"]) for r in reasons[:3])
        elif archived:
            answer = ("No decision or practice records the reason, but an archived session does: "
                      f"“{archived[0]['text']}” ({archived[0]['who']}, {when_mod.when(archived[0]['at'], now)}).")
        else:
            answer = ("The reason was not recorded. The records show what happened, not why: "
                      + "; ".join(v["summary"] for v in views[-3:]) + ".")
        result = {"answer": answer, "events": views, "provenance": provenance,
                  "reason_recorded": bool(reasons or archived), **self._precision([e for e, _ in chain])}
        if synthesize and len(chain) >= 3 and len({role for _, role in chain}) >= 2:
            phrased = self._synthesize_why(project_id, read["text"], chain, reasons, archived)
            if phrased:
                result["answer"], result["synthesized"] = phrased, True
        return result

    def _archived_reasons(self, project_id: str, subject: list[str]) -> list[dict]:
        hits = self.app.brain.store.search_archive(project_id, " ".join(subject), limit=12)
        sessions = {s.id: s for s in self.app.brain.store.sessions(project_id, limit=200)}
        out = []
        for hit in hits:
            text = " ".join(hit["content"].split())
            if not _REASON.search(text) or len(terms(text) & set(subject)) < max(1, (len(subject) + 1) // 2):
                continue
            sentence = next((s for s in re.split(r"(?<=[.!?])\s+", text)
                             if _REASON.search(s) and terms(s) & set(subject)), text)
            session = sessions.get(hit["session_id"])
            out.append({"session_id": hit["session_id"], "session": session.title if session else "an earlier session",
                        "at": hit["at"], "who": "Chris" if hit["role"] == "user" else "Verdell",
                        "text": clean(sentence, 400)})
            if len(out) >= 2:
                break
        return out

    def _synthesize_why(self, project_id, question, chain, reasons, archived) -> str:
        """A capable model phrases the explanation from the records it is given, nothing else. Its answer is used
        only if every record it cites is one it was given."""
        records = []
        for event, role in chain[-14:]:
            records.append(f"[{event.id}] {role} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(event.at))}"
                           f"{' (approximate time)' if event.precision != EXACT else ''}: {event.summary}")
        for reason in reasons[:6]:
            records.append(f"[{reason['event']}] recorded reason: {reason['text']}")
        for passage in archived:
            records.append(f"[{passage['session_id']}] archived session passage ({passage['who']}): {passage['text']}")
        allowed = {e.id for e, _ in chain} | {p["session_id"] for p in archived}
        message = "Question: " + question + "\n\nProject records, oldest first:\n" + "\n".join(records)
        if not reasons and not archived:
            message += "\n\nNo record states the reason. Say that the reason was not recorded."
        try:
            text, _route = self.app.runner.complete_once(
                scope_key=f"history-why-{project_id}-{int(time.time() * 1000)}", system_prompt=WHY_PROMPT,
                message=message, project_id=project_id, role="planning", timeout=90)
        except Exception as exc:
            log.info("history synthesis unavailable: %s", exc)
            return ""
        from ..application.proposals import extract_json_object
        data = extract_json_object(text) or {}
        answer = " ".join(str(data.get("answer") or "").split())
        cites = [str(c) for c in data.get("cites") or []]
        if not answer or not cites or any(c not in allowed for c in cites):
            return ""
        if not reasons and not archived and "not recorded" not in answer.lower():
            answer += " The reason itself was not recorded."
        return clean(answer, 900)

    # ── what came before ─────────────────────────────────────────────────────
    def _ask_before(self, project_id, read, *, now, actor, system, **_) -> dict:
        practices = self.app.brain.practices.store.list(project_id, status=None)
        subject = set(read["subject"])
        scored = sorted(((len(subject & terms(p.index_text())), p) for p in practices if p.kind == "method"),
                        key=lambda s: (-s[0], -s[1].created_at))
        current = next((p for score, p in scored if score and p.status == "active"), None)
        if current is None:
            current = next((p for score, p in scored if score), None)
        if current is not None:
            return self._practice_lineage(project_id, current, now=now, actor=actor, system=system)
        memories = [m for m in self.app.brain.store.memories(project_id, status=None)
                    if subject and len(subject & terms(m.text + " " + m.why)) >= max(1, (len(subject) + 1) // 2)]
        latest = max((m for m in memories if m.status == "active"), key=lambda m: m.created_at, default=None)
        if latest is not None and latest.replaces:
            chain = _memory_chain(self.app.brain.store, latest)
            views = [self._view(e, now=now) for e in self._creation_events("memory", [m.id for m in chain])]
            lines = [f"{m.text} ({'current' if m.status == 'active' else m.status}, since "
                     f"{when_mod.when(m.created_at, now)})" + (f" — {m.why}" if m.why.lower() not in _BOILERPLATE_WHY
                                                               else "") for m in chain]
            return {"answer": "Before the current one: " + " ← ".join(lines[1:]) + ".", "events": views,
                    "versions": [{"id": m.id, "text": m.text, "status": m.status, "since": m.created_at}
                                 for m in chain],
                    "provenance": self._provenance(self._creation_events("memory", [m.id for m in chain]),
                                                   project_id, actor, system)}
        tried = [e for e in self.matching(project_id, read["subject"], actor=actor, system=system)
                 if e.kind in ("experiment.set_aside", "change.undone", "practice.avoid_recorded", "memory.set_aside",
                               "memory.replaced", "review.rejected", "proposal.set_aside")]
        if tried:
            views = [self._view(e, now=now) for e in tried]
            return {"answer": "Tried and set aside before: " + "; ".join(v["summary"] for v in views[-4:]) + ".",
                    "events": views, "provenance": self._provenance(tried, project_id, actor, system)}
        return {"answer": f"Nothing earlier is recorded for {read['subject_text'] or 'that'}: no older version, "
                          "no set-aside approach."}

    def _practice_lineage(self, project_id, current, *, now, actor, system) -> dict:
        store = self.app.brain.practices.store
        chain, seen, cursor = [], set(), current
        while cursor is not None and cursor.id not in seen:
            seen.add(cursor.id)
            chain.append(cursor)
            try:
                cursor = store.get(cursor.replaces) if cursor.replaces else None
            except LookupError:
                cursor = None
        all_practices = store.list(project_id, status=None)
        avoid = [p for p in all_practices if p.kind == "avoid" and p.related.get("replacement") in seen | {
            q.replaced_by for q in chain}]
        chain_ids = [p.id for p in chain]
        events = self._creation_events("practice", chain_ids + [p.id for p in avoid])
        oldest_first = list(reversed(chain))
        versions = []
        for index, practice in enumerate(oldest_first, 1):
            until = next((q.created_at for q in oldest_first[index:index + 1]), None)
            new_evidence = [e for e in practice.evidence if e not in (oldest_first[index - 2].evidence
                                                                        if index > 1 else ())]
            versions.append({"version": index, "id": practice.id, "title": practice.title,
                             "method": practice.body.get("method", "")[:400], "why": practice.body.get("why", ""),
                             "status": practice.status, "current_from": practice.created_at, "current_until": until,
                             "evidence": self._evidence_words(new_evidence, project_id, actor, system)})
        rejected = []
        for practice in [*oldest_first, *avoid]:
            for item in practice.body.get("avoid") or []:
                entry = {"do_not": item.get("do_not", ""), "because": item.get("because", "")}
                if entry["do_not"] and entry not in rejected:
                    rejected.append(entry)
        parts = []
        if len(versions) > 1:
            parts.append("Before “" + versions[-1]["title"] + "” (current since "
                         + when_mod.when(versions[-1]["current_from"], now) + "): "
                         + "; ".join(f"v{v['version']} “{v['title']}” ({when_mod.when(v['current_from'], now)}"
                                     f"{' – ' + when_mod.when(v['current_until'], now) if v['current_until'] else ''})"
                                     for v in versions[:-1]) + ".")
        else:
            parts.append(f"“{versions[0]['title']}” is the first recorded version of this technique.")
        if rejected:
            parts.append("Rejected: " + "; ".join(f"{r['do_not']}" + (f" — because {r['because']}" if r["because"]
                                                                       else "") for r in rejected[:3]) + ".")
        return {"answer": " ".join(parts), "versions": versions, "rejected": rejected,
                "events": [self._view(e, now=now) for e in events],
                "provenance": self._provenance(events, project_id, actor, system)}

    # ── when did it become current ───────────────────────────────────────────
    def _ask_when(self, project_id, read, *, now, actor, system, **_) -> dict:
        subject = set(read["subject"])
        if not subject:
            return {"answer": "Say what you mean, e.g. “when did the continuous-performance method become current?”"}
        practices = [p for p in self.app.brain.practices.store.list(project_id, status=None) if p.kind == "method"]
        best = max(practices, key=lambda p: (len(subject & terms(p.index_text())), p.created_at), default=None)
        if best is not None and subject & terms(best.index_text()):
            lineage = self._practice_lineage(project_id, best, now=now, actor=actor, system=system)
            # "When did X become current" is the first version where X was true, not the latest refinement of it.
            fit = len(subject & terms(best.index_text()))
            store = self.app.brain.practices.store
            index = next(i for i, v in enumerate(lineage["versions"])
                         if len(subject & terms(store.get(v["id"]).index_text())) >= fit)
            version = lineage["versions"][index]
            replaced = lineage["versions"][index - 1] if index > 0 else None
            answer = (f"“{version['title']}” became current {when_mod.when(version['current_from'], now)}"
                      + (f", replacing “{replaced['title']}”" if replaced else "") + "."
                      + (" Evidence then: " + "; ".join(version["evidence"]) + "." if version["evidence"] else "")
                      + (f" Refined since: “{lineage['versions'][-1]['title']}”." if index < len(lineage["versions"]) - 1
                         else "")
                      + (" It is no longer current." if best.status != "active" else ""))
            return {**lineage, "answer": answer}
        found = [e for e in self.matching(project_id, read["subject"], actor=actor, system=system)
                 if e.kind in ("memory.added", "memory.replaced", "memory.corrected", "canon.accepted", "work.proven",
                               "experiment.kept", "work.changed", "restore.performed")]
        if not found:
            return {"answer": f"Nothing in this project's history records {read['subject_text']} becoming current."}
        first = found[0]
        views = [self._view(e, now=now) for e in found]
        return {"answer": f"First recorded {views[0]['when']}: {first.summary}."
                          + (f" Latest: {views[-1]['summary']} ({views[-1]['when']})." if len(found) > 1 else ""),
                "events": views, "provenance": self._provenance(found, project_id, actor, system),
                **self._precision(found)}

    # ── what was true then ───────────────────────────────────────────────────
    def _ask_state_at(self, project_id, read, *, now, actor, system, **_) -> dict:
        point, label, anchor_event = None, "", None
        if read["material_id"]:
            card = self._material(project_id, read["material_id"], actor, system)
            if card is None:
                return {"answer": "That material is not one you can see in this project."}
            point, label = card["created_at"], f"when {card['name']} was made"
        elif read["anchor"] and read["subject"]:
            anchor_event = self._anchor(project_id, read, actor=actor, system=system)
            if anchor_event is None:
                return {"answer": f"I couldn't find {read['anchor'][1]!r} in this project's history."}
            point = anchor_event.at - 0.001 if read["anchor"][0] == "before" else anchor_event.at
            label = f"{read['anchor'][0]} “{anchor_event.summary}”"
        elif read["window"]:
            point, label = read["window"].point, f"as of the end of {read['window'].label}" \
                if read["window"].until and read["window"].until < now - 60 else read["window"].label
        else:
            return {"answer": "Say when, e.g. “what was true last Tuesday?” or “the project before the landing "
                              "change”."}
        snap = self.snapshot(project_id, point, actor=actor, system=system, now=now)
        if anchor_event is not None and read["anchor"][0] == "before" and anchor_event.refs.get("checkpoint"):
            snap["code"] = {**self.restore.describe(project_id, anchor_event.refs["checkpoint"], now=now),
                            "from": f"the checkpoint taken just before “{anchor_event.summary}”"}
        counts = [f"{len(snap['decisions'])} decision{'s' if len(snap['decisions']) != 1 else ''}",
                  f"{len(snap['practices'])} practice{'s' if len(snap['practices']) != 1 else ''}",
                  f"{len(snap['canon'])} Canon entr{'ies' if len(snap['canon']) != 1 else 'y'}"]
        practice = f" Current technique: “{snap['practices'][0]['title']}”." if snap["practices"] else ""
        return {"answer": f"The project {label}: {', '.join(counts)}.{practice}", "snapshot": snap,
                "caveats": snap["caveats"], "provenance": snap.pop("provenance")}

    def snapshot(self, project_id: str, at: float, *, actor: str = "human:chris", system: str = "",
                 now: float | None = None) -> dict:
        """The project as it stood at ``at``, rebuilt from versions, supersession and status events. Anything that
        cannot be rebuilt exactly says so in ``caveats``."""
        self._project(project_id)
        self.ensure_backfilled(project_id)
        now = now or time.time()
        since = self.events.capture_since()
        caveats, provenance = [], []
        brain = self.app.brain.store
        memories = brain.memories(project_id, status=None)
        replaced_at = {m.replaces: m.created_at for m in memories if m.replaces}
        current = []
        for memory in memories:
            status, exact = self._status_at("memory", memory, at, replaced_at.get(memory.id), since)
            if status == "active":
                current.append(memory)
                if not exact:
                    caveats.append(f"Whether “{clean(memory.text, 60)}” was set aside by then is uncertain (its "
                                   "status changed before history was indexed).")
        decisions = [m for m in current if m.kind in ("decision", "constraint", "convention")]
        knowledge = [m for m in current if m.kind not in ("decision", "constraint", "convention", "thread")]
        threads = [m for m in current if m.kind == "thread"]
        store = self.app.brain.practices.store
        practices = store.list(project_id, status=None)
        replaced_practice = {}
        for practice in practices:
            if practice.replaces:
                replaced_practice[practice.replaces] = practice.created_at
        live = []
        for practice in practices:
            status, exact = self._status_at("practice", practice, at, replaced_practice.get(practice.id), since)
            if status == "active" and practice.kind == "method":
                live.append(practice)
                if not exact:
                    caveats.append(f"Whether the practice “{practice.title}” had been set aside by then is uncertain.")
        canon = []
        for entry in self.app.canon.list(project_id, None):
            status, exact = self._status_at("canon", entry, at, None, since)
            if status == "accepted":
                canon.append(entry)
                if not exact:
                    caveats.append(f"Canon “{entry.title}”: its status at that time is inferred.")
                if any(e.kind == "canon.edited" and e.at > at for e in self.events.for_ref("canon", entry.id)):
                    caveats.append(f"Canon “{entry.title}” was edited after that time; its wording then is not kept.")
        shown = [e for e in self.app.evidence.for_project(project_id, limit=300) if e.created_at <= at]
        proof = [e for e in shown if e.kind == "proof"][:3]
        evidence = [e for e in shown if e.kind != "proof"][:3]
        needs = [i for i in self._attention(project_id) if i["created_at"] <= at and
                 (not i["resolved_at"] or i["resolved_at"] > at)]
        materials = []
        for row in self.app.materials.store.for_project(project_id):
            card = self._material(project_id, row.artifact_id, actor, system)
            if card is None or card["created_at"] > at:
                continue
            replacement = card.get("replaced_by")
            if replacement:
                newer = self._material(project_id, replacement, actor, system)
                if newer is not None and newer["created_at"] <= at:
                    continue
            materials.append({k: card[k] for k in ("id", "name", "role", "family", "created_at")})
        objective = next((e for e in reversed(self.events.list(project_id, until=at,
                                                               kinds=("objective.set", "objective.cleared")))), None)
        objective = objective if objective is not None and objective.kind == "objective.set" else None
        session = next((s for s in self.app.brain.store.sessions(project_id, limit=500)
                        if s.started_at <= at <= s.ended_at), None)
        code = self.restore.code_at(project_id, at, now=now)
        if at < since:
            caveats.append("History before " + when_mod.when(since, now) + " was reconstructed from the records' own "
                           "timestamps; status changes from then are approximate.")
        if code is None:
            caveats.append("No checkpoint of the code exists at or before that time.")
        for memory in current:
            provenance.append({"kind": "memory", "id": memory.id, "at": memory.created_at,
                               "label": f"{memory.kind}: {clean(memory.text, 80)}"})
        for practice in live:
            provenance.append({"kind": "practice", "id": practice.id, "at": practice.created_at,
                               "label": f"practice: {practice.title}"})
        return {
            "at": at, "when": when_mod.when(at, now),
            "code": code,
            "canon": [{"id": e.id, "title": e.title, "since": e.created_at} for e in canon],
            "decisions": [{"id": m.id, "kind": m.kind, "text": m.text, "since": m.created_at} for m in decisions],
            "knowledge": [{"id": m.id, "kind": m.kind, "text": m.text, "since": m.created_at} for m in knowledge][:20],
            "threads": [{"id": m.id, "text": m.text, "since": m.created_at} for m in threads],
            "practices": [{"id": p.id, "title": p.title, "method": p.body.get("method", "")[:300],
                           "since": p.created_at} for p in sorted(live, key=lambda p: -p.created_at)],
            "proof": [{"id": e.id, "title": e.title, "verdict": e.verdict, "passed": e.passed, "at": e.created_at}
                      for e in proof],
            "evidence": [{"id": e.id, "kind": e.kind, "title": e.title, "verdict": e.verdict, "passed": e.passed,
                          "at": e.created_at} for e in evidence],
            "materials": materials[-10:],
            "needs_you": [{"id": i["id"], "title": i["title"]} for i in needs],
            "objective": (objective.summary if objective else None),
            "session": ({"id": session.id, "title": session.title} if session else None),
            "caveats": list(dict.fromkeys(caveats)), "provenance": provenance[:30],
        }

    def _status_at(self, ref_kind: str, record, at: float, replacement_at: float | None,
                   since: float) -> tuple[str, bool]:
        """A record's status at ``at`` and whether that is exact. Creation gives its first status; status events
        change it; a replacement created by then supersedes it."""
        if record.created_at > at:
            return "absent", True
        if replacement_at is not None and replacement_at <= at:
            return "superseded", True
        status, exact = ("proposed" if ref_kind == "canon" else "active"), True
        seen_status_event = False
        for event in self.events.for_ref(ref_kind, record.id):
            if event.at > at:
                break
            to = _STATUS_OF.get(event.kind) or (event.kind.split(".", 1)[1] if ref_kind == "canon" and event.kind in (
                "canon.accepted", "canon.proposed", "canon.retired", "canon.rejected") else None)
            if to:
                status, seen_status_event = to, True
                exact = event.precision == EXACT
        if not seen_status_event and record.status != status and record.updated_at <= at:
            # Changed before the index existed, and nothing says when: the last update is the best evidence.
            return record.status, record.updated_at >= since
        if not seen_status_event and record.status != status and record.updated_at > at and record.updated_at < since:
            return status, False
        return status, exact

    # ── materials ────────────────────────────────────────────────────────────
    def _ask_material(self, project_id, read, *, now, actor, system, **_) -> dict:
        if not read["material_id"]:
            return {"answer": "Which material? Open it and ask from there, or name it."}
        trace = self.trace(project_id, read["material_id"], actor=actor, system=system, now=now)
        return trace

    def trace(self, project_id: str, material_id: str, *, actor: str = "human:chris", system: str = "",
              now: float | None = None) -> dict:
        """Where a material came from: who made it, in which piece of work, what the project looked like then,
        what it supported and what replaced it. A material the asker may not read is not described at all."""
        self._project(project_id)
        self.ensure_backfilled(project_id)
        now = now or time.time()
        card = self._material(project_id, material_id, actor, system)
        if card is None:
            return {"answer": "That material is not one you can see in this project.", "refused": True}
        at = card["created_at"]
        made = {"by": card["by"]["name"], "at": at, "when": when_mod.when(at, now)}
        execution = None
        execution_id = (card.get("made_in") or {}).get("execution_id", "")
        if execution_id:
            try:
                record = self.app.executions.get(execution_id)
                segments = self.app.executions.segments(execution_id)
                model = next((s.get("actual_model") or s["route"].get("model", "") for s in reversed(segments)), "")
                execution = {"id": record.id, "title": record.title, "kind": record.kind, "state": str(record.state),
                             "model": model, "started": record.created_at, "by": self._name(record.member_id)}
            except LookupError:
                pass
        turn_id = (card.get("made_in") or {}).get("turn_id", "")
        work = None
        if not turn_id and execution_id and getattr(self.app, "lab", None) is not None:
            bound = self.app.lab.store.turn_for_execution(execution_id)
            turn_id = bound.id if bound is not None else ""
        if turn_id:
            try:
                turn = self.app.lab.store.turn(turn_id)
                parent = self.app.lab.store.turn(turn.parent_id) if turn.parent_id else None
                work = {"turn_id": turn.id, "asked": turn.text, "mode": turn.mode, "state": turn.state,
                        "about": (parent.proposal.get("title") or parent.text) if parent else None,
                        "verdict": (turn.evidence or {}).get("verdict")}
            except LookupError:
                pass
        related = self.events.mentioning(project_id, "turn_id", turn_id) if turn_id else []
        related += self.events.for_ref("material", material_id)
        supported = []
        for memory in self.app.brain.store.memories(project_id, status=None):
            if material_id in (memory.source or {}).get("materials", []):
                supported.append({"kind": memory.kind, "id": memory.id, "text": memory.text, "status": memory.status})
        for practice in self.app.brain.practices.store.list(project_id, status=None):
            if material_id in practice.source.get("materials", []):
                supported.append({"kind": "practice", "id": practice.id, "text": practice.title,
                                  "status": practice.status})
        for evidence in self.app.evidence.for_project(project_id, limit=500):
            if material_id in evidence.artifact_ids and not (turn_id and evidence.source == turn_id):
                supported.append({"kind": evidence.kind, "id": evidence.id,
                                  "text": f"{evidence.title} — {evidence.verdict}", "status": "evidence"})
        snap = self.snapshot(project_id, at, actor=actor, system=system, now=now)
        replaced_by = None
        if card.get("replaced_by"):
            newer = self._material(project_id, card["replaced_by"], actor, system)
            if newer is not None:
                replaced_by = {"id": newer["id"], "name": newer["name"], "at": newer["created_at"]}
        pieces = [f"{card['name']} was made {made['when']} by {made['by']}"]
        if work:
            pieces.append(f"when Chris asked “{work['asked']}”" + (f", after “{work['about']}”" if work["about"] else ""))
        if execution and execution.get("model"):
            pieces.append(f"(model {execution['model']})")
        tail = []
        if snap["practices"]:
            tail.append(f"current technique then: “{snap['practices'][0]['title']}”")
        if snap["proof"]:
            tail.append(f"last proof then: {snap['proof'][0]['verdict'] or snap['proof'][0]['title']}")
        if work and work.get("verdict"):
            tail.append(f"its verdict: {work['verdict']}")
        if supported:
            tail.append("it supports " + "; ".join(f"{s['kind']} “{clean(s['text'], 70)}”" for s in supported[:3]))
        if replaced_by:
            tail.append(f"replaced by {replaced_by['name']} {when_mod.when(replaced_by['at'], now)}")
        answer = " ".join(pieces) + "." + (" " + _sentence("; ".join(tail)) if tail else "")
        visible = self._visible(sorted({e.id: e for e in related}.values(), key=lambda e: e.order), project_id, actor,
                                system)
        return {"answer": answer, "material": {k: card[k] for k in ("id", "name", "role", "family", "created_at")},
                "made": made, "execution": execution, "work": work, "supported": supported, "replaced_by": replaced_by,
                "snapshot": {k: v for k, v in snap.items() if k != "provenance"},
                "caveats": snap["caveats"], "events": [self._view(e, now=now) for e in visible],
                "provenance": [{"kind": "material", "id": card["id"], "at": at, "label": f"material {card['name']}"},
                               *([{"kind": "execution", "id": execution["id"], "at": execution["started"],
                                   "label": f"execution “{execution['title']}”"}] if execution else []),
                               *self._provenance(visible, project_id, actor, system)]}

    # ── who said what ────────────────────────────────────────────────────────
    def _ask_said(self, project_id, read, *, now, actor, system, **_) -> dict:
        who = read["who"].lower()
        found = [e for e in self.events.list(project_id, kinds=("member.contributed",))
                 if who in (e.refs.get("name", "") or "").lower() or who in e.summary.lower()]
        cutoff = None
        if re.search(r"\bbefore (?:i|you|we) approved\b", read["text"], re.I):
            approvals = self.events.list(project_id, kinds=("proposal.approved",))
            if read["subject"]:
                approvals = [e for e in approvals if set(read["subject"]) & terms(self.events.text_of(e.id))] or approvals
            if approvals:
                cutoff = approvals[-1]
                found = [e for e in found if e.order < cutoff.order and
                         e.refs.get("turn_id") == cutoff.refs.get("turn_id")] or [e for e in found if
                                                                                 e.order < cutoff.order]
        if not found:
            return {"answer": f"Nothing {read['who']} said is recorded" + (" before that approval." if cutoff else ".")}
        views = []
        for event in found[-4:]:
            view = self._view(event, now=now)
            later = [e for e in self.events.for_ref("agent", event.ref_id)
                     if e.kind == "member.contributed" and e.order > event.order]
            if not later:
                # The agent's report is overwritten by its next contribution; only the latest one can be read whole.
                try:
                    view["said"] = clean(self.app.lab.agents.get(event.ref_id).report, 600)
                except (LookupError, AttributeError):
                    pass
            views.append(view)
        latest = views[-1]
        return {"answer": f"{read['who'].capitalize()}, {latest['when']}: {latest.get('said') or latest['summary']}",
                "events": views, "provenance": self._provenance(found[-4:] + ([cutoff] if cutoff else []), project_id,
                                                                actor, system)}

    # ── restore ──────────────────────────────────────────────────────────────
    def _ask_restore(self, project_id, read, *, now, actor, system, **_) -> dict:
        planned = self.restore.plan_from_words(project_id, read["text"], material_id=read["material_id"], now=now)
        return planned

    # ── shared retrieval ─────────────────────────────────────────────────────
    def matching(self, project_id: str, subject: list[str], *, since: float | None = None, until: float | None = None,
                 actor: str = "human:chris", system: str = "") -> list[ev.Event]:
        """Events about ``subject``, oldest first. An event matches when it shares at least half the subject's
        words (at least one), so unrelated history never comes back just because it is recent."""
        words = set(subject)
        if not words:
            return []
        need = max(1, (len(words) + 1) // 2)
        found = []
        for event in self.events.search(project_id, sorted(words), limit=400):
            if since is not None and event.at < since or until is not None and event.at > until:
                continue
            if len(words & terms(self.events.text_of(event.id))) >= need:
                found.append(event)
        return self._visible(sorted({e.id: e for e in found}.values(), key=lambda e: e.order), project_id, actor,
                             system)

    def _anchor(self, project_id: str, read: dict, *, actor: str, system: str):
        words = terms(read["anchor"][1]) - _SCAFFOLD
        found = [e for e in self.matching(project_id, sorted(words), actor=actor, system=system)
                 if e.weight >= ORDINARY]
        return found[0] if read["anchor"][0] == "before" and found else (found[-1] if found else None)

    def _visible(self, found, project_id: str, actor: str, system: str) -> list:
        """History never grants access: an event about a material the asker may not read is left out, and
        materials are removed from the refs of anything else."""
        out = []
        cache: dict[str, bool] = {}

        def ok(material_id: str) -> bool:
            if material_id not in cache:
                cache[material_id] = self.app.materials.readable(project_id, material_id, actor=actor,
                                                                 system=system)[0]
            return cache[material_id]

        for event in found:
            if event.project_id != project_id:
                continue
            if event.ref_kind == "material" and not ok(event.ref_id):
                continue
            materials = event.refs.get("materials")
            if materials:
                allowed = [m for m in materials if ok(m)]
                if len(allowed) != len(materials):
                    event = dataclasses.replace(event, refs={**event.refs, "materials": allowed})
            out.append(event)
        return out

    def _material(self, project_id: str, material_id: str, actor: str, system: str) -> dict | None:
        ok, _why = self.app.materials.readable(project_id, material_id, actor=actor, system=system)
        if not ok:
            return None
        try:
            card = self.app.materials.card(material_id)
        except LookupError:
            return None
        return card if card["project_id"] == project_id else None

    def _record(self, event, *, actor: str, system: str) -> dict | None:
        """The authoritative record an event points at, as a person reads it (never a workstation path)."""
        try:
            kind, rid = event.ref_kind, event.ref_id
            if kind == "memory":
                m = self.app.brain.store.memory(rid)
                return {"kind": m.kind, "text": m.text, "why": m.why, "status": m.status, "replaces": m.replaces}
            if kind == "practice":
                p = self.app.brain.practices.store.get(rid)
                return {"kind": p.kind, "title": p.title, "method": p.body.get("method", "")[:600],
                        "why": p.body.get("why", ""), "avoid": p.body.get("avoid") or [], "status": p.status,
                        "replaces": p.replaces, "replaced_by": p.replaced_by}
            if kind == "canon":
                c = self.app.canon.get(rid)
                return {"title": c.title, "content": c.content[:600], "status": c.status}
            if kind == "evidence":
                e = self.app.evidence.get(rid)
                return {"kind": e.kind, "title": e.title, "verdict": e.verdict, "passed": e.passed}
            if kind == "turn":
                t = self.app.lab.store.turn(rid)
                return {"asked": t.text, "mode": t.mode, "state": t.state, "title": (t.proposal or {}).get("title", ""),
                        "why": (t.proposal or {}).get("summary", ""),
                        "files": [f.get("path") for f in t.changes.get("files", [])][:12]}
            if kind == "attention":
                a = self.app.attention.get(rid)
                return {"title": a.title, "detail": clean(a.detail, 400), "response": a.response}
            if kind == "material":
                card = self._material(event.project_id, rid, actor, system)
                return {k: card[k] for k in ("name", "role", "state")} if card else None
            if kind == "session":
                s = self.app.brain.store.session(rid)
                return {"title": s.title, "summary": s.summary}
            if kind == "agent":
                a = self.app.lab.agents.get(rid)
                return {"role": a.role, "label": a.label, "report": clean(a.report, 600)}
        except (LookupError, AttributeError):
            return None
        return None

    def _related(self, event) -> list:
        out = list(self.events.for_ref(event.ref_kind, event.ref_id))
        turn = event.refs.get("turn_id")
        if turn:
            out += self.events.mentioning(event.project_id, "turn_id", turn)
        if event.supersedes:
            out += self.events.for_ref(event.ref_kind, event.supersedes)
        return sorted({e.id: e for e in out}.values(), key=lambda e: e.order)

    def _creation_events(self, ref_kind: str, ids: list[str]) -> list:
        out = []
        for rid in ids:
            out += [e for e in self.events.for_ref(ref_kind, rid) if e.kind.split(".", 1)[1] in (
                "added", "replaced", "corrected", "captured", "improved", "avoid_recorded")]
        return sorted(out, key=lambda e: e.order)

    def _provenance(self, found, project_id: str, actor: str, system: str) -> list[dict]:
        """How Verdell knows: each supporting record, briefly. No chain of thought, no paths."""
        out, seen = [], set()
        for event in found:
            key = (event.ref_kind, event.ref_id)
            if key not in seen:
                seen.add(key)
                out.append({"kind": event.ref_kind, "id": event.ref_id, "event": event.id, "at": event.at,
                            "label": event.summary, "precision": event.precision})
            for key_name in ("checkpoint", "after_checkpoint", "target"):
                sha = event.refs.get(key_name)
                if sha and ("checkpoint", sha) not in seen:
                    seen.add(("checkpoint", sha))
                    out.append({"kind": "checkpoint", "id": sha[:10], "at": event.at,
                                "label": {"checkpoint": "code before this", "after_checkpoint": "code after this",
                                          "target": "code put back to"}[key_name]})
            if event.refs.get("execution_id") and ("execution", event.refs["execution_id"]) not in seen:
                seen.add(("execution", event.refs["execution_id"]))
                out.append({"kind": "execution", "id": event.refs["execution_id"], "at": event.at,
                            "label": "the run that did this work"})
        return out[:40]

    def _evidence_words(self, evidence, project_id: str, actor: str, system: str) -> list[str]:
        words = []
        for item in evidence:
            kind, ref = item.get("kind", ""), item.get("ref", "")
            if kind in ("proof", "shown", "review") and ref:
                try:
                    found = self.app.evidence.get(ref)
                    words.append(f"{found.verdict or found.title}")
                    continue
                except LookupError:
                    pass
            if kind == "user_statement":
                words.append(f"Chris said: “{clean(item.get('note', ''), 120)}”")
            elif kind == "session":
                words.append(f"session “{clean(item.get('note', ''), 80)}”")
            elif kind == "repeated":
                words.append("used again and it worked")
            elif item.get("note"):
                words.append(clean(item["note"], 120))
        return words

    def _attention(self, project_id: str) -> list[dict]:
        rows = self.app.db.read("SELECT id, title, created_at, resolved_at FROM app_attention WHERE project_id = ? "
                                "AND needs_user = 1", (project_id,))
        return [dict(r) for r in rows]

    def _view(self, event, extra: dict | None = None, *, now: float | None = None) -> dict:
        now = now or time.time()
        view = {"id": event.id, "at": event.at, "when": when_mod.when(event.at, now,
                                                                     approximate=event.precision != EXACT),
                "kind": event.kind, "weight": event.weight, "summary": event.summary, "who": self._name(event.actor),
                "system": event.system, "precision": event.precision, "ref": {"kind": event.ref_kind,
                                                                               "id": event.ref_id}}
        refs = event.refs
        for key in ("turn_id", "files", "where", "proof", "session_id", "materials", "memory_kind", "practice_kind"):
            if refs.get(key) not in (None, "", []):
                view[key] = refs[key]
        if any(refs.get(k) for k in ("checkpoint", "after_checkpoint", "target", "undo_checkpoint")):
            view["restorable"] = True
        if extra:
            view.update(extra)
        return view

    def _name(self, actor: str) -> str:
        if not actor or actor == "verdell" or actor == VERDELL_ID:
            return "Verdell"
        if actor.startswith("human:"):
            return actor.split(":", 1)[1].capitalize()
        if actor.startswith("model:"):
            return actor.split(":", 1)[1] or "an agent"
        if actor.startswith("system:"):
            return "Verdell"
        try:
            return self.app.members.get(actor).name
        except Exception:
            return actor

    def _precision(self, found) -> dict:
        rough = [e for e in found if e.precision != EXACT]
        caveats = []
        if rough:
            caveats.append(f"{len(rough)} of these times {'are' if len(rough) > 1 else 'is'} approximate: "
                           "reconstructed from records older than the history index.")
        ties = sum(1 for a, b in zip(found, found[1:]) if abs(a.at - b.at) < 0.5 and a.ref_id != b.ref_id
                   and (a.precision != EXACT or b.precision != EXACT))
        if ties:
            caveats.append("Some of these happened too close together to order with certainty.")
        return {"caveats": caveats} if caveats else {}

    def _next_step(self, project_id: str, found) -> str:
        for event in reversed(found):
            if event.kind in ("work.unproven", "proof.failed"):
                return f"Look at why proof failed: {event.summary.split(': ', 1)[-1]}"
            if event.kind == "needs_you.raised":
                try:
                    if self.app.attention.get(event.ref_id).status == "open":
                        return f"Answer: {event.summary.split(': ', 1)[-1]}"
                except LookupError:
                    pass
        return ""

    def _compact(self, project_id: str) -> bool:
        interaction = getattr(self.app, "interaction", None)
        try:
            return bool(interaction.effective(project_id).adhd_mode) if interaction is not None else False
        except Exception:
            return False

    def _project(self, project_id: str):
        return self.app.projects.get(project_id)


WHY_PROMPT = """You are Verdell explaining why something in one of Chris's projects is the way it is.

HISTORY EXPLANATION

You receive project records (decisions, practices, requests, work, proof, archived passages), each with an id in
[brackets]. Explain the chain in two to four plain sentences: what was needed, what was decided and why, how it was
built, what proved it, and any later correction. Use ONLY these records. Do not add motives, dates or facts that are
not in them. If no record states the reason, say plainly that the reason was not recorded.

Return ONLY JSON: {"answer": "...", "cites": ["<record id>", ...]}
"""

_STATUS_OF = {"memory.set_aside": "demoted", "memory.restored": "active", "memory.superseded": "superseded",
              "practice.set_aside": "demoted", "practice.restored": "active", "practice.superseded": "superseded"}


def _reasons(event, record: dict | None) -> list[str]:
    """What a record states as a reason. Nothing is inferred: only fields that hold a reason, or a request or answer
    whose own words give one."""
    if not record:
        return []
    out = []
    why = str(record.get("why") or "").strip()
    if why and why.lower() not in _BOILERPLATE_WHY and not why.lower().startswith(("settled by", "recovered")):
        out.append(why)
    for item in record.get("avoid") or []:
        if item.get("because"):
            out.append(f"{item.get('do_not')} was dropped because {item['because']}")
    for key in ("asked", "response", "text", "content"):
        text = str(record.get(key) or "")
        if text and _REASON.search(text):
            out.append(clean(text, 300))
    return out


def _dedupe_chain(chain):
    seen, out = set(), []
    for event, role in chain:
        key = (event.ref_kind, event.ref_id, role)
        if key not in seen:
            seen.add(key)
            out.append((event, role))
    return out


def _collapse(found) -> list[tuple]:
    """One line per piece of work: a turn's request, result and evidence read as one event (its latest, most
    significant step), not four."""
    groups: dict[str, list] = {}
    order: list[str] = []
    for event in found:
        # Chris's own later acts on a piece of work (keeping it, putting it back) are events of their own.
        own = event.kind in ("change.undone", "change.redone", "experiment.kept", "experiment.set_aside",
                             "member.contributed", "proposal.approved")
        key = (not own and event.refs.get("turn_id")) or f"{event.ref_kind}:{event.ref_id}:{event.id}"
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(event)
    items = []
    for key in order:
        group = groups[key]
        best = max(group, key=lambda e: (e.weight, e.order))
        extra = {}
        request = next((e for e in group if e.kind == "work.requested"), None)
        if len(group) > 1:
            extra["steps"] = len(group)
            if request is not None and best is not request:
                extra["asked"] = request.summary
        items.append((best, extra))
    items.sort(key=lambda item: item[0].order)
    return items


def _most_important(views: list[dict], limit: int) -> list[dict]:
    ranked = sorted(views, key=lambda v: (-v.get("weight", 1), -v["at"]))[:limit]
    return sorted(ranked, key=lambda v: v["at"])


def _memory_chain(store, latest) -> list:
    chain, seen, cursor = [latest], {latest.id}, latest
    while cursor.replaces and cursor.replaces not in seen:
        try:
            cursor = store.memory(cursor.replaces)
        except LookupError:
            break
        seen.add(cursor.id)
        chain.append(cursor)
    return chain


def _sentence(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?", "”")) else text + "."


def _short(text: str) -> str:
    sentences = re.split(r"(?<=[.!?”])\s+", text.strip())
    return " ".join(sentences[:2])
