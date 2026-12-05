"""Practice Memory: how a project has learned to succeed.

The Brain's memory says what a project knows. A practice says how work on it succeeds: the method that worked, when
it applies, what not to do and why, and the evidence that proved it. It is written by a capable model from a
credible event, applied by code, and handed to the next agent that faces the same kind of problem — before it
improvises from scratch.

Who decides what:

- A **fast controller** (:mod:`.practice_control`) decides whether an event is worth considering and whether a
  practice fits a task. Deterministic rules decide in this build; A decision provider, when there is one, answers the same questions in the shadow.
- A **capable model** writes the lesson (:data:`SYNTHESIS_PROMPT`): the method, applicability, pitfalls, the
  "do not" knowledge, trigger phrases, and whether it adds, improves, merges or says nothing new.
- **Code** owns truth: the project boundary, evidence and provenance (taken from the event, never from the model's
  words), statuses, supersession links, pins, and which evidence an execution may see.

Evidence strength is a set of facts, never a number: ``observed`` (a session noticed it), ``proof_backed`` (the
project's proof passed), ``accepted`` (Chris kept or accepted the result), ``user_confirmed`` (Chris said it
worked), ``repeated`` (it was used again and succeeded again).
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field

from ..history import events as history
from ..ids import new_id
from .practice_control import PracticeController, terms
from .store import ACTIVE, DEMOTED, SUPERSEDED

log = logging.getLogger("verdell.brain.practice")

METHOD, AVOID = "method", "avoid"
#: Verdell's own review: below the director's accept and below passed proof, above a mere observation.
VERDELL_REVIEW = "verdell_review"
STRENGTH_WEIGHT = {"observed": 0.1, VERDELL_REVIEW: 0.25}
OBSERVED, PROOF_BACKED, ACCEPTED, USER_CONFIRMED, REPEATED = (
    "observed", "proof_backed", "accepted", "user_confirmed", "repeated")
STRENGTH_WORDS = {VERDELL_REVIEW: "from Verdell's review", OBSERVED: "observed", PROOF_BACKED: "proof passed", ACCEPTED: "accepted by Chris",
                  USER_CONFIRMED: "Chris confirmed it works", REPEATED: "worked again"}
_STRENGTH_OF_SOURCE = {"proof": {PROOF_BACKED}, "keep": {PROOF_BACKED, ACCEPTED}, "acceptance": {ACCEPTED},
                       "user_statement": {USER_CONFIRMED}, "explicit": {USER_CONFIRMED},
                       "consolidation": {OBSERVED}}
#: At most this many practices go into one prompt; a strong match beats many vague ones.
PROMPT_LIMIT = 3
#: What Chris says when a way of working proved itself, or asks for it to be kept.
HEARD = re.compile(
    r"\b(?:(?:that|this|it) (?:finally )?(?:worked|works)|that did it|that's (?:the way|how we do it|it)|"
    r"remember (?:this|how|that) (?:technique|method|approach|way|trick)?|remember this|keep doing it this way|"
    r"from now on (?:do|use) (?:it )?this way|this is the (?:technique|method|approach|way)|nailed it)\b", re.I)
_EXPLICIT = re.compile(r"\bremember (?:this|how|that)\b.*\b(?:technique|method|approach|way|trick|works?|did)\b|"
                       r"\bremember this (?:technique|method|approach|way|trick)\b", re.I)

SYNTHESIS_MARKER = "PROJECT PRACTICE SYNTHESIS"
SYNTHESIS_PROMPT = f"""You are Verdell, distilling a way of working that just proved itself on one of Chris's projects.

{SYNTHESIS_MARKER}

You receive what happened (the task, what was done, how it ended, what failed first, what Chris said) and the
project's current practices that might overlap. Decide whether there is a reusable practice here: a method a future
agent on this project should use when it faces the same kind of problem, or a mistake it should not repeat. A
change that merely passed ("changed the button text; tests pass") teaches nothing: answer none.

Write the lesson, not the transcript. Be concrete enough to follow: the actual technique, in the order it is done.
For a production method (prompts, animation, images, audio), say how the prompt or process is structured.

Operations:
- "none": nothing reusable.
- "add": a new practice.
- "improve": a better version of ONE existing practice (give its id); it replaces it.
- "merge": several existing practices are one practice (give their ids); the merged one replaces them.

Every practice may carry "avoid": what not to do and why it failed ("do_not", "because"). Failed alternatives are as
valuable as the method: include them when the events show one.

"triggers" are 2–6 short phrases (1–4 words) a future task would contain when this practice applies, e.g.
"schema migration", "column backfill", "error message". No generic words ("project", "code", "fix").

Return ONLY JSON:
{{"op": "none" | "add" | "improve" | "merge", "target": "", "targets": [],
  "practice": {{"title": "short name", "situation": "the problem it solves", "method": "the technique, step by step",
               "why": "why it works, if known", "applies_when": "when to use it", "prerequisites": "",
               "pitfalls": ["…"], "avoid": [{{"do_not": "…", "because": "…"}}], "triggers": ["…"],
               "reusable": false}}}}
"""


@dataclass(frozen=True, slots=True)
class Practice:
    id: str
    project_id: str
    kind: str
    title: str
    body: dict
    triggers: tuple[str, ...]
    evidence: tuple[dict, ...]
    strength: tuple[str, ...]
    source: dict
    related: dict
    scope: str
    status: str
    pinned: bool
    replaces: str
    replaced_by: str
    created_at: float
    updated_at: float
    extra: dict = field(default_factory=dict)

    def index_text(self) -> str:
        b = self.body
        avoid = " ".join(f"{a.get('do_not', '')} {a.get('because', '')}" for a in b.get("avoid") or [])
        return " ".join([self.title, b.get("situation", ""), b.get("method", ""), b.get("applies_when", ""),
                         " ".join(b.get("pitfalls") or []), avoid, " ".join(self.triggers)])


class PracticeStore:
    def __init__(self, db) -> None:
        self._db = db   # tables are created by the Brain's own migrations (brain/store.py, version 2)

    def add(self, *, project_id: str, kind: str, title: str, body: dict, triggers, evidence, strength, source: dict,
            related: dict | None = None, scope: str = "project", pinned: bool = False, replaces: str = "") -> Practice:
        practice_id = new_id("practice")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_practices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (practice_id, project_id, kind, title[:160], json.dumps(body), json.dumps(list(triggers)),
                          json.dumps(list(evidence)), json.dumps(sorted(set(strength))), json.dumps(source),
                          json.dumps(related or {}), scope, ACTIVE, int(pinned), replaces, "", now, now))
            _practice_created(conn, project_id=project_id, practice_id=practice_id, kind=kind, title=title[:160],
                              body=body, triggers=triggers, evidence=evidence, source=source, related=related or {},
                              replaces=replaces, pinned=pinned, at=now)
        made = self.get(practice_id)
        self._index(made)
        return made

    def get(self, practice_id: str) -> Practice:
        row = self._db.read_one("SELECT * FROM proj_practices WHERE id = ?", (practice_id,))
        if row is None:
            raise LookupError(practice_id)
        return _practice(row)

    def list(self, project_id: str, *, status: str | None = ACTIVE) -> list[Practice]:
        sql, args = "SELECT * FROM proj_practices WHERE project_id = ?", [project_id]
        if status:
            sql += " AND status = ?"
            args.append(status)
        return [_practice(r) for r in self._db.read(sql + " ORDER BY created_at", tuple(args))]

    def update(self, practice_id: str, **fields) -> Practice:
        columns = {"status": "status", "pinned": "pinned", "replaced_by": "replaced_by", "evidence": "evidence_json",
                   "strength": "strength_json", "related": "related_json", "body": "body_json"}
        sets, values = [], []
        for key, value in fields.items():
            if key not in columns or value is None:
                continue
            sets.append(f"{columns[key]} = ?")
            if key in ("evidence", "strength", "related", "body"):
                value = json.dumps(sorted(set(value)) if key == "strength" else list(value) if key == "evidence" else value)
            elif key == "pinned":
                value = int(bool(value))
            values.append(value)
        if sets:
            now = time.time()
            with self._db.transaction() as conn:
                before = conn.execute("SELECT * FROM proj_practices WHERE id = ?", (practice_id,)).fetchone()
                conn.execute(f"UPDATE proj_practices SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                             (*values, now, practice_id))
                if before is not None:
                    _practice_changed(conn, _practice(before), fields, at=now)
        made = self.get(practice_id)
        self._index(made)
        return made

    def _index(self, practice: Practice) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM proj_practice_index WHERE practice_id = ?", (practice.id,))
            if practice.status == ACTIVE:
                conn.execute("INSERT INTO proj_practice_index VALUES (?, ?, ?)",
                             (practice.id, practice.project_id, practice.index_text()))

    def search(self, project_id: str, query_terms: set[str], limit: int = 12) -> list[str]:
        """Current practices of this project whose text shares words with the query (BM25), best first."""
        words = [re.sub(r"[^a-z0-9]", "", t) for t in query_terms]
        words = [w for w in words if w]
        if not words:
            return []
        rows = self._db.read(
            "SELECT practice_id, bm25(proj_practice_index) AS rank FROM proj_practice_index "
            "WHERE proj_practice_index MATCH ? AND project_id = ? ORDER BY rank LIMIT ?",
            (" OR ".join(f"{w}*" for w in words), project_id, limit))
        return [r["practice_id"] for r in rows]

    def record_use(self, practice_id: str, project_id: str, execution_id: str, subject: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO proj_practice_uses(practice_id, project_id, execution_id, subject, outcome, at) "
                         "VALUES (?, ?, ?, ?, '', ?)", (practice_id, project_id, execution_id, subject[:200], time.time()))

    def uses(self, *, practice_id: str = "", execution_id: str = "") -> list[dict]:
        sql, args = "SELECT * FROM proj_practice_uses WHERE 1 = 1", []
        if practice_id:
            sql += " AND practice_id = ?"
            args.append(practice_id)
        if execution_id:
            sql += " AND execution_id = ?"
            args.append(execution_id)
        return [dict(r) for r in self._db.read(sql + " ORDER BY seq", tuple(args))]

    def set_outcome(self, seq: int, outcome: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE proj_practice_uses SET outcome = ? WHERE seq = ?", (outcome, seq))


def _practice_created(conn, *, project_id: str, practice_id: str, kind: str, title: str, body: dict, triggers,
                      evidence, source: dict, related: dict, replaces: str, pinned: bool, at: float) -> None:
    by = str(source.get("by") or "")
    if kind == AVOID:
        event, summary, weight = "practice.avoid_recorded", f"Recorded what not to do: {title.removeprefix('Do not: ')}", \
            history.ORDINARY
    elif replaces and by == "chris":
        event, summary, weight = "practice.corrected", f"Practice corrected by Chris: {title}", history.HEADLINE
    elif replaces:
        event, summary, weight = "practice.improved", f"Practice improved: {title}", history.HEADLINE
    else:
        event, summary, weight = "practice.captured", f"Practice captured: {title}", history.HEADLINE
    history.append(conn, project_id=project_id, kind=event, ref_kind="practice", ref_id=practice_id, at=at,
                   weight=weight, actor="human:chris" if by in ("chris", "explicit", "user_statement") else "verdell",
                   supersedes=replaces,
                   summary=summary, search=" ".join([title, body.get("situation", ""), " ".join(triggers or []),
                                                    " ".join(a.get("do_not", "") for a in body.get("avoid") or [])]),
                   refs={"practice_kind": kind, "by": by, "turn_id": source.get("turn_id"),
                         "session_id": source.get("session_id"), "execution_id": source.get("execution_id"),
                         "checkpoint": source.get("checkpoint"), "materials": source.get("materials"),
                         "evidence": [e.get("ref") for e in evidence or [] if isinstance(e, dict) and e.get("ref")][:8],
                         "replacement": related.get("replacement"), "merged": related.get("merged"),
                         "pinned": pinned or None})


def _practice_changed(conn, before: "Practice", fields: dict, *, at: float) -> None:
    status = fields.get("status")
    if status and status != before.status:
        verb = {DEMOTED: "set aside", ACTIVE: "brought back", SUPERSEDED: "superseded"}.get(status, status)
        event = {DEMOTED: "practice.set_aside", ACTIVE: "practice.restored", SUPERSEDED: "practice.superseded"}.get(
            status, "practice.status")
        history.append(conn, project_id=before.project_id, kind=event, ref_kind="practice", ref_id=before.id, at=at,
                       weight=history.DETAIL if status == SUPERSEDED else history.ORDINARY,
                       actor="verdell" if status == SUPERSEDED else "human:chris",
                       summary=f"{'Do-not' if before.kind == AVOID else 'Practice'} {verb}: {before.title}",
                       search=before.title,
                       refs={"practice_kind": before.kind, "from": before.status, "to": status,
                             "replaced_by": fields.get("replaced_by")})
    if "pinned" in fields and fields["pinned"] is not None and bool(fields["pinned"]) != before.pinned:
        history.append(conn, project_id=before.project_id, kind="practice.pinned" if fields["pinned"] else
                       "practice.unpinned", ref_kind="practice", ref_id=before.id, at=at, weight=history.DETAIL,
                       actor="human:chris", summary=f"{'Pinned' if fields['pinned'] else 'Unpinned'}: {before.title}",
                       search=before.title)
    if fields.get("evidence") is not None and len(list(fields["evidence"])) > len(before.evidence):
        added = list(fields["evidence"])[len(before.evidence):]
        history.append(conn, project_id=before.project_id, kind="practice.reinforced", ref_kind="practice",
                       ref_id=before.id, at=at, weight=history.DETAIL, actor="verdell",
                       summary=f"More evidence for: {before.title}", search=before.title,
                       refs={"evidence": [e.get("ref") for e in added if isinstance(e, dict) and e.get("ref")][:8]})


def _practice(row) -> Practice:
    return Practice(id=row["id"], project_id=row["project_id"], kind=row["kind"], title=row["title"],
                    body=json.loads(row["body_json"]), triggers=tuple(json.loads(row["triggers_json"])),
                    evidence=tuple(json.loads(row["evidence_json"])), strength=tuple(json.loads(row["strength_json"])),
                    source=json.loads(row["source_json"]), related=json.loads(row["related_json"]), scope=row["scope"],
                    status=row["status"], pinned=bool(row["pinned"]), replaces=row["replaces"],
                    replaced_by=row["replaced_by"], created_at=row["created_at"], updated_at=row["updated_at"])


class PracticeService:
    def __init__(self, app, brain, *, controller: PracticeController | None = None) -> None:
        self.app = app
        self.brain = brain
        self.store = PracticeStore(app.db)
        self.controller = controller or PracticeController()
        from .library import PracticeLibrary
        #: What Verdell has learned about a kind of problem across projects (brain/library.py). Advice, not truth.
        self.library = PracticeLibrary(app, self)

    # ── capture ──────────────────────────────────────────────────────────────
    def consider(self, event: dict) -> None:
        """A piece of work ended well, or Chris said something worked. Cheap gate first; the model writes a lesson
        only for a credible candidate; code applies it. Runs in the background."""
        project_id = event.get("project_id", "")
        if not (project_id or "").startswith("prj_"):
            return
        worth, why = self._worth(event)
        if not worth:
            log.debug("not a practice (%s): %s", why, event.get("task", "")[:80])
            return
        self.brain._later(lambda: self._synthesize(event))

    def hear(self, project_id: str, text: str, *, conversation_id: str = "") -> bool:
        """Chris's words in either system: "that worked", "remember this technique". Returns whether they were
        taken as a practice moment."""
        if not HEARD.search(text or ""):
            return False
        messages = self.app.conversations.messages(conversation_id)[-12:] if conversation_id else []
        transcript = "\n".join(f"{'Chris' if m.role == 'user' else (m.author or 'Verdell')}: "
                               f"{' '.join(m.content.split())[:1200]}" for m in messages)
        from .library import _KEEP_HERE, _PROMOTE
        wish = "promote" if _PROMOTE.search(text or "") else "keep" if _KEEP_HERE.search(text or "") else ""
        self.consider({"project_id": project_id, "source": "explicit" if _EXPLICIT.search(text) else "user_statement",
                       "task": text, "detail": transcript, "library": wish,
                       "evidence": [{"kind": "user_statement", "ref": conversation_id, "note": text[:300]}],
                       "provenance": {"conversation_id": conversation_id,
                                      "message_ids": [m.id for m in messages[-4:]]}})
        return True

    def _worth(self, event: dict) -> tuple[bool, str]:
        """Is this worth asking a capable model to write a practice? The rule decides clear cases; the fast decision
        layer is asked (shadow by default) and, when promoted to live, settles only the rule's borderline band. It
        never writes the practice, and Chris's own statement always goes to synthesis."""
        from ..steering.engine import NO, YES, safely
        score, why = self.controller.assess(event)
        rule = score >= 2
        if not self.controller.CLEAR_NO < score < self.controller.CLEAR_YES:
            # Clear either way, or Chris's own words ("remember this technique"): the rule answers, nothing is asked.
            return rule, why
        verdict = safely(getattr(self.app, "decisions", None), "practice_worth",
                         {"task": event.get("task", ""), "outcome": event.get("outcome", ""),
                          "detail": (event.get("detail") or "")[:1500]},
                         origin="brain.practice", project_id=event.get("project_id", ""),
                         subject=event.get("provenance", {}).get("turn_id", ""),
                         authority={"_kind": "worth" if rule else "noise", "reusable_method": rule})
        said = verdict.says("reusable_method")
        if said in (YES, NO):
            engine = getattr(self.app, "decisions", None)
            if engine is not None:
                engine.record(verdict, "reusable_method", acted=said == YES, acted_by="provider", authority=rule)
            return said == YES, ("judged a reusable method" if said == YES else "judged a one-off change") + f" ({why})"
        return rule, why

    def _synthesize(self, event: dict) -> None:
        project_id = event["project_id"]
        task_terms = terms(" ".join(str(event.get(k) or "") for k in ("task", "outcome", "detail")))
        near = [self.store.get(i) for i in self.store.search(project_id, task_terms, limit=5)]
        existing = "\n".join(f"- {p.id}: {p.title} — {p.body.get('method', '')[:300]}" for p in near) or "- (none)"
        message = "\n\n".join(part for part in [
            f"Project: {self.app.projects.get(project_id).title}",
            f"What happened ({event.get('source')}):\nTask: {event.get('task', '')}\n"
            f"How it ended: {event.get('outcome', '')}",
            ("Details:\n" + str(event.get("detail"))[:12000]) if event.get("detail") else "",
            ("Production:\n" + json.dumps(event["production"])[:3000]) if event.get("production") else "",
            "Current practices that may overlap:\n" + existing,
        ] if part)
        try:
            text, _route = self.app.runner.complete_once(
                scope_key=f"practice-{project_id}-{int(time.time() * 1000)}", system_prompt=SYNTHESIS_PROMPT, message=message,
                project_id=project_id, role="planning", timeout=120)
        except Exception as exc:
            log.warning("practice synthesis failed: %s", exc)
            return
        from ..application.proposals import extract_json_object
        self.apply(event, extract_json_object(text) or {})

    def apply(self, event: dict, answer: dict) -> list[Practice]:
        """Code's half: validate the model's answer and change records. Evidence and provenance come from the event;
        ids outside this project, empty methods, unknown targets and pinned practices are refused."""
        project_id = event["project_id"]
        op = str(answer.get("op") or "none").lower()
        fields = answer.get("practice") if isinstance(answer.get("practice"), dict) else {}
        if op not in ("add", "improve", "merge") or not str(fields.get("method") or "").strip() \
                or not str(fields.get("title") or "").strip():
            return []
        body = {k: " ".join(str(fields.get(k) or "").split())[:2400]
                for k in ("situation", "method", "why", "applies_when", "prerequisites")}
        body["method"] = str(fields.get("method")).strip()[:3000]
        body["pitfalls"] = [" ".join(str(p).split())[:300] for p in (fields.get("pitfalls") or [])][:6]
        body["avoid"] = [{"do_not": " ".join(str(a.get("do_not") or "").split())[:300],
                          "because": " ".join(str(a.get("because") or "").split())[:300]}
                         for a in (fields.get("avoid") or []) if isinstance(a, dict) and a.get("do_not")][:6]
        triggers = [t for t in (" ".join(str(t).lower().split())[:40] for t in (fields.get("triggers") or []))
                    if t and len(t.split()) <= 4][:6]
        if not triggers:
            triggers = [w for w in sorted(terms(str(fields.get("title"))))][:3]
        strength = set(_STRENGTH_OF_SOURCE.get(event.get("source", ""), {OBSERVED}))
        evidence = [e for e in (event.get("evidence") or []) if isinstance(e, dict)]
        # What the evidence itself shows counts too (a session whose proof passed is proof-backed, not just observed).
        for e in evidence:
            if e.get("kind") == "proof" and e.get("passed"):
                strength.add(PROOF_BACKED)
            elif e.get("kind") in ("review", "acceptance") and e.get("passed"):
                strength.add(ACCEPTED)
            elif e.get("kind") == "user_statement":
                strength.add(USER_CONFIRMED)
        if len(strength) > 1:
            strength.discard(OBSERVED)
        source = {"by": event.get("source", ""), **{k: v for k, v in (event.get("provenance") or {}).items() if v},
                  "materials": [m for m in (event.get("materials") or []) if self._ours(project_id, m)],
                  "files": [_relative(f) for f in (event.get("files") or [])][:12]}
        scope = "reusable_candidate" if fields.get("reusable") else "project"
        title = " ".join(str(fields.get("title")).split())[:160]

        current = {p.id: p for p in self.store.list(project_id)}
        targets = [str(answer.get("target") or "")] if op == "improve" else [str(t) for t in answer.get("targets") or []]
        targets = [t for t in targets if t in current]
        if op in ("improve", "merge") and not targets:
            op = "add"
        if op == "add":
            twin = next((p for p in current.values() if p.title.casefold() == title.casefold()), None)
            if twin is not None:
                # The same practice again: one record, more evidence.
                return [self._reinforce(twin, evidence, strength, source)]
        protected = [current[t] for t in targets if current[t].pinned]
        if protected:
            # A practice Chris pinned stays as Chris wrote it: a proposed refinement is kept on it, never written over it.
            pinned = protected[0]
            proposals = list(pinned.body.get("proposed_refinements") or []) + [
                {"title": title, "method": body["method"][:1200], "at": time.time(), "source": source}]
            return [self.store.update(pinned.id, body={**pinned.body, "proposed_refinements": proposals[-5:]})]
        carried = []
        for target in targets:
            carried.extend(current[target].evidence)
            strength |= set(current[target].strength)
        history = [{"id": t, "title": current[t].title} for t in targets]
        made = self.store.add(project_id=project_id, kind=METHOD, title=title, body=body, triggers=triggers,
                              evidence=[*carried, *evidence], strength=strength, source=source,
                              related={"history": history, "merged": targets if op == "merge" else []},
                              scope=scope, replaces=targets[0] if targets else "")
        new_donts = {a["do_not"].casefold() for a in body["avoid"]}
        for target in targets:
            self.store.update(target, status=SUPERSEDED, replaced_by=made.id)
            for old_avoid in self.store.list(project_id):
                if old_avoid.kind != AVOID or old_avoid.related.get("replacement") != target:
                    continue
                said_again = (old_avoid.body.get("avoid") or [{}])[0].get("do_not", "").casefold() in new_donts
                if said_again:
                    self.store.update(old_avoid.id, status=SUPERSEDED)   # the new version says it again below
                else:
                    self.store.update(old_avoid.id, related={**old_avoid.related, "replacement": made.id})
        out = [made]
        for avoid in body["avoid"]:
            # Negative knowledge stands on its own too, linked to what replaced the failed way.
            out.append(self.store.add(
                project_id=project_id, kind=AVOID, title=f"Do not: {avoid['do_not'][:120]}",
                body={"situation": body["situation"], "method": f"Instead: {title}. {body['method'][:600]}",
                      "why": avoid["because"], "applies_when": body["applies_when"], "prerequisites": "",
                      "pitfalls": [], "avoid": [avoid]},
                triggers=triggers, evidence=evidence, strength=strength, source=source,
                related={"replacement": made.id}, scope=scope))
        if len(out) > 1:
            self.store.update(made.id, related={**made.related, "avoid": [p.id for p in out[1:]]})
        # Across projects: Chris's word first ("remember this as a general technique" / "keep it here"), otherwise
        # the automatic gate for a practice the synthesis flagged as reusable. Code decides; nothing is published blind.
        wish = event.get("library", "")
        if wish == "keep":
            self.library.keep_local(made.id)
        elif wish == "promote":
            self.library.promote(made.id, by="chris")
        elif scope == "reusable_candidate":
            self.library.consider(made.id)
        return out

    def _reinforce(self, practice: Practice, evidence, strength, source) -> Practice:
        seen = {(e.get("kind"), e.get("ref")) for e in practice.evidence}
        added = [e for e in evidence if (e.get("kind"), e.get("ref")) not in seen]
        return self.store.update(practice.id, evidence=[*practice.evidence, *added],
                                 strength=set(practice.strength) | set(strength))

    def remember_this(self, project_id: str, text: str, *, conversation_id: str = "") -> None:
        """Chris asked to keep a technique without any execution event: capture from the conversation."""
        self.hear(project_id, text if HEARD.search(text) else f"remember this technique: {text}",
                  conversation_id=conversation_id)

    # ── outcomes: a practice that works again ────────────────────────────────
    def outcome(self, execution_id: str, *, success: bool) -> None:
        # Reusable techniques handed to this work learn from it too (where they apply, and where they do not).
        self.library.outcome(execution_id, success=success)
        for use in self.store.uses(execution_id=execution_id):
            if use["outcome"]:
                continue
            self.store.set_outcome(use["seq"], "success" if success else "failure")
            if not success:
                continue
            wins = {u["execution_id"] for u in self.store.uses(practice_id=use["practice_id"]) if u["outcome"] == "success"}
            practice = self.store.get(use["practice_id"])
            if practice.status == ACTIVE and len(wins) >= 1 and REPEATED not in practice.strength:
                self.store.update(practice.id, strength=set(practice.strength) | {REPEATED},
                                  evidence=[*practice.evidence, {"kind": "repeated", "ref": execution_id,
                                                                 "note": "used again and the work succeeded"}])
                self.library.consider(practice.id)

    def verdict(self, project_id: str, *, piece, member_id: str, grade, review_id: str, execution_id: str = "") -> list:
        """Keep every decision Verdell makes, with its reasons. A revise or a reject leaves "don't, because" lessons;
        an approval keeps what worked. No model is asked: the grade already says it."""
        triggers = [" ".join(piece.title.lower().split())[:60], *(self.app.settings.get(f"triggers:{member_id}") or [])]
        approved = grade.decision.value == "approve"
        evidence = [{"kind": "review", "by": "verdell", "ref": review_id, "letter": grade.letter,
                     "passed": approved, "note": grade.why[:300]}]
        source = {"by": "verdell_review", "decision": grade.decision.value, "piece_id": piece.id,
                  "execution_id": execution_id}
        if approved:
            made = [{"kind": METHOD, "title": f"{piece.title} ({grade.letter})",
                     "method": grade.worked or grade.why, "why": grade.why, "avoid": []}]
        else:
            made = []
            for fix in grade.fixes:
                dont = fix.get("dont") or f"hand it in without this: {fix['fix']}"
                dont = re.sub(r"^(?:don['’]?t|do not|never)\s+", "", dont, flags=re.I)  # the title says "Don't"
                because = fix.get("because") or "; ".join(grade.holds_back[:2])
                made.append({"kind": AVOID, "title": f"Don't: {dont}"[:160], "method": f"Instead: {fix['fix']}",
                             "why": because, "avoid": [{"do_not": dont[:300], "because": because[:300]}]})
        existing = {p.title.casefold(): p for p in self.store.list(project_id)}
        out = []
        for lesson in made:
            twin = existing.get(lesson["title"][:160].casefold())
            if twin is not None:
                out.append(self._reinforce(twin, evidence, {VERDELL_REVIEW}, source))
                continue
            out.append(self.store.add(
                project_id=project_id, kind=lesson["kind"], title=lesson["title"],
                body={"situation": piece.title, "method": lesson["method"], "why": lesson["why"],
                      "applies_when": piece.description[:600], "prerequisites": "",
                      "pitfalls": [f["fix"] for f in grade.fixes] if approved else [], "avoid": lesson["avoid"]},
                triggers=triggers, evidence=evidence, strength={VERDELL_REVIEW}, source=source))
        return out

    # ── retrieval ────────────────────────────────────────────────────────────
    def for_task(self, project_id: str, task: str, *, execution_id: str = "", limit: int = PROMPT_LIMIT) -> list[tuple]:
        """The current practices that fit this task, best first, at most ``limit``. Never another project's; never a
        superseded or set-aside one. Each use is recorded, so a later success counts as repeated evidence."""
        if not (project_id or "").startswith("prj_") or not (task or "").strip():
            return []
        task_terms = terms(task)
        candidates = [self.store.get(i) for i in self.store.search(project_id, task_terms)]
        ranked = []
        for practice in candidates:
            if practice.project_id != project_id or practice.status != ACTIVE:
                continue
            fit = self.controller.fit(task_terms, task, practice)
            if fit.score > 0:
                ranked.append((fit.score + (1 if practice.kind == METHOD else 0) + sum(STRENGTH_WEIGHT.get(s, 0.5) for s in practice.strength),
                               practice, fit))
        ranked.sort(key=lambda r: -r[0])
        # Enough is enough: once a practice names this task outright, practices that only share some words with it
        # are left out rather than handed over "just in case".
        if any(f.why.startswith("matches") for _, _, f in ranked):
            ranked = [r for r in ranked if r[2].why.startswith("matches")]
        chosen = [(p, f) for _, p, f in ranked[:limit]]
        # A method's own "do not" travels with it; a standalone avoid is kept only when its replacement is not there.
        ids = {p.id for p, _ in chosen}
        chosen = [(p, f) for p, f in chosen if not (p.kind == AVOID and p.related.get("replacement") in ids)]
        if execution_id:
            for practice, _ in chosen:
                self.store.record_use(practice.id, project_id, execution_id, task)
        return chosen

    def block(self, chosen, *, actor: str = "", system: str = "") -> str:
        if not chosen:
            return ""
        lines = ["PROVEN PROJECT PRACTICES (how this project has succeeded before, with its evidence. Use them when "
                 "they fit. They are not Canon: if what you see now contradicts one, say so rather than follow it.)"]
        for practice, fit in chosen:
            b = practice.body
            head = f"- {practice.title}: {b.get('method', '')[:700]}"
            if b.get("applies_when"):
                head += f" (Use when: {b['applies_when'][:200]})"
            lines.append(head)
            for avoid in (b.get("avoid") or [])[:3]:
                lines.append(f"  Do not: {avoid['do_not']}" + (f" — {avoid['because']}" if avoid.get("because") else ""))
            lines.append(f"  Evidence: {self._evidence_line(practice, actor=actor, system=system)}")
            if fit.why:
                lines.append(f"  Relevant because: this task {fit.why}")
        return "\n".join(lines)

    def _evidence_line(self, practice: Practice, *, actor: str, system: str) -> str:
        words = [STRENGTH_WORDS[s] for s in practice.strength if s in STRENGTH_WORDS]
        materials = self.app.materials
        names = []
        for ref in practice.source.get("materials") or []:
            ok, _ = materials.readable(practice.project_id, ref, actor=actor or "human:chris", system=system)
            if ok:
                names.append(materials.card(ref)["name"])
        # A material this execution may not have is not named: the practice's lesson is shared, the file is not.
        if names:
            words.append("see " + ", ".join(names[:3]))
        return "; ".join(words) or "observed"

    # ── Remember and the Brain ───────────────────────────────────────────────
    def remember(self, project_id: str, query: str, limit: int = 5) -> list[dict]:
        task_terms = terms(query)
        found = []
        for practice_id in self.store.search(project_id, task_terms, limit=12):
            practice = self.store.get(practice_id)
            fit = self.controller.fit(task_terms, query, practice)
            overlap = task_terms & terms(practice.index_text())
            if fit.score > 0 or len(overlap) >= 2:
                found.append((fit.score + len(overlap) + (2 if practice.kind == METHOD else 0), practice))
        found.sort(key=lambda f: -f[0])
        ids = {p.id for _, p in found}
        found = [(s, p) for s, p in found if not (p.kind == AVOID and p.related.get("replacement") in ids)]
        return [self.view(p) for _, p in found[:limit]]

    def view(self, practice: Practice) -> dict:
        materials = []
        for ref in practice.source.get("materials") or []:
            try:
                card = self.app.materials.card(ref)
            except Exception:
                continue
            materials.append({k: card[k] for k in ("id", "name", "family", "role", "state", "media_type", "urls")})
        evidence = []
        for e in practice.evidence:
            item = {"kind": e.get("kind", ""), "note": e.get("note", "")}
            if e.get("kind") in ("proof", "shown", "review") and e.get("ref"):
                try:
                    ev = self.app.evidence.get(e["ref"])
                    item.update(title=ev.title, verdict=ev.verdict, passed=ev.passed)
                except Exception:
                    pass
            evidence.append(item)
        return {"id": practice.id, "kind": practice.kind, "title": practice.title, "body": practice.body,
                "triggers": list(practice.triggers), "strength": [STRENGTH_WORDS.get(s, s) for s in practice.strength],
                "evidence": evidence, "materials": materials,
                "source": {k: v for k, v in practice.source.items() if k in ("by", "turn_id", "session_id",
                                                                               "execution_id", "checkpoint", "files")},
                "status": practice.status, "pinned": practice.pinned, "replaces": practice.replaces,
                "replaced_by": practice.replaced_by, "related": practice.related, "scope": practice.scope,
                "reusable": bool(practice.related.get("library_id")) and practice.scope != "project_only",
                "created_at": practice.created_at, "updated_at": practice.updated_at}

    def history(self, practice_id: str) -> list[dict]:
        """This practice and the versions it replaced, newest first."""
        chain, seen, current = [], set(), practice_id
        while current and current not in seen:
            seen.add(current)
            practice = self.store.get(current)
            chain.append(self.view(practice))
            current = practice.replaces
        return chain

    def edit(self, practice_id: str, *, pinned: bool | None = None, status: str | None = None,
             correction: dict | None = None) -> dict:
        practice = self.store.get(practice_id)
        if status is not None and status not in (ACTIVE, DEMOTED):
            raise ValueError("A practice can be kept current or set aside.")
        if correction:
            # Chris's correction is a new version; the old one is kept as history.
            body = {**practice.body, **{k: str(v) for k, v in correction.items()
                                          if k in ("situation", "method", "why", "applies_when", "prerequisites")}}
            made = self.store.add(project_id=practice.project_id, kind=practice.kind,
                                  title=str(correction.get("title") or practice.title), body=body,
                                  triggers=practice.triggers, evidence=practice.evidence,
                                  strength=set(practice.strength) | {USER_CONFIRMED},
                                  source={**practice.source, "by": "chris"}, related=practice.related,
                                  scope=practice.scope, pinned=True, replaces=practice.id)
            self.store.update(practice.id, status=SUPERSEDED, replaced_by=made.id)
            return self.view(made)
        if status is not None and practice.kind == METHOD:
            # A method set aside takes its "do not" records with it (they say "instead: <this method>").
            for other in self.store.list(practice.project_id, status=None):
                if other.kind == AVOID and other.related.get("replacement") == practice.id and \
                        other.status in (ACTIVE, DEMOTED):
                    self.store.update(other.id, status=status)
        return self.view(self.store.update(practice_id, pinned=pinned, status=status))

    def _ours(self, project_id: str, artifact_id: str) -> bool:
        try:
            return self.app.ledger.get(artifact_id).project_id == project_id
        except Exception:
            return False


def _relative(path: str) -> str:
    """Project files are named relative to the project, never as a workstation path."""
    text = str(path)
    if text.startswith("/"):
        return text.rstrip("/").rsplit("/", 1)[-1]
    return text[:200]
