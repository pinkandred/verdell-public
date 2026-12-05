"""What matters now in a project: one next action, where Chris was, and the objective. Built from what already exists.

Sources, all existing: Needs You (attention items and a waiting Collective proposal or concept), LAB's waiting plan,
open experiment, running work and last unproven result, the Collective's current objective, and the project Brain's
open threads and last session. There is no new context store; the only things kept here are a focus objective Chris
set in so many words, and which threads Verdell has already raised (so it does not raise them again tomorrow).

Ranking is deterministic: what blocks work first (Needs You, a plan waiting for approval, an experiment waiting to be
kept), then what failed, then the objective's own next step, then a thread that moves the objective. Stale threads (a
fortnight untouched and unrelated to the objective) are never the next thing. The fast decision layer may only break a
tie among threads, and only when it is acting.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

from ..brain.practice_control import terms
from .engine import YES, FastDecisionEngine, safely

#: How long away counts as a context switch worth a one-line reorientation.
RETURN_GAP = 45 * 60
#: A thread raised in the last day is not raised again unless it is the thing that blocks work.
QUIET_FOR = 24 * 3600
STALE_AFTER = 14 * 24 * 3600

NEXT_QUESTION = re.compile(
    r"^(?:(?:ok(?:ay)?|so|right|alright|hey|verdell)[,.]?\s+)*(?:what(?:'s|\s+is)?\s+next|what\s+now|"
    r"what\s+should\s+i\s+(?:do|work\s+on|look\s+at)(?:\s+(?:next|now|first))?|what\s+do\s+i\s+do\s+(?:next|now)|"
    r"where\s+(?:was\s+i|were\s+we)|where\s+did\s+(?:i|we)\s+leave\s+off)\s*[?.!]*$", re.I)
MAKE_OBJECTIVE = re.compile(r"^(?:ok(?:ay)?,?\s+)?make\s+(?:(?P<what>.+?)\s+)?(?:the|my|our)\s+(?:current\s+)?"
                            r"(?:objective|goal|focus)\s*[.!]*$", re.I)
FORGET_OBJECTIVE = re.compile(r"^(?:ok(?:ay)?,?\s+)?(?:forget|drop|clear)\s+(?:that|the|this|my|our)\s+(?:current\s+)?"
                              r"(?:objective|goal|focus)\s*[.!]*$", re.I)


@dataclass(frozen=True)
class Item:
    key: str
    kind: str
    #: Imperative, short: what to do.
    action: str
    why: str
    weight: int
    at: float = 0.0
    stale: bool = False

    def as_dict(self) -> dict:
        return {"key": self.key, "kind": self.kind, "action": self.action, "why": self.why}


class Focus:
    def __init__(self, app, engine: FastDecisionEngine | None = None) -> None:
        self.app = app
        self.engine = engine

    # ── the objective ────────────────────────────────────────────────────────
    def _key(self, project_id: str, what: str) -> str:
        return f"focus:{what}:{project_id}"

    def set_objective(self, project_id: str, text: str) -> dict:
        text = " ".join((text or "").split())[:240]
        now = time.time()
        self.app.settings.put(self._key(project_id, "objective"), {"text": text, "at": now} if text else {})
        history = getattr(self.app, "history", None)
        if history is not None:
            # The objective is one overwritten setting; history keeps when it changed and to what.
            history.events.append(project_id=project_id, kind="objective.set" if text else "objective.cleared",
                                  ref_kind="objective", ref_id=project_id, at=now, weight=2, actor="human:chris",
                                  summary=f"Objective: {text}" if text else "Objective cleared", search=text)
        return self.objective(project_id)

    def objective(self, project_id: str) -> dict | None:
        """The objective, and whether Chris confirmed it. An inferred one is offered as a candidate, never as his."""
        own = self.app.settings.get(self._key(project_id, "objective")) or {}
        if own.get("text"):
            return {"text": own["text"], "confirmed": True, "source": "you"}
        current = self.app.workbench.current_objective(project_id)
        if current is not None:
            return {"text": current.title, "confirmed": True, "source": "project"}
        lab = self._lab(project_id)
        if lab is not None:
            turns = lab.store.turns(project_id, limit=20)
            waiting = next((t for t in reversed(turns) if t.state == "proposed"), None)
            if waiting is not None:
                return {"text": waiting.proposal.get("title") or waiting.text[:120], "confirmed": False,
                        "source": "inferred"}
            building = next((t for t in reversed(turns) if t.mode in ("act", "try", "propose") and not t.parent_id), None)
            if building is not None and time.time() - building.updated_at < STALE_AFTER:
                return {"text": (building.proposal or {}).get("title") or building.text[:120], "confirmed": False,
                        "source": "inferred"}
        return None

    # ── candidates ───────────────────────────────────────────────────────────
    def _lab(self, project_id: str):
        lab = getattr(self.app, "lab", None)
        return lab if lab is not None and lab.store.is_lab(project_id) else None

    def candidates(self, project_id: str) -> list[Item]:
        items: list[Item] = []
        for item in self.app.work.attention_items(project_id):
            if item.get("needs_user"):
                items.append(Item(f"needs:{item['id']}", "needs_you", item["title"], "it is waiting on you", 100))
        product = getattr(self.app, "product", None)
        if product is not None:
            try:
                for item in product._project_attention(project_id):
                    items.append(Item(f"needs:{item['id']}", "needs_you", item["title"], "it is waiting on you", 95))
            except Exception:
                pass
        lab = self._lab(project_id)
        if lab is not None:
            turns = lab.store.turns(project_id, limit=30)
            waiting = next((t for t in reversed(turns) if t.state == "proposed"), None)
            if waiting is not None:
                title = waiting.proposal.get("title") or waiting.text[:80]
                items.append(Item(f"plan:{waiting.id}", "plan", f"Approve or adjust the plan: {title}",
                                  "work is waiting for your go-ahead", 90, waiting.updated_at))
            experiment = lab._open_experiment(project_id)
            if experiment is not None and lab._running(project_id) is None:
                items.append(Item(f"try:{experiment.id}", "experiment",
                                  f"Keep or set aside the experiment: {experiment.text[:80]}",
                                  "it is finished and waiting in its copy", 85, experiment.updated_at))
            finished = [t for t in turns if t.mode in ("act", "try") and not t.parent_id
                        and t.state in ("proven", "unproven", "changed", "no_changes")]
            if finished and finished[-1].state == "unproven":
                last = finished[-1]
                failing = next((r["label"] for r in last.proof.get("results", []) if not r["passed"]), "the proof")
                items.append(Item(f"fail:{last.id}", "failing", f"Fix what is making {failing} fail",
                                  f"the last change ({last.text[:60]}) did not pass", 80, last.updated_at))
        current = self.app.workbench.current_objective(project_id)
        if current is not None:
            pieces = self.app.workbench.list_pieces(current.id)
            blocked = next((p for p in pieces if getattr(p, "status", "") in ("needs_user", "blocked")), None)
            queued = next((p for p in pieces if getattr(p, "status", "") == "queued"), None)
            if blocked is not None:
                items.append(Item(f"piece:{blocked.id}", "objective", f"Unblock: {blocked.title}",
                                  f"it holds up {current.title}", 70))
            elif queued is not None:
                items.append(Item(f"piece:{queued.id}", "objective", f"Start: {queued.title}",
                                  f"it is the next step toward {current.title}", 60))
        objective = self.objective(project_id)
        goal = terms(objective["text"]) if objective else set()
        now = time.time()
        for memory in self.app.brain.memories(project_id):
            if memory.kind != "thread":
                continue
            related = len(goal & terms(memory.text)) >= 2 if goal else False
            stale = now - memory.updated_at > STALE_AFTER and not related
            items.append(Item(f"thread:{memory.id}", "thread", f"Pick up: {memory.text[:100]}",
                              "it moves the objective" if related else "it was left unfinished",
                              50 if related else (5 if stale else 30), memory.updated_at, stale))
        return items

    # ── now ──────────────────────────────────────────────────────────────────
    def now(self, project_id: str, *, speaking: bool = False) -> dict:
        """The one next thing, what can wait, the objective and (after a break) where Chris was.

        ``speaking`` means Verdell is about to say this: threads it raises are remembered so they are not raised again
        within a day. Reading the focus for display remembers nothing.
        """
        items = [i for i in self.candidates(project_id)]
        said = self.app.settings.get(self._key(project_id, "said")) or {}
        now = time.time()
        quiet = {k for k, at in said.items() if now - float(at) < QUIET_FOR}
        # A thread raised in the last day stays quiet, unless it moves the objective (then it is what matters).
        live = [i for i in items if not (i.kind == "thread" and (i.stale or (i.key in quiet and i.weight < 50)))]
        live.sort(key=lambda i: (-i.weight, -i.at))
        top = self._break_tie(project_id, live)
        later = [i for i in live if top is None or i.key != top.key]
        if speaking:
            raised = {i.key: now for i in ([top] if top else []) + later[:2] if i.kind == "thread"}
            if raised:
                kept = {k: v for k, v in said.items() if now - float(v) < QUIET_FOR}
                self.app.settings.put(self._key(project_id, "said"), {**kept, **raised})
        return {"next": top.as_dict() if top else None, "later": [i.action for i in later[:3]],
                "waiting": len(later), "objective": self.objective(project_id), "recovery": self.recovery(project_id)}

    def _break_tie(self, project_id: str, ranked: list[Item]) -> Item | None:
        if not ranked:
            return None
        top = ranked[0]
        tied = [i for i in ranked if i.weight == top.weight and i.kind == "thread"]
        if len(tied) < 2:
            return top
        objective = self.objective(project_id)
        questions = {f"blocks_{n}": f"Does item {n} most directly stand in the way of the current objective?"
                     for n in range(1, len(tied[:6]) + 1)}
        verdict = safely(self.engine, "next_action",
                         {"objective": objective["text"] if objective else "(none set)",
                          "candidates": [f"{n}. {i.action}" for n, i in enumerate(tied[:6], 1)]},
                         origin="steering.focus", project_id=project_id, questions=questions,
                         authority={"_kind": top.key})
        chosen = next((item for n, item in enumerate(tied[:6], 1) if verdict.says(f"blocks_{n}") == YES), None)
        if verdict.acting and self.engine is not None:
            try:
                self.engine.record(verdict, "next", acted=(chosen or top).key,
                                   acted_by="provider" if chosen is not None else "authority", authority=top.key)
            except Exception:
                pass
        return chosen or top

    def last_activity(self, project_id: str) -> float:
        from ..identity import VERDELL_ID
        conversation = self.app.conversations.for_member(project_id, VERDELL_ID)
        latest = 0.0
        if conversation is not None:
            messages = self.app.conversations.messages(conversation.id)[-1:]
            if messages:
                latest = messages[-1].created_at
        lab = self._lab(project_id)
        if lab is not None:
            turns = lab.store.turns(project_id, limit=1)
            if turns:
                latest = max(latest, turns[-1].updated_at)
        if not latest:
            # No live conversation: the last archived session is where Chris left off.
            sessions = self.app.brain.store.sessions(project_id, limit=1)
            if sessions:
                latest = float(getattr(sessions[0], "ended_at", 0) or getattr(sessions[0], "started_at", 0) or 0)
        return latest

    def recovery(self, project_id: str) -> str | None:
        """One line to reorient after a break: what Chris was doing, and what was left. Nothing when he never left."""
        last = self.last_activity(project_id)
        if not last or time.time() - last < RETURN_GAP:
            return None
        doing = ""
        lab = self._lab(project_id)
        if lab is not None:
            turns = [t for t in lab.store.turns(project_id, limit=20) if not t.parent_id]
            if turns:
                latest = turns[-1]
                doing = (latest.proposal or {}).get("title") or latest.text
        if not doing:
            sessions = self.app.brain.store.sessions(project_id, limit=1)
            if sessions:
                doing = sessions[0].title
        if not doing:
            return None
        # What is still open is the "next" line beside it; saying it twice is clutter.
        return f"Last time: {' '.join(doing.split()).rstrip('.')[:120]}."

    def answer(self, project_id: str) -> str:
        """The reply to "what next?" in attention mode: one action, one reason, and what can wait. No model call."""
        view = self.now(project_id, speaking=True)
        top = view["next"]
        if top is None:
            objective = view["objective"]
            if objective:
                lead = "" if objective["confirmed"] else "It looks like the objective is "
                return (f"Nothing is waiting on you. {lead or 'Next: keep going on '}{objective['text']}."
                        + ("" if objective["confirmed"] else " Say “make that the current objective” to keep it."))
            return "Nothing is waiting on you. Tell me what you want to work on."
        tail = " Everything else can wait." if view["waiting"] else ""
        return f"Next: {top['action'].rstrip('.')}. {top['why'][:1].upper()}{top['why'][1:]}.{tail}"
