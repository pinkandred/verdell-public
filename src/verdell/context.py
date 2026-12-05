"""Context resolution: the smallest useful slice of Verdell knowledge for one execution.

Verdell owns *what* context matters; the runtime owns how it reaches the model.

Isolation is structural (frozen invariant I13). A request names scopes; each scope has an owner;
a member may read its own member scope, its project's scope, artifacts explicitly selected for the
objective, and a handoff addressed to it. There is no scope kind for runtime transcripts or for
another member's executions, so no request can reach them.

Retrieval is Needle's (:class:`NeedleSource`) when Needle is installed. Needle is a private add-on and not
included; without it the same corpora are ranked by a small built-in keyword matcher. Every member has its own
corpus folder and index, and so does every project. A metadata filter over one shared index would be a ranking hint standing in for a
security boundary; with separate indexes there is no query that could return another member's text,
because that index does not contain it. Verdell's database stays the truth: a corpus is a disposable
projection of it, rewritten when the record changes.

Canon reaches prompts from the project's index. When all accepted Canon fits the budget it is given
whole; when it does not, the sections that answer the task are given whole (never cut mid-section) and
the other entries are named so the member can read them.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

try:  # Needle is a private add-on and not included; Verdell runs without it.
    from needle import Needle, Query
except ImportError:
    Needle = Query = None

from .artifacts.ledger import ArtifactLedger
from .canon import CanonStore
from .collective import MemberStore
from .handoff import HandoffService
from .projects import ProjectStore

SCOPE_KINDS = ("member", "project", "artifact", "handoff")

#: How much Canon one prompt carries (about four characters to a token).
CANON_BUDGET_TOKENS = 4000
#: The longest section a Canon entry or identity text is split into, so one section is one usable slice.
SECTION_CHARS = 1200
_SAFE = re.compile(r"[^A-Za-z0-9_-]")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_WORD = re.compile(r"[a-z0-9]+")
#: Words too common to rank by in the built-in matcher.
_COMMON = frozenset("about after also been before being does from have here into just like make more most much only "
                    "over same should some such than that their them then there these they this those very what when "
                    "where which while will with would your".split())
log = logging.getLogger(__name__)
_told_no_needle = False


def _tokens(text: str) -> int:
    return len(text) // 4 + 1


def _sections(text: str, limit: int = SECTION_CHARS) -> list[str]:
    """``text`` as whole paragraphs packed into pieces of at most ``limit`` characters. Nothing is dropped."""
    pieces: list[str] = []
    for block in re.split(r"\n\s*\n", _HEADING.sub("", text.strip())):
        block = block.strip()
        while len(block) > limit:  # one very long paragraph: break at a line or sentence end, else at a space
            at = max(block.rfind("\n", 0, limit), block.rfind(". ", 0, limit) + 1)
            if at <= limit // 2:
                at = block.rfind(" ", 0, limit)
            at = at if at > 0 else limit
            pieces.append(block[:at].strip())
            block = block[at:].strip()
        if block:
            pieces.append(block)
    packed: list[str] = []
    for piece in pieces:
        if packed and len(packed[-1]) + len(piece) + 2 <= limit:
            packed[-1] += "\n\n" + piece
        else:
            packed.append(piece)
    return packed


@dataclass(frozen=True, slots=True)
class Section:
    """One headed section of one record, as it is written into a corpus."""

    doc: str
    label: str
    title: str
    number: int
    of: int
    text: str

    @property
    def heading(self) -> str:
        return self.title + (f" (part {self.number} of {self.of})" if self.of > 1 else "")


@dataclass(frozen=True, slots=True)
class _Hit:
    """A ranked section from the built-in matcher, shaped like the Needle chunk fields Verdell reads."""

    doc_id: str
    title: str
    text: str
    token_count: int
    ref: str

    @property
    def locator(self) -> "_Hit":
        return self

    def format(self) -> str:
        return self.ref


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) >= 4 and w not in _COMMON}


def _keyword_hits(sections: list[Section], query: str, k: int) -> list[_Hit]:
    """Sections sharing the most distinct words with ``query``, best first; ties keep the written order."""
    asked = _words(query)
    scored = []
    for n, s in enumerate(sections):
        score = len(asked & _words(f"{s.title} {s.text}"))
        if score:
            scored.append((-score, n, s))
    scored.sort(key=lambda row: row[:2])
    return [_Hit(_SAFE.sub("_", s.doc), s.heading, s.text, _tokens(s.text), f"{s.doc}#{s.number}")
            for _, _, s in scored[:k]]


class ScopeViolation(PermissionError):
    """A request asked for a scope its member does not own."""


@dataclass(frozen=True, slots=True)
class ContextScope:
    kind: str
    owner_id: str

    def __post_init__(self) -> None:
        if self.kind not in SCOPE_KINDS:
            raise ScopeViolation(f"unknown scope kind {self.kind!r}")

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.owner_id}"


@dataclass(frozen=True, slots=True)
class ContextSlice:
    scope: ContextScope
    text: str
    locators: tuple[str, ...]

    @property
    def tokens(self) -> int:
        return max(1, len(self.text) // 4) if self.text else 0


class ContextSource(Protocol):
    def retrieve(self, scope: ContextScope, query: str, budget_tokens: int) -> ContextSlice: ...


class NeedleSource:
    """One Needle index per member and one per project, each projected from Verdell's records."""

    def __init__(self, root: Path, members: MemberStore, projects: ProjectStore, ledger: ArtifactLedger,
                 handoffs: HandoffService, canon: CanonStore) -> None:
        self._root = Path(root)
        self._members, self._projects, self._ledger, self._handoffs = members, projects, ledger, handoffs
        self._canon = canon
        self._indexes: dict[str, object] = {}
        self._lock = threading.RLock()
        global _told_no_needle
        if Needle is None and not _told_no_needle:
            _told_no_needle = True
            log.warning("Needle is not installed; context retrieval uses Verdell's built-in keyword matching")

    # ── the corpora ──────────────────────────────────────────────────────────
    def corpus(self, scope: ContextScope) -> Path:
        if scope.kind not in ("member", "project"):
            raise ScopeViolation(f"{scope.kind} has no index")
        return self._root / f"{scope.kind}s" / _SAFE.sub("_", scope.owner_id)

    def _records(self, scope: ContextScope) -> list[Section]:
        """What this scope's index holds, read from the database. Only this owner's records are ever read."""
        out: list[Section] = []
        if scope.kind == "member":
            member = self._members.get(scope.owner_id)
            records = [(f"{kind.value}", kind.value, kind.value.title(), text)
                       for kind, text in member.identity.items() if text]
        else:
            records = [(e.id, e.category, e.title, e.content) for e in self._canon.list(scope.owner_id)]
        for doc, label, title, text in records:
            parts = _sections(text)
            out += [Section(doc, label, title, n, len(parts), part) for n, part in enumerate(parts, 1)]
        return out

    def _project(self, scope: ContextScope, sections: list[Section]) -> None:
        """Write the corpus: one Markdown file per record, one heading per section. Only changes are written."""
        folder = self.corpus(scope)
        folder.mkdir(parents=True, exist_ok=True)
        kind = "canon" if scope.kind == "project" else "memory"
        files: dict[str, str] = {}
        for s in sections:
            name = _SAFE.sub("_", s.doc) + ".md"
            if name not in files:
                files[name] = f"---\nid: {_SAFE.sub('_', s.doc)}\ntype: {kind}\nstatus: active\ntitle: {s.title}\n---\n"
            files[name] += f"\n## {s.heading}\n\n{s.text}\n"
        for path in folder.glob("*.md"):
            if path.name not in files:
                path.unlink()
        for name, text in files.items():
            path = folder / name
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                path.write_text(text, encoding="utf-8")

    def _hits(self, scope: ContextScope, sections: list[Section], query: str, budget_tokens: int, k: int) -> list:
        """The ranking over one scope's index (Needle's, or the built-in matcher's), trimmed to whole sections
        inside the budget."""
        with self._lock:
            self._project(scope, sections)
            if Needle is None:
                ranked = _keyword_hits(sections, query, k) if (query or "").strip() else []
            else:
                index = self._indexes.get(scope.name)
                if index is None:
                    index = self._indexes[scope.name] = Needle(self.corpus(scope))
                index.reload(incremental=True)
                if not sections or not (query or "").strip():
                    return []
                ranked = [hit.chunk for hit in
                          index.retrieve(Query(text=query, budget_tokens=budget_tokens, k=k)).chunks]
        chosen, used = [], 0
        for chunk in ranked:
            if chosen and used + chunk.token_count > budget_tokens:
                break
            chosen.append(chunk)
            used += chunk.token_count
        return chosen

    def search(self, scope: ContextScope, query: str, budget_tokens: int, *, requester: str = "",
               k: int = 24) -> ContextSlice:
        """The sections of one scope's index that answer ``query``, each one whole."""
        if scope.kind == "member" and requester != scope.owner_id:
            raise ScopeViolation(f"{requester or 'nobody'} may not read the private scope of {scope.owner_id}")
        chunks = self._hits(scope, self._records(scope), query, budget_tokens, k)
        return ContextSlice(scope, "\n\n".join(c.text for c in chunks), tuple(c.locator.format() for c in chunks))

    # ── Canon ────────────────────────────────────────────────────────────────
    def canon(self, project_id: str, query: str, budget_tokens: int = CANON_BUDGET_TOKENS) -> ContextSlice:
        """Accepted Canon as a prompt section: all of it when it fits, else the whole sections the task needs."""
        scope = ContextScope("project", project_id)
        entries = self._canon.list(project_id)
        if not entries:
            return ContextSlice(scope, "", ())
        lines = [f"- [{e.category}] {e.title}: {e.content}" for e in entries]
        if sum(_tokens(line) for line in lines) <= budget_tokens:
            return ContextSlice(scope, "\n".join(lines), tuple(f"canon:{e.id}" for e in entries))
        sections = self._records(scope)
        by_heading = {(_SAFE.sub("_", s.doc), s.heading): s for s in sections}
        found = [by_heading[(c.doc_id, c.title)] for c in self._hits(scope, sections, query, budget_tokens, 24)
                 if (c.doc_id, c.title) in by_heading]
        out = [f"- [{s.label}] {s.heading}: {s.text}" for s in found]
        shown = {s.doc for s in found}
        rest = [e for e in entries if e.id not in shown]
        if rest:
            out.append("Other accepted Canon (read it with verdell_canon before you touch what it covers): "
                       + "; ".join(f"[{e.category}] {e.title}" for e in rest))
        return ContextSlice(scope, "\n".join(out), tuple(f"canon:{s.doc}#{s.number}" for s in found))

    # ── the resolver's slices ────────────────────────────────────────────────
    def retrieve(self, scope: ContextScope, query: str, budget_tokens: int) -> ContextSlice:
        if scope.kind == "member":
            # Who the member is goes in whole: it is never a ranking question.
            m = self._members.get(scope.owner_id)
            text = f"You are {m.name}, {m.role}, a member of the Verdell Collective.\n\n{m.identity_text()}"
            return ContextSlice(scope, text, (f"member:{m.id}#identity",))
        if scope.kind == "project":
            p = self._projects.get(scope.owner_id)
            d = p.direction
            parts = [f"Project: {p.title}", f"Brief: {p.brief}", f"Aesthetic direction: {d.statement}"]
            if d.palette:
                parts.append("Palette (use only these colors): " + ", ".join(d.palette))
            if d.avoid:
                parts.append("Avoid: " + "; ".join(d.avoid))
            locators = [f"project:{p.id}#brief", f"project:{p.id}#direction"]
            canon = self.canon(p.id, query)
            if canon.text:
                parts.append("Canon (accepted project truth; stay true to it):\n" + canon.text)
                locators += canon.locators
            return ContextSlice(scope, "\n".join(parts), tuple(locators))
        if scope.kind == "artifact":
            a = self._ledger.get(scope.owner_id)
            text = f"{a.id}: {a.kind} {a.title!r} ({a.media_type}, status {a.status.value})"
            return ContextSlice(scope, text, (f"artifact:{a.id}",))
        h = self._handoffs.get(scope.owner_id)
        return ContextSlice(scope, h.render(), (f"handoff:{h.id}",))


@dataclass(frozen=True, slots=True)
class ResolvedContext:
    member_id: str
    project_id: str
    objective_id: str
    handoff_id: str
    identity: ContextSlice
    project: ContextSlice
    objective_text: str
    references: tuple[ContextSlice, ...]
    handoff: ContextSlice | None

    @property
    def scopes_used(self) -> tuple[str, ...]:
        slices = [self.identity, self.project, *self.references] + ([self.handoff] if self.handoff else [])
        return tuple(s.scope.name for s in slices)

    @property
    def locators(self) -> tuple[str, ...]:
        slices = [self.identity, self.project, *self.references] + ([self.handoff] if self.handoff else [])
        return tuple(loc for s in slices for loc in s.locators)

    @property
    def visible_artifact_ids(self) -> tuple[str, ...]:
        ids = [s.scope.owner_id for s in self.references]
        return tuple(ids)

    def system_prompt(self) -> str:
        return (f"{self.identity.text}\n\n{self.project.text}\n\n"
                "Working agreement: finished work becomes an artifact only when you register it with "
                "verdell_artifact_submit (write files only inside the project workspace, then submit). "
                "You do not accept or approve your own work; Verdell review does. Report what you did plainly.")

    def task_message(self) -> str:
        parts = [self.objective_text]
        if self.references:
            parts.append("Selected references:\n" + "\n".join(f"- {s.text}" for s in self.references))
        if self.handoff:
            parts.append(self.handoff.text)
        return "\n\n".join(parts)


class ContextResolver:
    def __init__(self, source: ContextSource, *, members: MemberStore, projects: ProjectStore,
                 handoffs: HandoffService, budget_tokens: int = 1200) -> None:
        self._source, self._members, self._projects, self._handoffs = source, members, projects, handoffs
        self._budget = budget_tokens

    def member_identity(self, member_id: str) -> str:
        return self._source.retrieve(ContextScope("member", member_id), "", self._budget).text

    def canon_text(self, project_id: str, task: str = "") -> str:
        """Accepted Canon for a prompt about ``task``."""
        return self._source.canon(project_id, task).text

    def resolve(self, *, member_id: str, objective_id: str, handoff_id: str = "") -> ResolvedContext:
        member = self._members.get(member_id)
        objective = self._projects.get_objective(objective_id)
        if objective.assigned_member_id != member.id:
            raise ScopeViolation(f"objective {objective.id} is assigned to {objective.assigned_member_id}, not {member.id}")
        handoff = None
        if handoff_id:
            h = self._handoffs.get(handoff_id)
            if h.to_member_id != member.id or h.project_id != objective.project_id:
                raise ScopeViolation(f"handoff {h.id} is not addressed to {member.id} in this project")
            handoff = self._source.retrieve(ContextScope("handoff", h.id), objective.title, self._budget)
            artifact_ids = tuple(dict.fromkeys(
                objective.reference_artifact_ids + self._handoffs.receiver_visible_ids(h)))
        else:
            artifact_ids = objective.reference_artifact_ids
        query = f"{objective.title}\n{objective.description}"
        identity = self._source.retrieve(ContextScope("member", member.id), query, self._budget)
        project = self._source.retrieve(ContextScope("project", objective.project_id), query, self._budget)
        references = tuple(self._source.retrieve(ContextScope("artifact", a), query, self._budget) for a in artifact_ids)
        contract = objective.contract
        objective_text = "\n".join(
            [f"Objective: {objective.title}", objective.description, f"Deliverable purpose: {contract.purpose}"]
            + [f"Requirement: {r}" for r in contract.requirements])
        return ResolvedContext(member_id=member.id, project_id=objective.project_id, objective_id=objective.id,
                               handoff_id=handoff_id, identity=identity, project=project,
                               objective_text=objective_text, references=references, handoff=handoff)
