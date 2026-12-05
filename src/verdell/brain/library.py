"""The Practice Library: what Verdell has learned about succeeding at a *kind* of problem, across projects.

Project Practice Memory (:mod:`.practice`) says how one project succeeds; it stays authoritative and project-scoped.
The library sits above it as advice: a method that proved itself on one project, generalized so it carries no project
facts, offered to another project only when a task clearly matches, and trusted more only as it keeps working.

Who decides what:

- **Code** decides when a practice may be promoted (Chris said so, or strong evidence on a practice the synthesis
  already flagged as reusable, with no project identifiers in it), rejects any generalized text that still names a
  project, member, Canon entry, path, colour or pixel size, links duplicates, records every reuse and its outcome,
  narrows where a practice applies when failures show a pattern, and decides what a prompt may see.
- A **capable model** (the planning route) writes the generalized version: the principle without the project's
  specifics, when it applies and when it does not.
- A **decision provider** answers "is this transferable?" in the shadow only, for calibration. It never writes or promotes anything.

Boundaries: the library holds generalized text and references (source project and practice ids, receiving projects,
evidence kinds). It never holds files, materials, Canon or conversation. A prompt never names the project a practice
came from. A library practice becomes a project's own knowledge only after it worked there (or Chris adopted it).
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass

from ..history import events as history
from ..ids import new_id
from .practice_control import terms

log = logging.getLogger("verdell.brain.library")

ACTIVE, SUPERSEDED, RETIRED = "active", "superseded", "retired"
#: Scope values on a project practice (``proj_practices.scope``).
PROJECT, CANDIDATE, PROJECT_ONLY = "project", "reusable_candidate", "project_only"
#: Evidence facts for a library practice (a project practice's vocabulary, plus reuse across projects).
REUSED_ACROSS = "reused_across_projects"
STRONG = frozenset({"proof_backed", "accepted", "user_confirmed", "repeated"})
STRENGTH_WORDS = {"observed": "observed", "proof_backed": "proof passed", "accepted": "accepted by Chris",
                  "user_confirmed": "Chris confirmed it works", "repeated": "worked again",
                  REUSED_ACROSS: "worked on other projects too"}
#: At most this many library practices reach one prompt, beside the project's own.
PROMPT_LIMIT = 2

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_practice_library (
          id TEXT PRIMARY KEY,
          title TEXT NOT NULL,
          body_json TEXT NOT NULL,
          triggers_json TEXT NOT NULL,
          families_json TEXT NOT NULL,
          applicability_json TEXT NOT NULL,
          evidence_json TEXT NOT NULL,
          strength_json TEXT NOT NULL,
          sources_json TEXT NOT NULL,
          status TEXT NOT NULL,
          pinned INTEGER NOT NULL,
          replaces TEXT NOT NULL,
          replaced_by TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS app_practice_library_index USING fts5(
          library_id UNINDEXED, text, tokenize = 'porter unicode61'
        );
        CREATE TABLE IF NOT EXISTS app_practice_reuse (
          seq INTEGER PRIMARY KEY AUTOINCREMENT,
          library_id TEXT NOT NULL,
          project_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          task_terms TEXT NOT NULL,
          outcome TEXT NOT NULL,
          at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_practice_reuse_idx ON app_practice_reuse(library_id, project_id)
    """),
)

LIBRARY_MARKER = "REUSABLE PRACTICE GENERALIZATION"
LIBRARY_PROMPT = f"""You are Verdell, turning a technique one of Chris's projects proved into advice any project could use.

{LIBRARY_MARKER}

You receive one project's practice (its method, when it applies, what failed, its evidence) and the names that belong
to that project alone. Write the transferable principle: the method for this KIND of problem, not this project's
version of it. Remove every project fact: names of the project, characters, members, places, weapons or props,
palettes and colours, directions a project happens to use, sizes, file names, engine paths, providers. Keep what
makes the method work. Say when it applies and when it does not (if the practice shows limits).

If the method is not transferable without the project's specifics, answer {{"op": "none"}}.

Return ONLY JSON:
{{"op": "add" | "none",
  "practice": {{"title": "short name for the technique", "situation": "the kind of problem",
               "method": "the technique, step by step, in general terms", "why": "why it works",
               "applies_when": "the kinds of task it fits", "not_when": "kinds of task it does not fit, if known",
               "prerequisites": "", "pitfalls": ["…"], "avoid": [{{"do_not": "…", "because": "…"}}],
               "triggers": ["2–6 short phrases a task of this kind would contain"],
               "families": ["1–4 short task-family labels, e.g. \\"character animation\\""]}}}}
"""

_PATH = re.compile(r"(?:res|user|file)://|(?:^|[\s(])[~/][\w.-]+/|\b[\w-]+\.(?:png|jpe?g|gd|tscn|tres|py|ts|tsx|js|"
                   r"json|md|webp|gif|mp4|wav|ogg|glb|gltf|svg)\b", re.I)
_SPECIFIC = re.compile(r"#[0-9a-f]{3,8}\b|\b\d{2,5}\s?[x×]\s?\d{2,5}\b|\bchris'?s?\b|\bsk-[\w-]{6,}", re.I)
_PROMOTE = re.compile(
    r"\b(?:make (?:this|that|it) (?:a |into a )?(?:general|reusable|global)(?: technique| method| skill| practice)?|"
    r"(?:remember|keep|save) (?:this|that|it) as a (?:general|reusable) (?:technique|method|skill|practice)|"
    r"(?:this|that) should apply to other projects(?: too)?|use (?:this|that|it) (?:on|in|for) other projects|"
    r"make (?:this|that|it) a reusable skill)\b", re.I)
_KEEP_HERE = re.compile(
    r"\b(?:keep (?:this|that|it)(?: technique| method| practice)? (?:specific to|inside|in|within|to) "
    r"(?:this|the|[A-Z][\w-]+)|don'?t use (?:this|that|it) outside (?:this|the)|"
    r"(?:this|that|it) (?:is|stays) (?:specific to|just for|only for) (?:this|the)|project[- ]specific)\b", re.I)
_KNOW = re.compile(
    r"^(?:ok(?:ay)?,?\s+)?(?:do we (?:already )?know (?:a |any |how |of )?|have we (?:learned|learnt|figured out) "
    r"(?:anything |a way )?(?:about |for |to )?|how have we (?:successfully )?(?:handled|done|made|solved) |"
    r"what has verdell learned (?:about )?|what have we learned (?:about )?|is there a (?:known |proven )?"
    r"(?:way|method|technique) (?:to |for )|show me the reusable (?:techniques|practices|methods))(?P<what>.*?)[?.!]*$",
    re.I)
_ADOPT = re.compile(r"^(?:ok(?:ay)?,?\s+)?use what (?:we|verdell) (?:learned|learnt|know) about (?P<what>.+?)"
                    r"(?:\s+here|\s+in this project)?[.!]*$", re.I)


@dataclass(frozen=True, slots=True)
class LibraryPractice:
    id: str
    title: str
    body: dict
    triggers: tuple[str, ...]
    families: tuple[str, ...]
    applicability: dict
    evidence: tuple[dict, ...]
    strength: tuple[str, ...]
    sources: tuple[dict, ...]
    status: str
    pinned: bool
    replaces: str
    replaced_by: str
    created_at: float
    updated_at: float

    def index_text(self) -> str:
        b = self.body
        return " ".join([self.title, b.get("situation", ""), b.get("method", ""), b.get("applies_when", ""),
                         " ".join(self.triggers), " ".join(self.families)])

    @property
    def source_projects(self) -> list[str]:
        return list(dict.fromkeys(s.get("project_id", "") for s in self.sources if s.get("project_id")))


class LibraryStore:
    def __init__(self, db) -> None:
        self._db = db
        db.migrate("practice_library", _SCHEMA_VERSION, _MIGRATIONS)

    def add(self, *, title: str, body: dict, triggers, families, applicability: dict, evidence, strength, sources,
            pinned: bool = False, replaces: str = "") -> LibraryPractice:
        library_id = new_id("library_practice")
        now = time.time()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_practice_library VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (library_id, title[:160], json.dumps(body), json.dumps(list(triggers)),
                          json.dumps(list(families)), json.dumps(applicability), json.dumps(list(evidence)),
                          json.dumps(sorted(set(strength))), json.dumps(list(sources)), ACTIVE, int(pinned), replaces,
                          "", now, now))
        made = self.get(library_id)
        self._index(made)
        return made

    def get(self, library_id: str) -> LibraryPractice:
        row = self._db.read_one("SELECT * FROM app_practice_library WHERE id = ?", (library_id,))
        if row is None:
            raise LookupError(library_id)
        return _library(row)

    def list(self, *, status: str | None = ACTIVE) -> list[LibraryPractice]:
        sql, args = "SELECT * FROM app_practice_library", ()
        if status:
            sql, args = sql + " WHERE status = ?", (status,)
        return [_library(r) for r in self._db.read(sql + " ORDER BY created_at", args)]

    def update(self, library_id: str, **fields) -> LibraryPractice:
        json_columns = {"body": "body_json", "triggers": "triggers_json", "families": "families_json",
                        "applicability": "applicability_json", "evidence": "evidence_json",
                        "strength": "strength_json", "sources": "sources_json"}
        sets, values = [], []
        for key, value in fields.items():
            if value is None:
                continue
            if key in json_columns:
                sets.append(f"{json_columns[key]} = ?")
                values.append(json.dumps(sorted(set(value)) if key == "strength" else
                                         value if isinstance(value, dict) else list(value)))
            elif key in ("status", "replaced_by"):
                sets.append(f"{key} = ?")
                values.append(value)
            elif key == "pinned":
                sets.append("pinned = ?")
                values.append(int(bool(value)))
        if sets:
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE app_practice_library SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                             (*values, time.time(), library_id))
        made = self.get(library_id)
        self._index(made)
        return made

    def _index(self, practice: LibraryPractice) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM app_practice_library_index WHERE library_id = ?", (practice.id,))
            if practice.status == ACTIVE:
                conn.execute("INSERT INTO app_practice_library_index VALUES (?, ?)", (practice.id, practice.index_text()))

    def search(self, query_terms: set[str], limit: int = 12) -> list[str]:
        words = [w for w in (re.sub(r"[^a-z0-9]", "", t) for t in query_terms) if w]
        if not words:
            return []
        rows = self._db.read("SELECT library_id, bm25(app_practice_library_index) AS rank FROM app_practice_library_index "
                             "WHERE app_practice_library_index MATCH ? ORDER BY rank LIMIT ?",
                             (" OR ".join(f"{w}*" for w in words), limit))
        return [r["library_id"] for r in rows]

    def record_reuse(self, library_id: str, project_id: str, execution_id: str, task_terms: set[str]) -> None:
        with self._db.transaction() as conn:
            if conn.execute("SELECT 1 FROM app_practice_reuse WHERE library_id = ? AND execution_id = ? AND outcome = ''",
                            (library_id, execution_id)).fetchone():
                return  # a repair of the same work is the same use
            conn.execute("INSERT INTO app_practice_reuse(library_id, project_id, execution_id, task_terms, outcome, at) "
                         "VALUES (?, ?, ?, ?, '', ?)", (library_id, project_id, execution_id,
                                                       " ".join(sorted(task_terms))[:400], time.time()))

    def reuses(self, *, library_id: str = "", execution_id: str = "") -> list[dict]:
        sql, args = "SELECT * FROM app_practice_reuse WHERE 1 = 1", []
        if library_id:
            sql += " AND library_id = ?"
            args.append(library_id)
        if execution_id:
            sql += " AND execution_id = ?"
            args.append(execution_id)
        return [dict(r) for r in self._db.read(sql + " ORDER BY seq", tuple(args))]

    def set_outcome(self, seq: int, outcome: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_practice_reuse SET outcome = ? WHERE seq = ?", (outcome, seq))


def _library(row) -> LibraryPractice:
    return LibraryPractice(
        id=row["id"], title=row["title"], body=json.loads(row["body_json"]),
        triggers=tuple(json.loads(row["triggers_json"])), families=tuple(json.loads(row["families_json"])),
        applicability=json.loads(row["applicability_json"]), evidence=tuple(json.loads(row["evidence_json"])),
        strength=tuple(json.loads(row["strength_json"])), sources=tuple(json.loads(row["sources_json"])),
        status=row["status"], pinned=bool(row["pinned"]), replaces=row["replaces"], replaced_by=row["replaced_by"],
        created_at=row["created_at"], updated_at=row["updated_at"])


class PracticeLibrary:
    def __init__(self, app, practices) -> None:
        self.app = app
        self.practices = practices
        self.store = LibraryStore(app.db)

    # ── what may never leave a project ───────────────────────────────────────
    def project_words(self, project_id: str) -> set[str]:
        """Names that belong to one project: its title, the Collective members on it, its Canon entries."""
        words: set[str] = set()
        try:
            words.add(self.app.projects.get(project_id).title)
        except LookupError:
            pass
        for member in self.app.members.list_project(project_id):
            words.add(member.name)
            words.add(member.name.split()[0])
        for entry in self.app.canon.list(project_id):
            words.add(entry.title)
        return {w for w in words if w and len(w) >= 3}

    def leaks(self, text: str, *, forbidden: set[str]) -> list[str]:
        """What in a text would carry a project fact across: a project name, a member, a Canon title, a path, a colour
        or pixel size, a key. Empty means the text is general."""
        found = []
        lowered = (text or "").lower()
        for word in forbidden:
            if re.search(rf"(?<![\w]){re.escape(word.lower())}(?![\w])", lowered):
                found.append(word)
        found += [m.group(0).strip() for m in _PATH.finditer(text or "")]
        found += [m.group(0) for m in _SPECIFIC.finditer(text or "")]
        return found

    def _all_project_words(self) -> set[str]:
        words: set[str] = set()
        for project in self.app.projects.list():
            words |= self.project_words(project.id)
        return words

    # ── promotion ────────────────────────────────────────────────────────────
    def keep_local(self, practice_id: str) -> dict:
        """Chris said this stays in its project. It is never promoted automatically, and a library entry it alone
        supports is retired (one with other sources simply loses this one)."""
        practice = self.practices.store.get(practice_id)
        self._set_scope(practice, PROJECT_ONLY)
        for entry in self.store.list():
            if any(s.get("practice_id") == practice.id for s in entry.sources):
                rest = [s for s in entry.sources if s.get("practice_id") != practice.id]
                if rest:
                    self.store.update(entry.id, sources=rest)
                else:
                    self.retire(entry.id, why="Chris kept its source practice in its project")
        return {"practice_id": practice.id, "scope": PROJECT_ONLY}

    def promote(self, practice_id: str, *, by: str = "chris") -> dict:
        """Make a project practice a reusable one. ``by="chris"`` is Chris's explicit word (it overrides an earlier
        "keep it here" and the evidence bar); ``by="verdell"`` is the automatic path and needs the gate."""
        practice = self.practices.store.get(practice_id)
        if practice.status != ACTIVE or practice.kind != "method":
            return {"promoted": False, "why": "only a current method can become a reusable technique"}
        if by != "chris":
            ok, why = self.gate(practice)
            if not ok:
                return {"promoted": False, "why": why}
        existing = self.linked(practice.id)
        if existing is not None:
            return {"promoted": True, "library_id": existing.id, "why": "already reusable"}
        forbidden = self.project_words(practice.project_id)
        answer = self._generalize(practice, forbidden)
        fields = answer.get("practice") if isinstance(answer.get("practice"), dict) else {}
        if str(answer.get("op") or "") != "add" or not str(fields.get("method") or "").strip():
            self._set_scope(practice, PROJECT if by == "chris" else practice.scope)
            return {"promoted": False, "why": "the method could not be put in general terms"}
        body, triggers, families, not_when = _clean_fields(fields)
        text = " ".join([str(fields.get("title") or ""), not_when, " ".join(triggers), " ".join(families),
                         *(v if isinstance(v, str) else json.dumps(v) for v in body.values())])
        leaked = self.leaks(text, forbidden=forbidden | self._all_project_words())
        if leaked:
            # The generalized words still name a project fact: it stays local, whoever asked.
            log.info("library promotion of %s refused: %s", practice.id, leaked[:4])
            return {"promoted": False, "why": "the general version still named project specifics",
                    "leaked": sorted(set(leaked))[:6]}
        source = {"project_id": practice.project_id, "practice_id": practice.id, "at": time.time(), "by": by}
        strength = set(practice.strength) & (STRONG | {"observed"})
        evidence = [{"kind": e.get("kind", ""), "project_id": practice.project_id} for e in practice.evidence
                    if e.get("kind")][:8]
        twin = self._duplicate(fields.get("title", ""), body, triggers)
        if twin is not None:
            # The same technique again (worded differently): one entry, with every contributing source kept.
            made = self.store.update(twin.id, sources=[*twin.sources, source], evidence=[*twin.evidence, *evidence],
                                     strength=set(twin.strength) | strength,
                                     triggers=list(dict.fromkeys([*twin.triggers, *triggers]))[:8],
                                     families=list(dict.fromkeys([*twin.families, *families]))[:6])
            linked_to = "an existing reusable technique"
        else:
            made = self.store.add(title=" ".join(str(fields.get("title")).split())[:160], body=body,
                                  triggers=triggers, families=families,
                                  applicability={"works_for": [], "not_for": [{"note": not_when}] if not_when else []},
                                  evidence=evidence, strength=strength, sources=[source], pinned=by == "chris")
            linked_to = ""
        self._set_scope(practice, CANDIDATE, library_id=made.id)
        self.app.history.events.append(
            project_id=practice.project_id, kind="practice.promoted", ref_kind="practice", ref_id=practice.id,
            weight=history.ORDINARY, actor="human:chris" if by == "chris" else "verdell", system="brain",
            summary=f"Became a reusable technique: {made.title}", search=f"{made.title} {practice.title}",
            refs={"library_id": made.id, "by": by, "linked": bool(linked_to)})
        return {"promoted": True, "library_id": made.id, "linked": bool(linked_to)}

    def gate(self, practice) -> tuple[bool, str]:
        """The automatic path: only a practice the synthesis flagged as reusable, never one Chris kept local, with
        strong evidence, and with nothing in it that names this project. If uncertain, it stays local."""
        if practice.scope == PROJECT_ONLY:
            return False, "Chris kept it in its project"
        if practice.scope != CANDIDATE:
            return False, "not flagged as reusable"
        strong = set(practice.strength) & STRONG
        if not ("repeated" in strong or len(strong) >= 2):
            return False, "not enough evidence yet"
        text = " ".join([practice.title, practice.body.get("method", ""), practice.body.get("situation", "")])
        leaked = self.leaks(text, forbidden=self.project_words(practice.project_id))
        if leaked:
            return False, "it is written in this project's terms"
        self._shadow(practice)
        return True, "a reusable method with strong evidence"

    def consider(self, practice_id: str) -> None:
        """After a practice is written or gains evidence: promote it when the automatic gate passes."""
        try:
            practice = self.practices.store.get(practice_id)
            if practice.scope == CANDIDATE and self.linked(practice.id) is None:
                ok, _ = self.gate(practice)
                if ok:
                    self.promote(practice.id, by="verdell")
        except Exception:
            log.exception("considering %s for the library failed", practice_id)

    def _shadow(self, practice) -> None:
        """A provider's read, for calibration only; the gate above already decided."""
        try:
            from ..steering.engine import safely
            safely(getattr(self.app, "decisions", None), "practice_transferability",
                   {"title": practice.title, "method": practice.body.get("method", "")[:1500],
                    "applies_when": practice.body.get("applies_when", "")},
                   origin="brain.library", project_id=practice.project_id, subject=practice.id,
                   authority={"_kind": "promote"})
        except Exception:
            pass

    def _generalize(self, practice, forbidden: set[str]) -> dict:
        message = "\n\n".join([
            f"Practice: {practice.title}",
            "\n".join(f"{k}: {v}" for k, v in practice.body.items() if k in ("situation", "method", "why", "applies_when",
                                                                               "prerequisites") and v),
            "Pitfalls: " + "; ".join(practice.body.get("pitfalls") or []) if practice.body.get("pitfalls") else "",
            "Do not: " + "; ".join(f"{a.get('do_not')} ({a.get('because')})" for a in practice.body.get("avoid") or [])
            if practice.body.get("avoid") else "",
            "Evidence: " + ", ".join(practice.strength),
            "Names that belong to this project alone (never write them): " + ", ".join(sorted(forbidden)),
        ])
        try:
            text, _route = self.app.runner.complete_once(
                scope_key=f"library-{practice.id}-{int(time.time() * 1000)}", system_prompt=LIBRARY_PROMPT,
                message=message, project_id=practice.project_id, role="planning", timeout=120)
        except Exception as exc:
            log.warning("generalizing %s failed: %s", practice.id, exc)
            return {}
        from ..application.proposals import extract_json_object
        return extract_json_object(text) or {}

    def _duplicate(self, title: str, body: dict, triggers: list[str]) -> LibraryPractice | None:
        """A current entry that is the same technique: shared trigger phrases, or most of the same words."""
        mine = terms(" ".join([title, body.get("situation", ""), body.get("method", "")]))
        for entry in self.store.list():
            shared = {t.lower() for t in triggers} & {t.lower() for t in entry.triggers}
            theirs = terms(" ".join([entry.title, entry.body.get("situation", ""), entry.body.get("method", "")]))
            overlap = len(mine & theirs) / max(1, len(mine | theirs))
            if len(shared) >= 2 or overlap >= 0.45 or (shared and overlap >= 0.3):
                return entry
        return None

    def linked(self, practice_id: str) -> LibraryPractice | None:
        for entry in self.store.list():
            if any(s.get("practice_id") == practice_id for s in entry.sources):
                return entry
        return None

    def _set_scope(self, practice, scope: str, *, library_id: str = "") -> None:
        related = dict(practice.related)
        if library_id:
            related["library_id"] = library_id
        with self.app.db.transaction() as conn:
            conn.execute("UPDATE proj_practices SET scope = ?, related_json = ?, updated_at = ? WHERE id = ?",
                         (scope, json.dumps(related), time.time(), practice.id))

    def retire(self, library_id: str, *, why: str = "") -> LibraryPractice:
        entry = self.store.update(library_id, status=RETIRED)
        for source in entry.sources:
            if str(source.get("project_id", "")).startswith("prj_"):
                self.app.history.events.append(
                    project_id=source["project_id"], kind="practice.retired", ref_kind="library",
                    ref_id=library_id, weight=history.ORDINARY, actor="human:chris", system="brain",
                    summary=f"No longer a reusable technique: {entry.title}", search=entry.title,
                    refs={"why": why})
        return entry

    # ── retrieval ────────────────────────────────────────────────────────────
    def for_task(self, project_id: str, task: str, *, local=(), execution_id: str = "",
                 limit: int = PROMPT_LIMIT) -> list[tuple]:
        """Library practices that clearly fit this task, when this project's own practices do not already cover it.
        Never one this project is the source of (it has its own version), never superseded or retired, never one whose
        learned limits exclude this task. Each use is recorded; it is not this project's knowledge yet."""
        if not (project_id or "").startswith("prj_") or not (task or "").strip():
            return []
        task_terms = terms(task)
        covered = set()
        for practice, fit in local:
            if fit.why.startswith("matches"):
                covered |= {t.lower() for t in practice.triggers}
        ranked = []
        for library_id in self.store.search(task_terms):
            entry = self.store.get(library_id)
            if entry.status != ACTIVE or project_id in entry.source_projects:
                continue
            if any(s.get("project_id") == project_id for s in entry.sources):
                continue
            if self._excluded(entry, task_terms):
                continue
            fit = self.practices.controller.fit(task_terms, task, entry)
            if not fit.why.startswith("matches"):
                continue  # only a clear match reaches another project
            if covered & {t.lower() for t in entry.triggers}:
                continue  # this project's own practice for the same kind of task wins
            if any(f.why.startswith("matches") and _conflicts(p, entry) for p, f in local):
                continue
            score = fit.score + 0.5 * len(set(entry.strength) & (STRONG | {REUSED_ACROSS})) - self._failures(entry,
                                                                                                         task_terms)
            if score > 0:
                ranked.append((score, entry, fit))
        ranked.sort(key=lambda r: -r[0])
        chosen = [(e, f) for _, e, f in ranked[:limit]]
        if execution_id:
            for entry, _ in chosen:
                self.store.record_reuse(entry.id, project_id, execution_id, task_terms)
        return chosen

    def _excluded(self, entry: LibraryPractice, task_terms: set[str]) -> bool:
        for limit in entry.applicability.get("not_for") or []:
            words = set(limit.get("terms") or [])
            if words and (len(words & task_terms) >= min(2, len(words))):
                return True
        return False

    def _failures(self, entry: LibraryPractice, task_terms: set[str]) -> float:
        """Reuses on similar tasks that failed lower its place in line (never below a clear match on their own)."""
        penalty = 0.0
        for reuse in self.store.reuses(library_id=entry.id):
            if reuse["outcome"] == "failure" and len(set(reuse["task_terms"].split()) & task_terms) >= 3:
                penalty += 1.0
        return penalty

    def block(self, chosen) -> str:
        if not chosen:
            return ""
        lines = ["TRANSFERABLE PRACTICES (methods Verdell learned on other work; advice, not this project's knowledge. "
                 "Adapt the principle to this task; do not bring in anything specific from elsewhere. This project's own "
                 "practices, Canon and what you see now come first.)"]
        for entry, fit in chosen:
            b = entry.body
            head = f"- {entry.title}: {b.get('method', '')[:700]}"
            if b.get("applies_when"):
                head += f" (Use when: {b['applies_when'][:200]})"
            lines.append(head)
            for avoid in (b.get("avoid") or [])[:2]:
                lines.append(f"  Do not: {avoid.get('do_not')}" + (f" — {avoid['because']}" if avoid.get("because") else ""))
            limits = [l.get("note") for l in entry.applicability.get("not_for") or [] if l.get("note")]
            if limits:
                lines.append("  Not for: " + "; ".join(limits[:2]))
            words = [STRENGTH_WORDS.get(s, s) for s in entry.strength]
            lines.append(f"  Evidence: {'; '.join(words) or 'observed'}")
            lines.append(f"  Relevant because: this task {fit.why}")
        return "\n".join(lines)

    # ── what happened when it was reused ────────────────────────────────────
    def outcome(self, execution_id: str, *, success: bool) -> None:
        for reuse in self.store.reuses(execution_id=execution_id):
            if reuse["outcome"]:
                continue
            self.store.set_outcome(reuse["seq"], "success" if success else "failure")
            try:
                entry = self.store.get(reuse["library_id"])
            except LookupError:
                continue
            if success:
                self._worked(entry, reuse)
            else:
                self._failed(entry, reuse)

    def _worked(self, entry: LibraryPractice, reuse: dict) -> None:
        project_id = reuse["project_id"]
        strength = set(entry.strength)
        if project_id not in entry.source_projects:
            strength.add(REUSED_ACROSS)
        evidence = [*entry.evidence, {"kind": "reused", "project_id": project_id, "execution_id": reuse["execution_id"]}]
        works = list(dict.fromkeys([*(entry.applicability.get("works_for") or []),
                                    " ".join(sorted(reuse["task_terms"].split())[:6])]))[-8:]
        self.store.update(entry.id, strength=strength, evidence=evidence[-40:],
                          applicability={**entry.applicability, "works_for": works})
        self._adopt(entry, project_id, why="it worked here", evidence={"kind": "reused", "ref": reuse["execution_id"],
                                                                      "note": "a reusable technique worked here"})
        self.app.history.events.append(
            project_id=project_id, kind="practice.reused", ref_kind="library", ref_id=entry.id,
            weight=history.ORDINARY, actor="verdell", system="brain",
            summary=f"A reusable technique worked here: {entry.title}", search=entry.title,
            refs={"library_id": entry.id, "execution_id": reuse["execution_id"]})

    def _failed(self, entry: LibraryPractice, reuse: dict) -> None:
        """A bad transfer is evidence about *where* the method applies, not a verdict on the method. It narrows the
        practice only when the failure has words no success shares (and there are successes to compare with)."""
        failed_terms = set(reuse["task_terms"].split())
        evidence = [*entry.evidence, {"kind": "reuse_failed", "project_id": reuse["project_id"],
                                      "execution_id": reuse["execution_id"]}]
        applicability = dict(entry.applicability)
        worked = set()
        for other in self.store.reuses(library_id=entry.id):
            if other["outcome"] == "success":
                worked |= set(other["task_terms"].split())
        worked |= terms(entry.index_text())
        distinct = sorted(failed_terms - worked)[:5]
        narrowed = False
        if distinct and (any(o["outcome"] == "success" for o in self.store.reuses(library_id=entry.id))
                         or set(entry.strength) & STRONG):
            limits = list(applicability.get("not_for") or [])
            limits.append({"terms": distinct, "note": "evidence suggests it does not apply to work involving "
                                                      + ", ".join(distinct), "execution_id": reuse["execution_id"]})
            applicability["not_for"] = limits[-8:]
            narrowed = True
        self.store.update(entry.id, evidence=evidence[-40:], applicability=applicability)
        if narrowed:
            self.app.history.events.append(
                project_id=reuse["project_id"], kind="practice.narrowed", ref_kind="library", ref_id=entry.id,
                weight=history.ORDINARY, actor="verdell", system="brain",
                summary=f"A reusable technique did not fit here: {entry.title}", search=entry.title,
                refs={"library_id": entry.id, "not_for": distinct})

    def _adopt(self, entry: LibraryPractice, project_id: str, *, why: str, evidence: dict,
               strength: frozenset = frozenset({"proof_backed"})) -> None:
        """The technique becomes this project's own practice (once), linked to the library entry."""
        for practice in self.practices.store.list(project_id, status=None):
            if practice.related.get("library_id") == entry.id:
                return
        made = self.practices.store.add(
            project_id=project_id, kind="method", title=entry.title, body=dict(entry.body),
            triggers=entry.triggers, evidence=[evidence], strength=set(strength),
            source={"by": "library", "library_id": entry.id, "why": why},
            related={"library_id": entry.id}, scope=PROJECT)
        log.info("adopted %s into %s as %s", entry.id, project_id, made.id)

    def adopt(self, project_id: str, what: str) -> dict:
        """ "Use what we learned about X here": Chris accepts a reusable technique into this project."""
        found = self.search(what, limit=1, exclude_project=project_id)
        if not found:
            return {"adopted": False, "reply": f"Verdell hasn't learned a reusable technique about {what} yet."}
        entry = self.store.get(found[0]["id"])
        self._adopt(entry, project_id, why="Chris adopted it", strength=frozenset({"user_confirmed"}),
                    evidence={"kind": "user_statement", "note": f"use what we learned about {what} here"})
        return {"adopted": True, "reply": f"Using the reusable technique “{entry.title}” here from now on."}

    # ── asking ───────────────────────────────────────────────────────────────
    def search(self, query: str, *, limit: int = 5, status: str | None = ACTIVE, source_project: str = "",
               exclude_project: str = "") -> list[dict]:
        query_terms = terms(query)
        pool = [self.store.get(i) for i in self.store.search(query_terms, limit=20)] if query_terms else \
            self.store.list(status=status)
        out = []
        for entry in pool:
            if status and entry.status != status:
                continue
            if source_project and source_project not in entry.source_projects:
                continue
            if exclude_project and exclude_project in entry.source_projects:
                continue
            overlap = len(query_terms & terms(entry.index_text())) if query_terms else 1
            if overlap:
                out.append((overlap, entry))
        out.sort(key=lambda o: -o[0])
        return [self.view(e) for _, e in out[:limit]]

    def view(self, entry: LibraryPractice) -> dict:
        """For Chris (who may see every project): where it was learned and where it has worked or failed."""
        names = {}
        for project_id in {s.get("project_id", "") for s in entry.sources} | {
                e.get("project_id", "") for e in entry.evidence}:
            try:
                names[project_id] = self.app.projects.get(project_id).title
            except Exception:
                continue
        reuses = self.store.reuses(library_id=entry.id)
        return {"id": entry.id, "title": entry.title, "body": entry.body, "triggers": list(entry.triggers),
                "families": list(entry.families), "status": entry.status, "pinned": entry.pinned,
                "strength": [STRENGTH_WORDS.get(s, s) for s in entry.strength],
                "learned_from": [names.get(s.get("project_id", ""), "a project") for s in entry.sources],
                "reused_in": sorted({names.get(r["project_id"], "a project") for r in reuses
                                     if r["outcome"] == "success"}),
                "failed_in": sorted({names.get(r["project_id"], "a project") for r in reuses
                                     if r["outcome"] == "failure"}),
                "not_for": [l.get("note", "") for l in entry.applicability.get("not_for") or [] if l.get("note")],
                "replaced_by": entry.replaced_by, "created_at": entry.created_at, "updated_at": entry.updated_at}

    def edit(self, library_id: str, *, pinned: bool | None = None, status: str | None = None) -> dict:
        if status is not None and status not in (ACTIVE, RETIRED):
            raise ValueError("A reusable technique can be kept or retired.")
        if status == RETIRED:
            self.retire(library_id, why="Chris retired it")
            status = None
        return self.view(self.store.update(library_id, pinned=pinned, status=status))

    def know(self, project_id: str, text: str) -> dict | None:
        """ "Do we know a good way to write schema migrations?": this project's practices and the library, with
        where each came from. No model. None when the words are not that question."""
        match = _KNOW.match(" ".join((text or "").split()))
        if not match:
            return None
        what = match.group("what").strip() or text
        if re.match(r"^show me the reusable", text.strip(), re.I) and project_id:
            found = self.search("", source_project=project_id, limit=8)
            lines = [f"- {f['title']}" + (f" (worked in {', '.join(f['reused_in'])})" if f["reused_in"] else "")
                     for f in found]
            return {"reply": ("Reusable techniques learned here:\n" + "\n".join(lines)) if lines
                    else "Nothing learned here has become a reusable technique yet.", "library": found, "local": []}
        local = self.practices.remember(project_id, what) if (project_id or "").startswith("prj_") else []
        local = [p for p in local if p["kind"] == "method"][:3]
        shared = [f for f in self.search(what, limit=3) if not (project_id and project_id in
                                                                 self._source_ids(f["id"]))]
        lines = []
        for p in local:
            lines.append(f"- In this project: {p['title']} — {p['body'].get('method', '')[:160]} "
                         f"({', '.join(p['strength']) or 'observed'})")
        for f in shared:
            where = f"learned on {', '.join(f['learned_from'])}"
            if f["reused_in"]:
                where += f"; worked in {', '.join(f['reused_in'])}"
            lines.append(f"- Reusable: {f['title']} — {f['body'].get('method', '')[:160]} ({where})")
        reply = ("Yes:\n" + "\n".join(lines)) if lines else \
            f"Not yet — nothing proven about {what.strip() or 'that'} in this project or the reusable library."
        return {"reply": reply, "local": local, "library": shared}

    def _source_ids(self, library_id: str) -> list[str]:
        return self.store.get(library_id).source_projects

    def words(self, project_id: str, text: str) -> dict | None:
        """Chris's library words in a project: promote, keep here, adopt, or ask what is known. None otherwise."""
        raw = " ".join((text or "").split())
        known = self.know(project_id, raw)
        if known is not None:
            return known
        adopt = _ADOPT.match(raw)
        if adopt:
            return self.adopt(project_id, adopt.group("what"))
        from .practice import HEARD
        if HEARD.search(raw) and (_KEEP_HERE.search(raw) or _PROMOTE.search(raw)):
            # "Remember this as a general technique": the capture of this moment carries the wish (practice.hear).
            return {"reply": "I'll keep that technique in this project only." if _KEEP_HERE.search(raw) else
                    "I'll write that up and make it a reusable technique, if it can be put without project specifics."}
        if _KEEP_HERE.search(raw):
            practice = self._latest(project_id)
            if practice is None:
                return {"reply": "There's no practice in this project yet to keep here."}
            self.keep_local(practice.id)
            return {"reply": f"Kept in this project: “{practice.title}”. It won't be used elsewhere."}
        if _PROMOTE.search(raw):
            practice = self._latest(project_id)
            if practice is None:
                return {"reply": "There's no practice in this project yet to make general."}
            result = self.promote(practice.id, by="chris")
            if result.get("promoted"):
                title = self.store.get(result["library_id"]).title
                return {"reply": f"“{title}” is now a reusable technique; other projects can use it when a task fits.",
                        **result}
            return {"reply": f"I kept “{practice.title}” in this project: {result.get('why')}.", **result}
        return None

    def _latest(self, project_id: str):
        methods = [p for p in self.practices.store.list(project_id) if p.kind == "method"]
        return max(methods, key=lambda p: p.updated_at) if methods else None


def _clean_fields(fields: dict) -> tuple[dict, list[str], list[str], str]:
    body = {k: " ".join(str(fields.get(k) or "").split())[:2400]
            for k in ("situation", "method", "why", "applies_when", "prerequisites")}
    body["method"] = str(fields.get("method")).strip()[:3000]
    body["pitfalls"] = [" ".join(str(p).split())[:300] for p in (fields.get("pitfalls") or [])][:6]
    body["avoid"] = [{"do_not": " ".join(str(a.get("do_not") or "").split())[:300],
                      "because": " ".join(str(a.get("because") or "").split())[:300]}
                     for a in (fields.get("avoid") or []) if isinstance(a, dict) and a.get("do_not")][:6]
    triggers = [t for t in (" ".join(str(t).lower().split())[:40] for t in (fields.get("triggers") or []))
                if t and len(t.split()) <= 4][:6]
    families = [" ".join(str(f).lower().split())[:40] for f in (fields.get("families") or []) if str(f).strip()][:4]
    not_when = " ".join(str(fields.get("not_when") or "").split())[:300]
    return body, triggers, families, not_when


def _conflicts(local, entry: LibraryPractice) -> bool:
    """A local practice for the same kind of task that says not to do what the library practice does."""
    donts = " ".join(a.get("do_not", "") for a in local.body.get("avoid") or [])
    return bool(donts) and len(terms(donts) & terms(entry.body.get("method", ""))) >= 3
