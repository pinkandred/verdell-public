"""The universal input on Home: one sentence, routed into the systems that already exist.

Explicit words decide, deterministically, in this order:

1. **open** — "Open Saltmarsh": navigation, no model.
2. **history** — "What changed in Northlight?", "why did we…": that project's Time Machine (all projects, when none is
   named and the question is "what changed?").
3. **resume** — "Resume", "Continue Verdell", "where was I?", "finish the thing I was doing yesterday": the resume point.
4. **next** — "What should I work on?": Home's own Now, from project facts.
5. **remember** — "Remember to revisit the portal later": an open thread in that project's Brain.
6. **work** — anything else is work for one project, handed to the project surface exactly as if it were said inside
   the project (LAB or the Collective per turn, members addressed by name, a model named in the words).

The project comes from the words: a project's name, or a Collective member's name when only one project has them. If
it cannot be named with confidence Verdell asks one short question instead of guessing. A decision provider is asked in shadow which
project it would pick (``home_project``), for calibration only; it never routes.
"""

from __future__ import annotations

import re

from ..lab import team as team_mod
from ..steering.focus import NEXT_QUESTION

_OPEN = re.compile(r"^(?:please\s+)?(?:open|go to|switch to|take me to|jump to|bring up)\s+(?:the\s+)?(?P<rest>.+?)"
                   r"(?:\s+project)?\s*[.!?]*$", re.I)
_HISTORY = re.compile(r"\bwhat(?:'s|\s+has|\s+have)?\s+(?:changed|happened)\b|\bcatch me up\b|\bwhy did (?:we|i)\b|"
                      r"\bwhen did (?:we|i)\b|\bwhat did we (?:try|use|do|have) before\b|\bshow me what changed\b|"
                      r"\bwhat (?:was|were) (?:true|current)\b", re.I)
_RESUME = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:resume(?:\s+me)?|continue|carry on|keep going|pick (?:it|things|up)"
                     r"(?: back)?(?: up)?(?: where (?:i|we) left off)?|where (?:was i|were we|did (?:i|we) leave off)|"
                     r"what was i (?:doing|working on)|(?:continue|finish|resume) (?:the thing|what|whatever) (?:i|we) "
                     r"(?:was|were) (?:doing|working on)|back to (?:it|work))\b", re.I)
_CONTINUE_PROJECT = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:continue|resume|carry on with|pick up|back to)\s+(?:the\s+)?"
                               r"(?P<rest>.+?)(?:\s+(?:work|project|stuff))?\s*[.!?]*$", re.I)
_SCHEDULING = re.compile(r"\b(?:tonight|overnight|tomorrow|every (?:day|morning|night|monday|tuesday|wednesday|"
                         r"thursday|friday|saturday|sunday)|when \w+ (?:is available|comes back|recovers))\b", re.I)
_REMEMBER = re.compile(r"^(?:please\s+)?remember\s+(?:to\s+|that\s+)?(?P<what>.+?)\s*[.!]*$", re.I)


class HomeIntent:
    def __init__(self, app, home) -> None:
        self.app = app
        self.home = home

    def say(self, text: str) -> dict:
        raw = " ".join((text or "").split())
        if not raw:
            raise ValueError("Say what you want.")
        projects = self.app.projects.list()
        named = self.named_projects(raw, projects)
        if len(named) > 1:
            return self._ask(raw, named, "You named more than one project. Which one is this for?")
        project = named[0] if named else None

        opened = _OPEN.match(raw)
        if opened and project is not None and self._only_name(opened.group("rest"), project):
            return {"kind": "open", "project": _ref(project), "system": self._system(project.id),
                    "reply": f"Opening {project.title}."}

        if _HISTORY.search(raw):
            if project is None and len(projects) != 1:
                recent = self.home.recently(since=0, limit=5)
                lines = [f"{r['project']['name']}: {r['summary']}" for r in recent]
                return {"kind": "history", "project": None, "reply": "\n".join(lines) or "Nothing worth noting yet.",
                        "events": recent}
            project = project or projects[0]
            # The project's name picked the project; it is not what the question is about inside it.
            answer = self.app.history.ask(project.id, _without_project(raw, project, projects))
            return {"kind": "history", "project": _ref(project), "system": self._system(project.id),
                    "reply": answer.get("answer", ""), "events": answer.get("events", [])[:3]}

        continued = _CONTINUE_PROJECT.match(raw)
        if _RESUME.match(raw) or (continued and project is not None and self._only_name(continued.group("rest"),
                                                                                         project)):
            resumed = self.home.resume(project.id if project is not None else "")
            return {"kind": "resume", "project": resumed.get("project"), "system": resumed.get("system", ""),
                    "reply": "\n".join(resumed["lines"]), "lines": resumed["lines"]}

        from ..unattended import words as unattended_words
        later = unattended_words(self.app, project.id if project is not None else "", raw)
        if later is not None:
            # "What did you do while I was away?", "what do I have scheduled?", "run the Verdell tests tonight".
            return {"kind": "scheduled", "project": _ref(project) if project is not None else None,
                    "reply": later["reply"]}
        if project is None and _SCHEDULING.search(raw) and len(projects) > 1:
            return self._ask(raw, self._likely(projects), "Which project should that run in?")

        known = self.app.brain.practices.library.know(project.id if project is not None else "", raw)
        if known is not None:
            # "Do we know a good way to…", "what has Verdell learned about…": practices, local and reusable.
            return {"kind": "know", "project": _ref(project) if project is not None else None,
                    "reply": known["reply"]}

        if NEXT_QUESTION.match(raw):
            if project is not None:
                return {"kind": "next", "project": _ref(project), "system": self._system(project.id),
                        "reply": self.app.focus.answer(project.id)}
            return {"kind": "next", "project": None, "reply": self.next_line()}

        remember = _REMEMBER.match(raw)
        if project is None:
            member_projects = self._member_projects(raw, projects)
            if len(member_projects) == 1:
                project = member_projects[0]
            elif len(member_projects) > 1:
                return self._ask(raw, member_projects, "Which project is this for?")
        if project is None and len(projects) == 1:
            project = projects[0]
        if project is None:
            return self._ask(raw, self._likely(projects), "Which project is this for?")
        if remember:
            what = _without_project(remember.group("what"), project, projects)
            self.app.brain.store.add_memory(project_id=project.id, kind="thread", text=what, why="Told by Chris",
                                            source={"by": "chris", "via": "home"})
            return {"kind": "remember", "project": _ref(project), "system": self._system(project.id),
                    "reply": f"I'll keep that with {project.title}: {what}."}
        said = self.home.surface.say(project.id, raw)
        return {"kind": "work", "project": _ref(project), "system": said.get("system", ""),
                "why": said.get("why", ""), "turn_id": said.get("turn_id", ""), "reply": said.get("reply", "")}

    # ── the project the words name ───────────────────────────────────────────
    def named_projects(self, text: str, projects=None) -> list:
        """Projects named in the words: a full name, or a distinctive first word of a longer name."""
        projects = projects if projects is not None else self.app.projects.list()
        lowered = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
        found = []
        for project in projects:
            for alias in _aliases(project.title, projects):
                if f" {alias} " in lowered:
                    found.append(project)
                    break
        return found

    def _only_name(self, rest: str, project) -> bool:
        cleaned = re.sub(r"[^a-z0-9]+", " ", rest.lower()).strip()
        cleaned = re.sub(r"^(?:the|my|our)\s+", "", cleaned)
        cleaned = re.sub(r"\s+(?:project|work|stuff|in lab|in the collective)$", "", cleaned)
        return cleaned in _aliases(project.title, self.app.projects.list())

    def _member_projects(self, text: str, projects) -> list:
        names: dict[str, str] = {}
        for member in self.app.members.list():
            names.setdefault(member.name.lower(), member.id)
            names.setdefault(member.name.split()[0].lower(), member.id)
        hit = team_mod.addressed(text, names)
        if hit is None:
            return []
        member_id = hit[0]
        return [p for p in projects if any(m.id == member_id for m in self.app.members.list_project(p.id))]

    def _likely(self, projects) -> list:
        dated = sorted(projects, key=lambda p: -self.home.last_activity(p.id))
        return dated[:3]

    def _ask(self, text: str, candidates, question: str) -> dict:
        candidates = list(candidates)
        self._shadow(text, candidates)
        names = [p.title for p in candidates]
        listed = " or ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + f" or {names[-1]}"
        return {"kind": "ask", "project": None, "reply": f"{question.rstrip('?')} — {listed}?" if names else question,
                "choices": [_ref(p) for p in candidates]}

    def _shadow(self, text: str, candidates) -> None:
        """Which project a decision provider would pick, recorded beside the rule's question. Never used to route."""
        if len(candidates) < 2:
            return
        try:
            from ..steering.engine import safely
            questions = {f"is_project_{n}": f"Is Chris's message most likely about project {n}?"
                         for n in range(1, len(candidates[:5]) + 1)}
            safely(getattr(self.app, "decisions", None), "home_project",
                   {"message": text[:600], "projects": [f"{n}. {p.title}" for n, p in enumerate(candidates[:5], 1)]},
                   origin="home.say", subject=text[:120], questions=questions, authority={"_kind": "ask"})
        except Exception:
            pass

    def next_line(self) -> str:
        view = self.home.view(visit=False)
        now = view["now"]
        if now.get("action"):
            tail = " Everything else can wait." if now.get("can_wait") else ""
            return f"Next: {now['action']} ({now['project']['name']}) {now['why']}{tail}".replace(" .", ".")
        resume = now.get("resume")
        return now.get("none", "") + (f" {resume['line']}." if resume else "")

    def _system(self, project_id: str) -> str:
        from ..projects import COLLECTIVE, LAB
        systems = self.app.projects.systems(project_id)
        return LAB if LAB in systems and self.app.lab.store.is_lab(project_id) else COLLECTIVE


def _aliases(title: str, projects) -> set[str]:
    base = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    if not base:
        return set()
    aliases = {base}
    words = base.split()
    if len(words) > 1 and len(words[0]) >= 4:
        # "Verdell" names "verdell-next" when no other project starts with it.
        others = [re.sub(r"[^a-z0-9]+", " ", p.title.lower()).split()[:1] for p in projects if p.title != title]
        if [words[0]] not in others:
            aliases.add(words[0])
    return aliases


def _without_project(text: str, project, projects=()) -> str:
    cleaned = text
    for alias in sorted(_aliases(project.title, projects or [project]) | {project.title.lower()}, key=len, reverse=True):
        pattern = r"[\s\-_]+".join(re.escape(w) for w in alias.split())
        cleaned = re.sub(rf"\s*\b(?:in|for|on|of|with|about)\s+(?:the\s+)?{pattern}\b", "", cleaned, flags=re.I)
        cleaned = re.sub(rf"\b{pattern}(?:'s)?\s*", "", cleaned, flags=re.I)
    return " ".join(cleaned.split()).rstrip(" .") or text


def _ref(project) -> dict:
    return {"id": project.id, "name": project.title}
