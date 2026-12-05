"""Verdell Home: what matters right now, across every project. Not a dashboard: an answer.

Home answers three questions, in this order: what needs Chris, what is already moving, and what he should do next. It
is a *view over project state that already exists*; nothing here keeps projects, tasks or executions of its own:

* **Now** — one action. Each project's own focus (:mod:`verdell.steering.focus`) proposes its candidates with its usual
  deterministic weights; Home takes the strongest across projects, breaking ties by momentum. Only something that
  actually blocks work or moves an objective can be *the* next thing: when the best a project can offer is an open
  thread, Home says nothing is blocking and offers where to resume instead. No deadline or urgency is ever invented.
* **Needs You** — only decisions Verdell cannot make: open attention items that ask for Chris, a Collective proposal or
  concept awaiting his reaction, and LAB plans waiting for a go-ahead. Sorted by what they block, not by age. Each keeps
  its project, system and the action that answers it, and is answered through the same backend call as inside the
  project.
* **In Motion** — work already under way or waiting on its own (running, proving, repairing, reviewing, an experiment
  ready to look at, a provider wait that does not need Chris). Finished work is not here; it is in Recently.
* **Projects** — each in a line or two: what it is about now, what is happening, whether it needs Chris, what is next.
  Momentum (how recently and how often it was meaningfully worked on) orders them and lets quiet ones stay quiet.
* **Recently** — Time Machine events worth knowing, since the previous visit: decisions, accepted and proven work, kept
  or set-aside experiments, restores, practices, fallbacks that changed who did the work. Never requests, retries,
  bookkeeping or file-level noise. What was shown on an earlier visit is not shown again.

Boundaries: Home reads each project's summary facts only (objective, focus candidates, attention, work state, history
summaries). No project's Brain, materials or conversation is ever put in another project's context. No model is called
to build Home.

Global state is one settings entry, ``home:state``: when Chris last looked, and where the current visit's "since"
starts.
"""

from __future__ import annotations

import logging
import time

from .. import attention as att
from ..history import events as history
from ..projects import COLLECTIVE, LAB

log = logging.getLogger("verdell.home")

#: A Home load after this long away starts a new visit (Recently then shows what happened since the last one).
VISIT_GAP = 30 * 60
#: With no previous visit, Recently looks back this far.
FIRST_LOOK = 3 * 24 * 3600
#: Momentum windows.
ACTIVE_WITHIN, RECENT_WITHIN = 3 * 24 * 3600, 14 * 24 * 3600
#: Only these can be *the* next thing: they block work or are the objective's own next step.
NOW_FLOOR = 60
#: Time Machine kinds worth a line on Home. Headline events always count; these ordinary ones do too.
_RECENT_KINDS = frozenset({
    "objective.set", "canon.accepted", "canon.retired", "memory.replaced", "practice.captured", "practice.improved",
    "practice.avoid_recorded", "practice.promoted", "scheduled.ran", "scheduled.resumed", "provider.fallback", "provider.unavailable", "review.accepted", "review.rejected",
    "restore.performed", "restore.undone", "proposal.approved", "experiment.kept", "experiment.set_aside",
    "work.proven", "work.unproven", "work.changed", "change.undone", "change.redone", "proof.passed", "proof.failed",
    "work.shown", "evidence.shown"})
#: Never on Home, whatever their weight: requests, questions and their answers (Needs You shows those), access and
#: bookkeeping.
_NOISE = frozenset({"work.requested", "needs_you.raised", "needs_you.resolved", "material.access", "material.added",
                    "evidence.filed", "member.contributed", "proposal.ready", "proposal.failed", "memory.added",
                    "memory.corrected", "objective.cleared"})
#: Things that happen *to* a project, not work Chris did in it: they do not make a project "where he was".
_NOT_ACTIVITY = frozenset({"needs_you.raised", "needs_you.resolved", "material.access", "evidence.filed"})
#: What a Needs You item blocks, most first (a running agent waiting on an approval beats a question about taste).
_BLOCKING = {att.APPROVAL: 0, att.ACCESS: 0, "plan": 1, att.DECISION: 2, att.CREDENTIAL: 2, "proposal": 2, "concept": 2,
             att.START: 3,
             att.BUDGET: 3, att.CANON: 4, att.COMPLETION: 5}
_IN_MOTION_STATES = {"working": "running", "planning": "working out an approach", "proving": "proving",
                     "repairing": "repairing", "reviewing": "under review"}


class HomeService:
    def __init__(self, app) -> None:
        self.app = app
        self._surface = None

    @property
    def surface(self):
        if self._surface is None:
            from ..application.project_surface import ProjectSurface
            self._surface = ProjectSurface(self.app)
        return self._surface

    # ── the page ─────────────────────────────────────────────────────────────
    def view(self, *, visit: bool = True, now: float | None = None) -> dict:
        """Everything Home shows, in one call, from facts. ``visit`` records that Chris looked (a poll passes False)."""
        now = time.time() if now is None else now
        since = self._since(now, visit=visit)
        adhd = self._adhd()
        cards, candidates, needs, motion = [], [], [], []
        for project in self.app.projects.list():
            try:
                card, project_candidates, project_needs, project_motion = self._project(project, now)
            except Exception:
                log.exception("reading project %s for Home failed", project.id)
                continue
            cards.append(card)
            candidates += project_candidates
            needs += project_needs
            motion += project_motion
        needs.sort(key=lambda n: (_BLOCKING.get(n["kind"], 3), -n["momentum"], -n["at"]))
        cards.sort(key=_card_order)
        # Everything that needs Chris is one class for Now, ordered as Needs You is: by what it blocks.
        blocking = {f"needs:{n['id']}": _BLOCKING.get(n["kind"], 3) for n in needs}
        for c in candidates:
            if c["kind"] == "needs_you":
                c["weight"], c["blocks"] = 100, blocking.get(c["key"], 3)
        now_item = self._now(candidates, cards)
        recent = self.recently(since=since, now=now, limit=3 if adhd else 5)
        quiet = [c for c in cards if c["momentum"] == "quiet"]
        shown = [c for c in cards if c["momentum"] != "quiet"] if adhd else cards
        return _public({
            "now": now_item,
            "needs_you": needs[:3] if adhd else needs[:6],
            "needs_you_more": max(0, len(needs) - (3 if adhd else 6)),
            "in_motion": motion,
            "projects": shown,
            "quiet": len(quiet) if adhd else 0,
            "recently": recent,
            "since": since,
            "adhd": adhd,
            # How much is scheduled (a quiet disclosure on Home; the items live with their projects).
            "scheduled": len(self.app.unattended.everything()),
        })

    # ── one project, compactly ───────────────────────────────────────────────
    def _project(self, project, now: float):
        focus = self.app.focus
        pid = project.id
        systems = self.app.projects.systems(pid)
        system = LAB if LAB in systems and self.app.lab.store.is_lab(pid) else COLLECTIVE
        objective = focus.objective(pid)
        last = self.last_activity(pid)
        active_days = self._active_days(pid, now)
        needs = self._needs(project, system, now)
        motion = self._motion(project, system)
        age = now - last if last else float("inf")
        if needs:
            momentum = "needs_you"
        elif motion or age < ACTIVE_WITHIN or active_days >= 3:
            momentum = "active"
        elif age < RECENT_WITHIN:
            momentum = "recent"
        else:
            momentum = "quiet"
        score = _momentum_score(age, active_days)
        for n in needs:
            n["momentum"] = score
        candidates = []
        for item in focus.candidates(pid):
            if item.stale:
                continue
            candidates.append({"project": {"id": pid, "name": project.title}, "system": system, "key": item.key,
                               "kind": item.kind, "action": item.action, "why": item.why, "weight": item.weight,
                               "momentum": score, "at": item.at})
        next_line = ""
        best = max((c for c in candidates if c["kind"] != "needs_you"), key=lambda c: c["weight"], default=None)
        if best is not None and best["weight"] >= 30:
            next_line = _short(best["action"], 110)
        about = objective["text"] if objective else self._state_line(pid)
        card = {
            "id": pid, "name": project.title, "system": system, "systems": sorted(systems),
            "about": _short(about, 110), "objective_confirmed": bool(objective and objective.get("confirmed")),
            "happening": next((m["what"] for m in motion if not m.get("scheduled_id")), ""),
            "needs_you": {"count": len(needs), "first": needs[0]["question"] if needs else ""},
            "next": next_line, "momentum": momentum, "last_active": last,
        }
        return card, candidates, needs, motion

    def _state_line(self, project_id: str) -> str:
        memories = self.app.brain.memories(project_id)
        return next((m.text for m in reversed(memories) if m.kind == "state"), "")

    def last_activity(self, project_id: str) -> float:
        """The last meaningful thing that happened in the project: Chris or work, never a background retry."""
        latest = self.app.focus.last_activity(project_id)
        events = [e for e in self.app.history.events.list(project_id, min_weight=history.ORDINARY, limit=40)
                  if e.kind not in _NOT_ACTIVITY and not e.kind.startswith("provider.")]
        if events:
            latest = max(latest, events[-1].at)
        return latest

    def _active_days(self, project_id: str, now: float) -> int:
        """On how many of the last seven days the project was meaningfully worked on. Not shown: it only orders."""
        events = [e for e in self.app.history.events.list(project_id, since=now - 7 * 86400,
                                                          min_weight=history.ORDINARY, limit=400)
                  if e.kind not in _NOT_ACTIVITY and not e.kind.startswith("provider.")]
        return len({time.strftime("%Y-%m-%d", time.localtime(e.at)) for e in events})

    # ── Needs You ────────────────────────────────────────────────────────────
    def _needs(self, project, system: str, now: float) -> list[dict]:
        pid = project.id
        out = []
        for item in self.app.attention.open_items(pid):
            if not item.needs_user:
                continue
            plain = self.surface.plain(item)
            out.append({"id": item.id, "kind": item.kind, "project": {"id": pid, "name": project.title},
                        "system": system, "question": plain["question"], "choices": plain["choices"],
                        "answer": {"via": "attention", "item_id": item.id}, "at": item.created_at})
        try:
            for item in self.app.product._project_attention(pid):
                out.append({"id": item["id"], "kind": item.get("kind", att.DECISION),
                            "project": {"id": pid, "name": project.title}, "system": COLLECTIVE,
                            "question": item.get("title", ""), "choices": [],
                            "answer": {"via": "open", "system": COLLECTIVE}, "at": item.get("created_at", now)})
        except Exception:
            log.debug("Collective attention for %s unavailable", pid, exc_info=True)
        if system == LAB:
            waiting = self.app.lab._waiting_proposal(pid)
            if waiting is not None:
                title = (waiting.proposal or {}).get("title") or waiting.text[:80]
                out.append({"id": f"plan:{waiting.id}", "kind": "plan", "project": {"id": pid, "name": project.title},
                            "system": LAB, "question": f"Approve the plan: {title}?",
                            "choices": [{"label": "Approve", "response": "approve", "primary": True},
                                        {"label": "Try it first", "response": "try"},
                                        {"label": "Set aside", "response": "discard"}],
                            "answer": {"via": "turn", "turn_id": waiting.id}, "at": waiting.updated_at})
        return out

    # ── In Motion ────────────────────────────────────────────────────────────
    def _motion(self, project, system: str) -> list[dict]:
        pid = project.id
        where = {"id": pid, "name": project.title}
        out = []
        seen_executions = set()
        if system == LAB:
            lab = self.app.lab
            asked = {i.dedupe_key for i in self.app.attention.open_items(pid) if i.needs_user}
            for turn in lab.store.turns(pid, limit=30):
                if turn.parent_id and turn.state not in _IN_MOTION_STATES:
                    continue
                title = (turn.proposal or {}).get("title") or turn.text
                if turn.state in _IN_MOTION_STATES:
                    live = turn.execution_id in self.app.runner.live or any(
                        a.execution_id in self.app.runner.live for a in lab.agents.for_turn(turn.id))
                    if turn.state == "working" and not live:
                        continue  # a run a previous process left behind is not work in motion
                    seen_executions.add(turn.execution_id)
                    out.append({"project": where, "system": LAB, "what": _short(title),
                                "state": _IN_MOTION_STATES[turn.state], "turn_id": turn.id})
                elif turn.state == "waiting_provider" and f"fallback:{turn.id}" not in asked:
                    offer = turn.context.get("fallback_offer") or {}
                    who = (offer.get("from") or {}).get("label") or "the model"
                    out.append({"project": where, "system": LAB, "what": _short(title),
                                "state": f"waiting for {who}", "turn_id": turn.id})
            experiment = lab._open_experiment(pid)
            if experiment is not None and lab._running(pid) is None:
                out.append({"project": where, "system": LAB, "what": _short(experiment.text),
                            "state": "experiment ready to look at", "turn_id": experiment.id})
        for intent in self.app.unattended.store.list(project_id=pid, states=("active", "running", "paused")):
            # Scheduled work, only when it is near or waiting on something (never a calendar).
            now = self.app.unattended.clock()
            soon = intent.next_at - now < 24 * 3600
            if intent.state == "running" or intent.waiting_on or (intent.state == "active" and soon):
                view = self.app.unattended.view(intent)
                out.append({"project": where, "system": system, "what": _short(intent.words),
                            "state": "running" if intent.state == "running" else
                            ("paused" if intent.state == "paused" else view["next"] or "scheduled"),
                            "scheduled_id": intent.id})
        for row in self.app.work.active(pid):
            if row.get("id") in seen_executions or (system == LAB and self.app.lab.owns(row.get("id", ""))):
                continue
            out.append({"project": where, "system": COLLECTIVE if system == COLLECTIVE else system,
                        "what": _short(row.get("title") or row.get("detail") or "Work"),
                        "state": "running", "who": row.get("name", ""), "execution_id": row.get("id", "")})
        return out

    # ── Now ──────────────────────────────────────────────────────────────────
    def _now(self, candidates: list[dict], cards: list[dict]) -> dict:
        ranked = sorted(candidates, key=lambda c: (-c["weight"], c.get("blocks", 9), -c["momentum"], -c["at"]))
        if ranked and ranked[0]["weight"] >= NOW_FLOOR:
            top = ranked[0]
            waiting = sum(1 for c in ranked[1:] if c["weight"] >= 30)
            key = top["key"]
            # The Needs You item (or waiting plan) this is, so a client need not show it twice.
            item_id = key.split(":", 1)[1] if key.startswith("needs:") else key if key.startswith("plan:") else ""
            return {"action": _sentence(top["action"]), "why": _sentence(top["why"]), "project": top["project"],
                    "item_id": item_id,
                    "system": top["system"], "kind": top["kind"], "blocking": True,
                    "can_wait": waiting, "open": {"project_id": top["project"]["id"], "system": top["system"]}}
        resume = self._resume_point(cards)
        if resume is None:
            return {"action": "", "why": "", "blocking": False, "none": "Nothing is waiting on you."}
        return {"action": "", "why": "", "blocking": False, "none": "No single thing is blocking you right now.",
                "resume": resume}

    def _resume_point(self, cards: list[dict]) -> dict | None:
        live = [c for c in cards if c["last_active"]]
        if not live:
            return None
        card = max(live, key=lambda c: c["last_active"])
        line = card["next"] or card["about"] or "pick up where you left off"
        return {"project": {"id": card["id"], "name": card["name"]}, "system": card["system"],
                "line": f"Likely resume point: {card['name']} — {_lower_first(line)}"}

    # ── Recently ─────────────────────────────────────────────────────────────
    def recently(self, *, since: float, now: float | None = None, limit: int = 5) -> list[dict]:
        """Project changes worth knowing since ``since``, most meaningful first, a line each."""
        now = time.time() if now is None else now
        found = []
        for project in self.app.projects.list():
            try:
                timeline = self.app.history.timeline(project.id, since=since, min_weight=history.ORDINARY, limit=60)
            except Exception:
                log.debug("history for %s unavailable", project.id, exc_info=True)
                continue
            for event in timeline["events"]:
                if not worth_showing(event):
                    continue
                found.append({"id": event["id"], "project": {"id": project.id, "name": project.title},
                              "summary": event["summary"], "kind": event["kind"], "when": event["when"],
                              "at": event["at"], "weight": event["weight"]})
        found.sort(key=lambda e: (-e["weight"], -e["at"]))
        chosen = found[:limit]
        return sorted(chosen, key=lambda e: -e["at"])

    # ── visits ───────────────────────────────────────────────────────────────
    def _since(self, now: float, *, visit: bool) -> float:
        state = self.app.settings.get("home:state") or {}
        seen = float(state.get("seen_at") or 0)
        since = float(state.get("visit_since") or 0)
        if not seen:
            since = now - FIRST_LOOK
        elif now - seen > VISIT_GAP or not since:
            since = seen  # a new visit: what happened since Chris last looked
        if visit:
            self.app.settings.put("home:state", {"seen_at": now, "visit_since": since})
        return since

    def _adhd(self) -> bool:
        try:
            return bool(self.app.interaction.effective("").adhd_mode)
        except Exception:
            return False

    # ── Resume ───────────────────────────────────────────────────────────────
    def resume(self, project_id: str = "", *, now: float | None = None) -> dict:
        """Where Chris was, in three lines at most: the project and what he was doing, what worked, what is next."""
        now = time.time() if now is None else now
        projects = self.app.projects.list()
        if project_id:
            project = self.app.projects.get(project_id)
        else:
            dated = [(self.last_activity(p.id), p) for p in projects]
            dated = [d for d in dated if d[0]]
            if not dated:
                return {"lines": ["Nothing to resume yet. Tell me what you want to work on."], "project": None}
            project = max(dated, key=lambda d: d[0])[1]
        pid = project.id
        systems = self.app.projects.systems(pid)
        system = LAB if LAB in systems and self.app.lab.store.is_lab(pid) else COLLECTIVE
        doing = self._doing(pid)
        lines = [f"You were working on {project.title}" + (f": {_lower_first(doing)}." if doing else ".")]
        worked = self._what_worked(pid, now)
        if worked:
            lines.append(worked)
        view = self.app.focus.now(pid)
        top = view.get("next")
        objective = view.get("objective")
        if top and top.get("action"):
            lines.append(f"Next: {_sentence(top['action'])}")
        elif objective:
            lines.append(f"Next: keep going on {_lower_first(_sentence(objective['text']))}")
        return {"lines": lines[:3], "project": {"id": pid, "name": project.title}, "system": system}

    def _doing(self, project_id: str) -> str:
        lab = self.app.lab
        if lab.store.is_lab(project_id):
            turns = [t for t in lab.store.turns(project_id, limit=20) if not t.parent_id]
            if turns:
                latest = turns[-1]
                return _short((latest.proposal or {}).get("title") or latest.text)
        objective = self.app.focus.objective(project_id)
        if objective:
            return _short(objective["text"])
        sessions = self.app.brain.store.sessions(project_id, limit=1)
        return _short(sessions[0].title) if sessions else ""

    def _what_worked(self, project_id: str, now: float) -> str:
        good = ("work.proven", "experiment.kept", "practice.captured", "practice.improved", "review.accepted",
                "proof.passed", "evidence.shown", "work.shown")
        events = self.app.history.events.list(project_id, since=now - 14 * 86400, kinds=good, limit=5)
        if not events:
            return ""
        latest = events[-1]
        summary = latest.summary.split(": ", 1)[-1] if ": " in latest.summary else latest.summary
        verb = {"practice.captured": "A method worked and was kept", "practice.improved": "A method was improved",
                "experiment.kept": "The experiment worked and was kept",
                "review.accepted": "The review passed"}.get(latest.kind, "It worked")
        return f"{verb}: {_lower_first(_short(summary))}."


def worth_showing(event: dict) -> bool:
    """Would Chris care about this on Home? Deterministic: headline events and a short list of ordinary kinds."""
    kind = event.get("kind", "")
    if kind in _NOISE:
        return False
    if event.get("weight", 0) >= history.HEADLINE:
        return True
    return kind in _RECENT_KINDS


def _momentum_score(age: float, active_days: int) -> float:
    if age == float("inf"):
        return 0.0
    recency = max(0.0, 1.0 - age / RECENT_WITHIN)
    return round(recency + 0.1 * min(active_days, 5), 3)


def _card_order(card: dict):
    rank = {"needs_you": 0, "active": 1, "recent": 2, "quiet": 3}[card["momentum"]]
    return (rank, -(card["last_active"] or 0))


def _short(text: str, limit: int = 100) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sentence(text: str) -> str:
    text = " ".join(str(text or "").split()).rstrip(" .")
    if not text:
        return ""
    return text[:1].upper() + text[1:] + ("" if text[-1] in "?!”\"" else ".")


def _lower_first(text: str) -> str:
    text = str(text or "").strip()
    if len(text) > 1 and text[1].islower():
        return text[:1].lower() + text[1:]
    return text


def _public(view: dict) -> dict:
    from ..application.project_surface import _scrub
    return _scrub(view)
