"""One project, from any device: what matters now, one way to say something, one way to act.

The desktop has two rich working systems (the Collective, LAB) with their own screens. A phone — or any small, calm
client — needs the same project through three calls:

- :meth:`ProjectSurface.now` — where the project stands, whether anything is working, whether Verdell needs Chris,
  what happened, and what can be done next. Facts only (no model call), so opening a project is instant.
- :meth:`ProjectSurface.say` — the universal composer: words plus project materials. A project worked in LAB goes
  through LAB (members addressed by name, Think / Do / Plan / Try / Show Me shaped from the words); a Collective-only
  project goes to Verdell in the Collective. Either way it is the project's one conversation.
- :meth:`ProjectSurface.act` — every decision Chris makes on a card: approve or adjust a plan, try it first, keep or
  set aside an experiment, put back / bring back, show me, answer Needs You, fresh start, bring back what Remember
  found.

Nothing here is a second implementation: every call goes to the same LAB, Collective, Brain, Materials and attention
services the desktop uses. Responses carry ids and URLs, never filesystem paths.
"""

from __future__ import annotations

import re

from .. import attention as att
from .. import presence
from ..identity import VERDELL_ID
from ..projects import COLLECTIVE, LAB

_EVENT_LIMIT = 40
#: Words that make a turn about the software itself: LAB's work in a project worked in both systems.
_TECHNICAL = re.compile(
    r"\b(?:fix|bug|bugs|regression|crash|error|errors|exception|test|tests|failing|build|compile|refactor|implement|"
    r"code|function|class|module|script|commit|branch|deploy|endpoint|api|dependency|performance|profile|lint|"
    r"proof|checkpoint|diff|stack trace|traceback|godot|gdscript|scene|shader|physics|collision)\b"
    r"|\b[\w./-]+\.(?:py|gd|tscn|ts|tsx|js|json|toml|yaml|yml|md|css|html|rs|go|java|kt|swift|cs|cpp|c|h)\b", re.I)


class SurfaceRefused(ValueError):
    pass


class ProjectSurface:
    def __init__(self, app) -> None:
        self.app = app

    # ── what matters now ─────────────────────────────────────────────────────
    def projects(self) -> list[dict]:
        out = []
        for project in self.app.projects.list():
            systems = self.app.projects.systems(project.id)
            needs = self.app.attention.open_items(project.id)
            working = self._working(project.id, systems)
            out.append({"id": project.id, "name": project.title, "systems": sorted(systems),
                        "state": self._state_line(project.id), "working": bool(working),
                        "needs_you": len(needs), "updated_at": getattr(project, "updated_at", 0)})
        out.sort(key=lambda p: (-p["needs_you"], not p["working"], -(p["updated_at"] or 0)))
        return out

    def now(self, project_id: str) -> dict:
        return _scrub(self._now(project_id))

    def _now(self, project_id: str) -> dict:
        project = self.app.projects.get(project_id)
        systems = self.app.projects.systems(project_id)
        lab = self.app.lab if LAB in systems and self.app.lab.store.is_lab(project_id) else None
        memories = self.app.brain.memories(project_id)
        experiment = lab._open_experiment(project_id) if lab else None
        waiting = lab._waiting_proposal(project_id) if lab else None
        evidence = self.app.evidence.for_project(project_id, limit=6)
        return {
            "project": {"id": project.id, "name": project.title, "systems": sorted(systems),
                        "stack": (self.app.lab.store.project(project_id).stack.get("languages", []) if lab else [])},
            "state": self._state_line(project_id),
            "settled": self._settled(project_id, memories),
            "threads": [m.text for m in memories if m.kind == "thread"][:3],
            "working": self._working(project_id, systems),
            "needs_you": [self.plain(item) for item in self.app.attention.open_items(project_id)],
            "proposal": self._proposal(waiting) if waiting else None,
            "experiment": self._experiment(experiment) if experiment else None,
            "proof": self._proof(evidence),
            "events": self._events(project_id, lab),
            "next": self._next(project_id, lab),
            "objective": self._objective(project_id),
            "lab": self._lab_facts(project_id, lab),
            "recalled": self.app.brain.recalled(project_id),
            "where": presence.where(self.app, project_id).get("client", ""),
        }

    def _state_line(self, project_id: str) -> str:
        memories = self.app.brain.memories(project_id)
        return next((m.text for m in reversed(memories) if m.kind == "state"), "")

    def _settled(self, project_id: str, memories) -> list[dict]:
        canon = [{"kind": "canon", "text": f"{e.title}: {e.content}" if e.content else e.title}
                 for e in self.app.canon.list(project_id)]
        decided = sorted((m for m in memories if m.kind in ("decision", "constraint")),
                         key=lambda m: (m.pinned, m.created_at), reverse=True)
        return (canon + [{"kind": m.kind, "text": m.text} for m in decided])[:4]

    def _working(self, project_id: str, systems) -> dict | None:
        lab = self.app.lab
        if LAB in systems and lab.store.is_lab(project_id):
            running = lab._running(project_id)
            if running is not None:
                view = lab._working_view(running)
                team = self._team(view.get("turn_id", "")) if view.get("team") or view.get("turn_id") else None
                return {"activity": view.get("activity") or "Working", "mode": view.get("mode", ""),
                        "experiment": bool(view.get("experiment")), "team": team}
        rows = self.app.work.active(project_id)
        if not rows:
            return None
        first = rows[0]
        return {"activity": first.get("detail") or first.get("title") or "Working", "mode": "",
                "experiment": False, "team": {"count": len(rows), "agents": [
                    {"name": r.get("name", ""), "doing": r.get("title", ""), "state": "working"} for r in rows[:4]]}
                if len(rows) > 1 else None}

    def _team(self, turn_id: str) -> dict | None:
        if not turn_id:
            return None
        agents = self.app.lab.agents.for_turn(turn_id)
        if not agents:
            return None
        return {"count": len(agents), "agents": [
            {"name": a.label.split(" · ")[0], "role": a.role, "state": a.state,
             "finding": " ".join((a.report or "").split())[:240]} for a in agents]}

    def _proposal(self, turn) -> dict:
        p = turn.proposal or {}
        return {"turn_id": turn.id, "title": p.get("title") or turn.text, "summary": p.get("summary", ""),
                "steps": list(p.get("approach") or [])[:8], "changes": list(p.get("touches") or [])[:6],
                "proof": list(p.get("proof") or [])[:4], "size": p.get("size", ""),
                "settled_by": (p.get("team") or {}).get("settled_by", ""),
                "actions": ["approve", "try", "discard", "adjust"]}

    def _experiment(self, turn) -> dict:
        state = {"proven": "proven in the copy", "unproven": "not proven yet"}.get(turn.state, turn.state)
        who = (turn.context.get("specialist") or {}).get("name", "")
        return {"turn_id": turn.id, "title": (turn.proposal or {}).get("title") or turn.text, "state": state,
                "by": who, "files": len((turn.changes or {}).get("files") or []),
                "actions": ["keep", "show", "set_aside"]}

    def _proof(self, evidence) -> dict | None:
        if not evidence:
            return None
        latest = evidence[0]
        return {"kind": latest.kind, "title": latest.title, "verdict": latest.verdict, "passed": latest.passed,
                "system": latest.system, "at": latest.created_at,
                "materials": [self._ref(i) for i in latest.artifact_ids[:6] if self._ref(i)]}

    def _ref(self, artifact_id: str) -> dict | None:
        try:
            card = self.app.materials.card(artifact_id)
        except Exception:
            return None
        return {k: card[k] for k in ("id", "name", "family", "role", "media_type", "urls")}

    def _events(self, project_id: str, lab) -> list[dict]:
        """The project's one conversation with the results that belong in it, oldest first."""
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        events: list[dict] = []
        if conversation is not None:
            for m in self.app.conversations.messages(conversation.id)[-_EVENT_LIMIT:]:
                events.append({"kind": "message", "at": m.created_at, "id": m.id, "role": m.role,
                               "author": "Chris" if m.role == "user" else (m.author or "Verdell"),
                               "text": _clean(m.content), "materials": [
                                   {k: c[k] for k in ("id", "name", "family", "role", "media_type", "urls")}
                                   for c in self.app.materials.for_message(m.id)]})
            if lab is not None:
                for turn in lab.store.turns(project_id, conversation_id=conversation.id)[-_EVENT_LIMIT:]:
                    card = self._turn_card(turn)
                    if card:
                        events.append(card)
        events.sort(key=lambda e: e["at"])
        return events[-_EVENT_LIMIT:]

    def _turn_card(self, turn) -> dict | None:
        at = max(turn.updated_at, turn.created_at + 1)
        who = (turn.context.get("specialist") or {}).get("name", "")
        if turn.mode == "show" and turn.evidence:
            ev = turn.evidence
            return {"kind": "evidence", "at": at, "turn_id": turn.id, "verdict": ev.get("verdict", ""),
                    "shown": ev.get("shown"), "materials": [r for r in (self._ref(a["id"]) for a in
                                                                        ev.get("artifacts", [])) if r],
                    "closed": ev.get("closed") or []}
        if turn.mode in ("act", "try") and turn.state in ("proven", "unproven", "changed", "no_changes", "undone",
                                                          "set_aside", "failed", "stopped"):
            proof = turn.proof or {}
            return {"kind": "result", "at": at, "turn_id": turn.id, "state": turn.state, "by": who,
                    "title": (turn.proposal or {}).get("title") or turn.text,
                    "files": [f.get("path", "").rsplit("/", 1)[-1] for f in (turn.changes or {}).get("files", [])][:8],
                    "proof": [{"label": r.get("label"), "passed": r.get("passed")} for r in proof.get("results", [])],
                    "experiment": turn.as_product().get("experiment"), "actions": _result_actions(turn)}
        return None

    def _objective(self, project_id: str) -> dict | None:
        """The project's objective, as attention mode states it (confirmed or likely). From facts, no model call."""
        focus = getattr(self.app, "focus", None)
        if focus is None:
            return None
        try:
            objective = focus.now(project_id).get("objective")
        except Exception:
            return None
        if not objective or not objective.get("text"):
            return None
        return {"text": objective["text"], "confirmed": bool(objective.get("confirmed"))}

    def _lab_facts(self, project_id: str, lab) -> dict | None:
        """What LAB's pulse knows, for a small screen: the branch and how much is uncommitted, how work is proven here,
        how the last change ended, and what could come next. Counts and labels only; the pulse's paths stay here."""
        if lab is None:
            return None
        try:
            pulse = lab.pulse(project_id)
        except Exception:
            return None
        git = pulse.get("git") or {}
        last = pulse.get("last_result")
        session = pulse.get("last_session")
        model = pulse.get("model") or {}
        return {
            "git": bool(git.get("git")), "branch": git.get("branch") or "",
            "uncommitted": len(git.get("dirty") or []),
            "folder_missing": bool((pulse.get("project") or {}).get("missing")),
            "proof_checks": [str(p.get("label") or "") for p in pulse.get("proof") or []],
            "last_result": {
                "turn_id": last["id"], "title": (last.get("proposal") or {}).get("title") or last.get("text", ""),
                "state": last.get("state", ""), "checkpoint": bool(last.get("checkpoint")),
                "proof": [{"label": r.get("label"), "passed": r.get("passed")}
                          for r in (last.get("proof") or {}).get("results", [])],
            } if last else None,
            "last_session": {"title": session.get("title", ""), "summary": session.get("summary", "")}
            if isinstance(session, dict) else None,
            "suggestions": list(pulse.get("suggestions") or []),
            "model": {"chosen": (model.get("chosen") or None), "automatic": model.get("automatic") or {}},
        }

    def _next(self, project_id: str, lab) -> str:
        if lab is None:
            return ""
        try:
            suggestions = lab.pulse(project_id).get("suggestions") or []
        except Exception:
            return ""
        return suggestions[0] if suggestions else ""

    # ── Needs You in plain words ─────────────────────────────────────────────
    def plain(self, item) -> dict:
        """A Needs You item as a decision about the project: the question, the choices, and (behind Details) what
        the machinery actually asked."""
        payload = item.payload or {}
        who = self.app.work.name_of(self.app.executions.get(item.execution_id).member_id) \
            if getattr(item, "execution_id", "") and _exists(self.app, item.execution_id) else "Verdell"
        question, choices = item.title, [{"label": o.capitalize(), "response": o} for o in
                                         (payload.get("options") or att._default_options(item.kind))]
        if item.kind == att.APPROVAL and payload.get("visible"):
            question = (f"{who} would like to show this on your desktop screen for a moment. It stays off-screen "
                        "unless you say yes.")
            choices = [{"label": "Allow once", "response": "approve", "primary": True},
                       {"label": "Keep it off-screen", "response": "reject"}]
        elif item.kind == att.APPROVAL:
            first = next((l for l in item.detail.splitlines() if l.strip()), "")
            question = f"{who} wants to run something consequential: {first[:160]}"
            choices = [{"label": "Allow", "response": "approve", "primary": True},
                       {"label": "Don't", "response": "reject"}]
        elif item.kind == att.ACCESS:
            folder = str(payload.get("path") or "").rstrip("/").rsplit("/", 1)[-1] or "a folder"
            verb = "change" if payload.get("mode") == "write" else "read"
            question = f"Let {who} {verb} files in “{folder}”?"
            choices = [{"label": "Allow", "response": "approve", "primary": True},
                       {"label": "Deny", "response": "reject"}]
        elif item.kind == att.CANON:
            text = re.sub(r"^Make Canon:\s*", "", item.title)
            question = f"Make this true for the whole project? “{text}”"
            choices = [{"label": "Make it Canon", "response": "approve", "primary": True},
                       {"label": "Not now", "response": "reject"}]
        elif choices:
            choices[0]["primary"] = True
        return {"id": item.id, "kind": item.kind, "question": question, "choices": choices,
                "details": _clean(item.detail), "at": getattr(item, "created_at", 0)}

    # ── say ──────────────────────────────────────────────────────────────────
    def say(self, project_id: str, text: str, *, materials=(), mode: str = "", system: str = "") -> dict:
        """The universal composer. The project stays the centre; the working system is chosen for this turn."""
        text = (text or "").strip()
        if not text:
            raise SurfaceRefused("Say what you want.")
        client = presence.request_client() or ""
        presence.mark(self.app, project_id, client or "desktop")  # for display only
        chosen, why = self.route(project_id, text, mode=mode, system=system)
        if chosen == LAB:
            result = self.app.lab.send(project_id, text, mode=mode, materials=list(materials), client=client)
            return {"system": LAB, "why": why, "steered": bool(result.get("steered")),
                    "turn_id": (result.get("turn") or {}).get("id", ""),
                    # Objective words and attention-mode "what next?" are answered at once, with no turn.
                    **({"reply": result["said"]} if result.get("said") else {})}
        reply = self.app.product.say(project_id, text, file_ids=list(materials))
        return {"system": COLLECTIVE, "why": why, "pending": bool(reply.get("pending")),
                "reply": reply.get("reply", "")}

    def route(self, project_id: str, text: str, *, mode: str = "", system: str = "") -> tuple[str, str]:
        """Which working system takes this turn, and why. Per turn, never per project: a project worked in both
        systems goes to the one this request is for.

        In order: an explicit choice (the ``system`` field, or the words "in LAB" / "in the Collective"); work
        already under way (a running LAB turn, an open experiment, a plan waiting for an answer); a Collective member
        addressed by name, or a team asked for (both run through the member and Agent Room machinery); then the
        words themselves — a change, an experiment, Show Me, or anything about code, files, tests or the build is
        LAB; direction, taste, story and conversation are the Collective."""
        systems = self.app.projects.systems(project_id)
        has_lab = LAB in systems and self.app.lab.store.is_lab(project_id)
        has_collective = COLLECTIVE in systems
        if has_lab and not has_collective:
            return LAB, "this project is worked in LAB"
        if has_collective and not has_lab:
            return COLLECTIVE, "this project is worked in the Collective"
        if not has_lab and not has_collective:
            raise SurfaceRefused("This project is not worked in the Collective or LAB.")
        explicit = (system or "").strip().lower()
        if explicit in (LAB, COLLECTIVE):
            return explicit, "you chose it"
        if re.search(r"\b(?:in|to|with|use|on) (?:the )?lab\b|^lab[:,]", text, re.I):
            return LAB, "you asked for LAB"
        if re.search(r"\b(?:in|to|with|ask) the collective\b|^collective[:,]", text, re.I):
            return COLLECTIVE, "you asked for the Collective"
        lab = self.app.lab
        if lab._running(project_id) is not None:
            return LAB, "LAB work is running; this steers it"
        if lab._open_experiment(project_id) is not None:
            return LAB, "an experiment is open in LAB"
        if lab._waiting_proposal(project_id) is not None:
            return LAB, "a LAB plan is waiting for your answer"
        from ..lab import team as team_mod
        from ..lab.shaping import shape
        shaped = shape(text)
        wanted = mode or shaped.mode
        if team_mod.read(text, wanted, self.app.members.list()) is not None:
            return LAB, "a team was asked for (Agent Room)"
        if lab._addressed(project_id, text) is not None:
            return LAB, "a member was addressed by name; they answer as themselves"
        if wanted in ("act", "try", "show") or _TECHNICAL.search(text):
            return LAB, "a change, an experiment, Show Me, or the project's code"
        return COLLECTIVE, "direction and conversation"

    # ── act ──────────────────────────────────────────────────────────────────
    def act(self, project_id: str, action: str, *, target: str = "", text: str = "", materials=()) -> dict:
        presence.mark(self.app, project_id)
        lab = self.app.lab
        if action == "respond":
            item = self.app.attention.get(target)
            if item.project_id and item.project_id != project_id:
                raise LookupError("That is not this project's.")
            return {"result": self.app.product.respond_attention(target, text or "approve")}
        if action == "fresh_start":
            if self._system(project_id) == LAB:
                return lab.close_session(project_id)
            return {"session": _session(self.app.brain.close_session(project_id, system=COLLECTIVE))}
        if action == "remember":
            return self.app.brain.remember(project_id, text)
        if action == "bring_back":
            return self.app.brain.use(project_id, texts=[text] if text else [], materials=list(materials))
        if action == "stop":
            return lab.stop(project_id)
        turn = lab.store.turn(target)
        if turn.project_id != project_id:
            raise LookupError("That is not this project's.")
        handlers = {
            "approve": lambda: lab.approve(turn.id),
            "try": lambda: lab.approve(turn.id, isolated=True),
            "discard": lambda: lab.discard(turn.id),
            "adjust": lambda: lab.adjust(turn.id, text),
            "keep": lambda: lab.keep(turn.id),
            "keep_anyway": lambda: lab.keep(turn.id, force=True),
            "set_aside": lambda: lab.set_aside(turn.id),
            "here": lambda: lab.redo_here(turn.id),
            "show": lambda: lab.show(turn.id),
            "put_back": lambda: lab.undo(turn.id),
            "bring_back_change": lambda: lab.redo(turn.id),
            "prove": lambda: lab.prove(turn.id),
        }
        if action not in handlers:
            raise SurfaceRefused(f"Unknown action {action!r}.")
        handlers[action]()
        return {"ok": True}

    def _system(self, project_id: str) -> str:
        systems = self.app.projects.systems(project_id)
        return LAB if LAB in systems and self.app.lab.store.is_lab(project_id) else COLLECTIVE


def _result_actions(turn) -> list[str]:
    if turn.as_product().get("experiment") == "open":
        return ["keep", "show", "set_aside"]
    if turn.state == "undone":
        return ["bring_back_change"]
    if turn.state in ("proven", "unproven", "changed") and turn.checkpoint:
        return ["show", "put_back"]
    return []


_KEEP = frozenset({"urls", "id", "turn_id", "message_id", "content", "download"})


def _scrub(value, key: str = ""):
    """Every text a client shows, free of filesystem paths (a live activity line can quote a command)."""
    if isinstance(value, dict):
        return {k: (v if k in _KEEP else _scrub(v, k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, key) for v in value]
    if isinstance(value, str) and "/" in value:
        return _clean(value)
    return value


def _clean(text: str) -> str:
    """No filesystem paths or runtime MEDIA lines in anything a client shows."""
    text = re.sub(r"^MEDIA:\S+\s*$", "", text or "", flags=re.M)
    text = re.sub(r"(?<![\w.])(?:/tmp|/home|/var|/Users|/root|/opt|/srv)/[^\s`'\")\]]+",
                  lambda m: "…/" + m.group(0).rstrip("/").rsplit("/", 1)[-1], text)
    return text.strip()


def _session(session) -> dict | None:
    return session.as_product() if session is not None and hasattr(session, "as_product") else session


def _exists(app, execution_id: str) -> bool:
    try:
        app.executions.get(execution_id)
        return True
    except LookupError:
        return False
