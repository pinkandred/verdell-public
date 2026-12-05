"""How much model a LAB turn gets, how much context, what shape of answer, and when to escalate.

Order of authority, first match wins:

1. Chris's explicit choice (a model he named, a standing project choice, a team, a member). Never second-guessed.
2. Explicit rules over the message and the turn (small specific change, architecture words, risky areas, a proposal's
   own size, repairs so far).
3. The fast decision layer, only for what the rules leave open, only when it is ``acting``.
4. The default: the standard route, exactly as before this existed.

Routes remain configuration (frozen invariant I3). A tier names a *configured role route*: ``light`` runs on the
``worker`` route, ``standard`` on ``conversation`` (Verdell's usual voice), ``deep`` on the optional ``reasoning`` route,
which exists only when Chris configures one. Nothing here names a model.

A reason is built from the bounded factors that decided it, never from anyone's reasoning, so it is safe to show.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .engine import NO, YES, FastDecisionEngine, safely

LIGHT, STANDARD, DEEP, CHOSEN = "light", "standard", "deep", "chosen"
ROLE_FOR = {LIGHT: "worker", STANDARD: "conversation", DEEP: "reasoning"}
TIER_WORD = {LIGHT: "fast", STANDARD: "standard", DEEP: "deep reasoning", CHOSEN: "your choice"}

#: Architecture and ambiguity: think harder, and propose before building.
_DEEP = re.compile(r"\b(?:architect\w*|rethink|re-?design|restructur\w*|trade-?offs?|contradict\w*|conflicting|"
                   r"strategy|how (?:should|do) we (?:handle|structure|model|design)|should we|data model|schema|"
                   r"concurren\w*|race conditions?|consisten\w+ model|migrat\w+|invariants?|from scratch|overhaul)\b",
                   re.I)
#: Areas where a subtle mistake is expensive whatever the size of the change.
_RISKY = re.compile(r"\b(?:auth\w*|security|secrets?|credentials?|permissions?|passwords?|tokens?|encrypt\w*|"
                    r"payments?|billing|delete|deletion|drop (?:table|database)|database|migrations?|deploy\w*|"
                    r"production data|backups?|git history|force.?push)\b", re.I)
#: "explain in full", "walk me through everything": a report, whatever the attention mode.
_DETAIL = re.compile(r"\b(?:in (?:full|detail)|detailed|full (?:report|explanation|details)|walk me through|"
                     r"explain (?:everything|all|thoroughly)|deep dive|everything about)\b", re.I)
_ONE_STEP = re.compile(r"\b(?:what(?:'s| is)? next|what now|what should i (?:do|work on)|where (?:was i|were we)|"
                       r"next step)\b", re.I)

#: After this many repairs a light route has had its chance; after this many, standard has too.
ESCALATE_LIGHT_AFTER, ESCALATE_STANDARD_AFTER = 1, 2


@dataclass(frozen=True)
class TurnPlan:
    tier: str
    #: The configured role route this runs on; empty when Chris's own choice decides.
    role: str
    reason: str
    #: ``you`` (Chris chose), ``rule``, ``fast`` (the fast decision layer), ``history`` (this project's outcomes),
    #: ``default``.
    by: str
    #: ``focused`` leaves out recent chatter and old evidence the task does not need; Canon and settled decisions stay.
    context: str = "full"
    #: ``one_step``, ``short``, ``answer``, ``explain``, ``explore``, ``report``: how the reply should be organised (the
    #: model still writes it).
    response: str = "answer"
    escalated: bool = False
    factors: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {"tier": self.tier, "role": self.role, "reason": self.reason, "by": self.by, "context": self.context,
                "response": self.response, "escalated": self.escalated, "factors": list(self.factors)}

    @staticmethod
    def from_dict(data: dict) -> "TurnPlan":
        return TurnPlan(tier=data.get("tier", STANDARD), role=data.get("role", ""), reason=data.get("reason", ""),
                        by=data.get("by", "default"), context=data.get("context", "full"),
                        response=data.get("response", "answer"), escalated=bool(data.get("escalated")),
                        factors=tuple(data.get("factors") or ()))


def response_shape(text: str, *, adhd_mode: bool, mode: str) -> str:
    if _DETAIL.search(text or ""):
        return "report"
    if _ONE_STEP.search(text or ""):
        return "one_step"
    if adhd_mode:
        return "one_step" if mode == "think" else "short"
    return "answer"


def plan_turn(*, text: str, mode: str, chosen: dict | None = None, proposal: dict | None = None,
              engine: FastDecisionEngine | None = None, project_id: str = "", project: str = "", stack: str = "",
              deep_available: bool = False, adhd_mode: bool = False, history: dict | None = None,
              subject: str = "") -> TurnPlan:
    """The plan for one turn's first run. ``mode`` is LAB's shape (think/act/propose/try/show)."""
    text = " ".join((text or "").split())
    shape = response_shape(text, adhd_mode=adhd_mode, mode=mode)
    if shape == "answer" and mode == "think":
        # Explicit words decide first; only an open question's shape is asked, and only acted on when live.
        verdict = safely(engine, "response_shape", {"project": project, "message": text[:1500]},
                         origin="steering.plan", project_id=project_id, subject=subject, authority={"_kind": shape})
        # First "yes" in this order wins; anything else (no, unsure, failed, off) keeps the plain answer.
        for key, picked in (("wants_full_detail", "report"), ("wants_exploration", "explore"),
                            ("wants_explanation", "explain"), ("wants_one_step", "one_step"),
                            ("wants_short_answer", "short")):
            if verdict.says(key) == YES:
                shape = picked
                break
        if verdict.acting and engine is not None:
            try:
                engine.record(verdict, "shape", acted=shape, acted_by="provider" if shape != "answer" else "authority",
                              authority="answer")
            except Exception:
                pass
    if chosen and chosen.get("account"):
        who = chosen.get("label") or chosen.get("model") or chosen["account"]
        by_project = chosen.get("by") == "project"
        return TurnPlan(CHOSEN, "", f"{who}: {'the standing choice for this project' if by_project else 'you chose it'}",
                        "you", response=shape, factors=("explicit choice",))
    size = (proposal or {}).get("size", "")
    deep = bool(_DEEP.search(text))
    risky = bool(_RISKY.search(text))
    factors: list[str] = []
    tier, by = "", "rule"
    if deep:
        factors.append("architecture or open design question")
        tier = DEEP
    elif size == "large":
        factors.append("a large planned change")
        tier = DEEP
    elif risky:
        factors.append("touches an area where mistakes are costly")
        tier = STANDARD
    elif size == "medium":
        factors.append("a medium-sized planned change")
        tier = STANDARD
    elif size == "small" and mode in ("act", "try"):
        factors += ["a small planned change", "low risk"]
        tier = LIGHT
    elif mode == "act" and not size and len(text) <= 200:
        factors += ["small, specific change", "low risk"]
        tier = LIGHT
    elif mode == "show":
        factors.append("running and showing the work needs a full agent")
        tier = STANDARD
    elif mode == "think" and len(text) <= 140 and not deep:
        factors.append("a question about the project")
        tier = STANDARD
    if not tier:
        verdict = safely(engine, "task_tier", {"project": project, "stack": stack, "mode": mode, "message": text[:1500]},
                         origin="steering.plan", project_id=project_id, subject=subject,
                         authority={"_kind": "standard"})
        if verdict.says("needs_deep_reasoning") == YES or verdict.says("is_high_risk") == YES:
            tier, by = DEEP if verdict.says("needs_deep_reasoning") == YES else STANDARD, "fast"
            factors.append("judged to need careful reasoning" if tier == DEEP else "judged risky")
        elif verdict.says("is_trivial_change") == YES and verdict.says("is_high_risk") == NO and mode in ("act", "try"):
            tier, by = LIGHT, "fast"
            factors.append("judged a small, low-risk change")
        else:
            tier, by = STANDARD, "default"
            factors.append("the usual route")
    if tier == LIGHT and history and history.get("light_escalation_rate", 0.0) >= 0.5 and history.get("light", 0) >= 3:
        # This project's small changes have often needed a stronger model: start there instead of retrying.
        tier, by = STANDARD, "history"
        factors.append("small changes here have often needed a stronger model")
    if tier == DEEP and not deep_available:
        factors.append("no deeper route is configured, so it plans first on the standard route")
        tier = STANDARD
    context = "focused" if tier == LIGHT else "full"
    reason = "; ".join(dict.fromkeys(factors))
    return TurnPlan(tier, ROLE_FOR[tier], reason[:1].upper() + reason[1:], by, context=context, response=shape,
                    factors=tuple(dict.fromkeys(factors)))


def escalate(plan: TurnPlan, *, repairs: int, deep_available: bool) -> TurnPlan:
    """A repair is the signal: a light route that failed its proof hands over instead of retrying cheaply."""
    if plan.tier == CHOSEN:
        return plan
    if plan.tier == LIGHT and repairs >= ESCALATE_LIGHT_AFTER:
        return replace(plan, tier=STANDARD, role=ROLE_FOR[STANDARD], by="rule", escalated=True, context="full",
                       reason="Proof failed on the fast route, so a stronger model repairs it")
    if plan.tier == STANDARD and repairs >= ESCALATE_STANDARD_AFTER and deep_available:
        return replace(plan, tier=DEEP, role=ROLE_FOR[DEEP], by="rule", escalated=True,
                       reason="Proof kept failing, so the deep reasoning route takes over")
    return plan


def label(plan: TurnPlan) -> str:
    """``Automatic · fast`` or ``Your choice``: the short line shown beside the model that ran."""
    return "Your choice" if plan.tier == CHOSEN else f"Automatic · {TIER_WORD.get(plan.tier, plan.tier)}"
