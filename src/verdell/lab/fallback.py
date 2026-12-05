"""What a provider failure means for a LAB turn: retry, continue elsewhere, ask, or wait — without losing the work.

The facts and the decision come from :mod:`verdell.resilience`; this module applies them to a turn:

* **before a run** (preflight): a route already known to be unavailable (a quota wall, a broken sign-in) is not
  called just to fail again; the turn starts on the fallback, or asks, or waits;
* **after a failed run**: a short retry on the same route, or the same turn handed to the fallback in the same folder
  (or experiment copy), with a continuation built from Verdell's own records (the request, the plan, what already
  changed on disk, how far the work got), never from another provider's session state;
* **asking**: the turn waits (``waiting_fallback``) with one plain question; "continue" takes the offer, "wait" holds;
* **waiting**: the turn waits for the provider (``waiting_provider``); "try again" retries it, "use another model"
  switches.

A turn keeps its fallback until it ends: a provider that recovers mid-task is used from the next turn on, never by
switching mid-way. Needs You is raised only when Chris is actually needed.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from .. import attention as att
from ..resilience import failures as F
from ..resilience import planner as P
from ..resilience import preferences as prefs_mod
from .shaping import PROPOSE, TRY

log = logging.getLogger("verdell.lab.fallback")

WAITING_FALLBACK, WAITING_PROVIDER = "waiting_fallback", "waiting_provider"
_YES = re.compile(r"^(?:yes|yep|yeah|ok(?:ay)?|sure|go|go ahead|do it|continue|carry on|keep going|switch|"
                  r"use it|use that|use another(?: model| one)?|switch (?:models?|providers?)|yes,? continue|"
                  r"please do|proceed|fine)\b", re.I)
_NO = re.compile(r"^(?:no|nope|wait|hold|hold on|not now|let it wait|leave it|cancel|never ?mind|don'?t)\b", re.I)
_AGAIN = re.compile(r"^(?:try again|retry|try it again|try (?:\w+ )?again)\b", re.I)


class LabFallback:
    def __init__(self, lab) -> None:
        self.lab = lab
        self.app = lab.app

    @property
    def res(self):
        return self.app.resilience

    # ── the facts of a turn ──────────────────────────────────────────────────
    def intended_route_id(self, turn) -> str:
        fallback = turn.context.get("fallback") or {}
        if fallback.get("route_id"):
            return fallback["route_id"]
        chosen = self.lab._route_for(turn)
        if chosen:
            return chosen
        role = (turn.context.get("route_plan") or {}).get("role") or "conversation"
        return self.res.role_route(turn.project_id, role) or self.res.role_route(turn.project_id, "conversation")

    def preferred(self, turn, record=None) -> P.Candidate | None:
        route_id = ""
        if record is not None:
            segments = self.app.executions.segments(record.id)
            if segments:
                route_id = (segments[-1].get("route") or {}).get("route_id", "")
        route_id = route_id or self.intended_route_id(turn)
        if not route_id:
            return None
        return self.res.candidate(route_id, project_id=turn.project_id, tier=self.needed_tier(turn), source="preferred",
                                  check=False)

    def needed_tier(self, turn) -> str:
        """The quality this turn needs: its routing plan's tier, or (when Chris chose the model) what the explicit
        rules would have given it, so a named model's fallback is never silently weaker than the task."""
        plan = turn.context.get("route_plan") or {}
        tier = plan.get("tier") or ""
        if tier in P.TIERS:
            return tier
        from ..steering import plan as steer
        return steer.plan_turn(text=turn.text, mode=turn.mode, proposal=turn.proposal, deep_available=True).tier

    def explicit(self, turn) -> str:
        choice = turn.choice or {}
        if choice.get("only"):
            return P.ONLY
        if (turn.context.get("fallback") or {}).get("by") == "you":
            return P.AUTOMATIC  # Chris already agreed to this route for this task
        if choice.get("account"):
            return P.PREFER
        if turn.context.get("specialist"):
            return P.MEMBER
        return P.AUTOMATIC

    def needs(self, turn) -> frozenset:
        needed = {"tools"}
        needed |= set(turn.context.get("requires") or ())
        return frozenset(needed)

    def _situation(self, turn, failure, preferred, *, retries_allowed=True) -> P.Situation:
        attempts = turn.context.get("route_attempts") or []
        return P.Situation(
            failure=failure, preferred=preferred,
            candidates=tuple(self.res.candidates(turn.project_id, preferred,
                                                 role=(turn.context.get("route_plan") or {}).get("role", ""))),
            explicit=self.explicit(turn), needed_tier=self.needed_tier(turn), needs=self.needs(turn),
            retries=sum(1 for a in attempts if a.get("action") == P.RETRY and a.get("route_id") == preferred.route_id)
            if retries_allowed else 99,
            fallbacks=sum(1 for a in attempts if a.get("action") == P.FALLBACK),
            attempts=len(attempts) + 1, prefs=self.res.preferences.get())

    def _adhd(self, project_id: str) -> bool:
        try:
            return bool(self.app.interaction.effective(project_id).adhd_mode)
        except Exception:
            return False

    def _small(self, turn) -> bool:
        return (turn.context.get("route_plan") or {}).get("tier") == "light"

    # ── before a run ─────────────────────────────────────────────────────────
    def preflight(self, turn, *, message: str, experiment: bool = False) -> bool:
        """True to launch now. A route known to be down is not called; the turn moves, asks or waits instead."""
        try:
            if not (turn.context.get("fallback") or {}).get("route_id"):
                # Which configured tier this turn runs on decides which route to check (and is kept for its launch).
                self.lab._route_plan(turn, *self.lab._lab(turn.project_id))
                turn = self.lab.store.turn(turn.id)
            preferred = self.preferred(turn)
        except Exception:
            log.exception("preflight for %s failed; launching as planned", turn.id)
            return True
        if preferred is None:
            return True
        health = self.res.health.state(preferred.account, preferred.model)
        if not health.blocking:
            return True
        failure = self.res.failure_from_health(health, preferred)
        situation = self._situation(turn, failure, preferred, retries_allowed=False)
        decision = self.res.decide(situation, project_id=turn.project_id, subject=turn.id, task=turn.text)
        self._log(turn, preferred, failure, decision)
        if decision.action == P.FALLBACK and decision.candidate is not None:
            self._set_fallback(turn, decision.candidate, preferred, failure, decision, by=decision.by)
            return True
        if decision.action == P.ASK:
            self._offer(turn, decision, failure, preferred, stage="before", message=message, experiment=experiment)
            return False
        if decision.action in (P.WAIT, P.STOP):
            self._wait(turn, decision, failure, preferred, stage="before", message=message, experiment=experiment)
            return False
        return True

    # ── after a failed run ───────────────────────────────────────────────────
    def after_failure(self, turn, record, outcome) -> bool:
        """Handle a failed LAB run. False leaves the usual failed-turn handling to the caller."""
        preferred = self.preferred(turn, record)
        if preferred is None:
            return False
        failure = self.res.classify(outcome.error or "", failure=getattr(outcome, "failure", None) or {},
                                    route={"account": preferred.account, "model": preferred.model,
                                           "route_id": preferred.route_id})
        if not failure.provider_related:
            return False  # the work's own failure, not the provider's: LAB's usual handling
        failure = self.res.record(failure, project_id=turn.project_id, subject_id=turn.id)
        if (turn.context.get("fallback") or {}).get("route_id") == preferred.route_id:
            self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode, fallback_ok=0)
            self.res.label(turn.id, worked=False)
        changes = self.lab._record_changes(turn.id) or {}
        turn = self.lab.store.turn(turn.id)
        decision = self.res.decide(self._situation(turn, failure, preferred), project_id=turn.project_id,
                                   subject=turn.id, task=turn.text)
        self._log(turn, preferred, failure, decision)
        turn = self.lab.store.turn(turn.id)
        if decision.action == P.STOP:
            self.lab.store.update_turn(turn.id, state="failed", context={
                **turn.context, "error": failure.summary, "provider_failure": failure.public()})
            self.lab._say(turn.project_id, f"{failure.summary} I stopped after {len(turn.context.get('route_attempts') or [])} "
                                           "attempts; say “try again” when you want another go.")
            return True
        if decision.action == P.RETRY:
            self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode,
                             failure_class=failure.failure_class, preferred_route=preferred.label,
                             retries=sum(1 for a in turn.context.get("route_attempts") or []
                                         if a.get("action") == P.RETRY))
            self.lab._background(lambda: self._retry(turn.id, record.id, decision.delay))
            return True
        continuation = self.continuation(turn, preferred, failure, changes, outcome.final_text or "")
        if decision.action == P.FALLBACK and decision.candidate is not None:
            self._set_fallback(turn, decision.candidate, preferred, failure, decision, by=decision.by)
            self._relaunch(turn.id, record, continuation)
            return True
        if decision.action == P.ASK:
            self._offer(turn, decision, failure, preferred, stage="during", message=continuation,
                        execution_id=record.id)
            return True
        self._wait(turn, decision, failure, preferred, stage="during", message=continuation, execution_id=record.id)
        return True

    def continuation(self, turn, preferred, failure, changes: dict, partial: str) -> str:
        """The same task, rebuilt from Verdell's records for whoever takes it over. The prompt around it still carries
        the project's Brain, practices, proof rules and materials, exactly as for any launch."""
        from .service import _carry_out
        task = _carry_out(turn.proposal, turn.text) if turn.proposal and turn.mode != PROPOSE else turn.text
        files = [f"{f.get('path')} (+{f.get('added', 0)} −{f.get('removed', 0)})"
                 for f in (changes.get("files") or []) if isinstance(f, dict) and f.get("path")]
        lines = [f"[Verdell: {preferred.label} became unavailable partway through this task ({failure.summary}) "
                 "You are taking it over. Do not start again from scratch.]", "", f"The task: {task}"]
        if files:
            lines.append("Already changed in the folder and kept — build on these, do not redo or revert them: "
                         + ", ".join(files[:20]))
        if partial.strip():
            lines.append("Where the work had got to: " + " ".join(partial.split())[:1500])
        lines.append("Check the current state of the files, then continue from there and finish.")
        return "\n".join(lines)

    # ── applying a decision ──────────────────────────────────────────────────
    def _log(self, turn, preferred, failure, decision) -> None:
        attempts = [*(turn.context.get("route_attempts") or []),
                    {"route_id": preferred.route_id, "route": preferred.label, "failure_class": failure.failure_class,
                     "action": decision.action, "to": decision.candidate.label if decision.candidate else "",
                     "at": time.time()}]
        self.lab.store.update_turn(turn.id, context={**self.lab.store.turn(turn.id).context,
                                                     "route_attempts": attempts[-12:]})

    def _set_fallback(self, turn, candidate, preferred, failure, decision, *, by: str) -> None:
        turn = self.lab.store.turn(turn.id)
        adhd = self._adhd(turn.project_id)
        line = P.message(P.Decision(P.FALLBACK, candidate), failure, preferred, adhd=adhd, small=self._small(turn))
        fallback = {**candidate.public(), "from": preferred.public(), "failure": failure.public(),
                    "reason": decision.reason, "by": by, "at": time.time()}
        self.lab.store.update_turn(turn.id, context={**turn.context, "fallback": fallback,
                                                     "provider_failure": failure.public(), "fallback_note": line})
        self.lab._say(turn.project_id, line)
        self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode,
                         failure_class=failure.failure_class, preferred_route=preferred.label,
                         fallback_route=candidate.label, fallback_by=by)
        self.res.history(turn.project_id, kind="provider.fallback", ref_kind="turn", ref_id=turn.id, system="lab",
                         summary=f"{failure.summary.rstrip('.')}; the work continued with {candidate.label}",
                         refs={"turn_id": turn.id, "from": preferred.label, "to": candidate.label,
                               "failure_class": failure.failure_class, "by": by})
        self.app.attention.resolve_key(f"fallback:{turn.id}", "switched")
        if failure.user_action:
            # The work goes on elsewhere, but only Chris can repair this route: say so once, where he looks.
            self.app.attention.raise_item(
                kind=att.CREDENTIAL, needs_user=True, project_id=turn.project_id,
                title=f"{preferred.label} needs attention", detail=failure.summary + " " + P._fix(failure),
                dedupe_key=f"credential:{failure.account}:{failure.failure_class}")

    def _relaunch(self, turn_id: str, record, message: str) -> None:
        """The same turn, on the fallback route, in the same folder or experiment copy, in a fresh runtime session."""
        turn = self.lab.store.turn(turn_id)
        folder = Path(record.workspace) if record is not None else Path(turn.copy_path or self.lab._lab(
            turn.project_id)[1].folder)
        member_id = record.member_id if record is not None else ""
        from ..identity import VERDELL_ID
        fresh = self.lab._new_record(turn, folder, title=(record.title if record is not None else "") or
                                     "LAB conversation", member_id="" if member_id == VERDELL_ID else member_id)
        self.lab.store.update_turn(turn.id, state="working")
        try:
            self.lab._launch(fresh, turn.id, message, author="system:verdell", resume=False)
        except Exception as exc:
            log.warning("the fallback launch for %s failed: %s", turn.id, exc)

    def _retry(self, turn_id: str, execution_id: str, delay: float) -> None:
        if delay > 0:
            self.res.sleep(delay)
        turn = self.lab.store.turn(turn_id)
        if turn.state not in ("working", "repairing"):
            return
        try:
            record = self.app.executions.get(execution_id)
            self.lab._launch(record, turn.id, "Continue the task from where it stopped. (The connection to the model "
                                              "failed briefly; nothing was lost.)", author="system:verdell",
                             resume=True)
        except Exception as exc:
            log.warning("retrying %s failed: %s", turn.id, exc)

    def _offer(self, turn, decision, failure, preferred, *, stage: str, message: str, experiment: bool = False,
               execution_id: str = "") -> None:
        turn = self.lab.store.turn(turn.id)
        adhd = self._adhd(turn.project_id)
        line = P.message(decision, failure, preferred, adhd=adhd, small=self._small(turn))
        offer = {"options": [c.public() for c in decision.options], "message": line, "reason": decision.reason,
                 "why": decision.why, "failure": failure.public(), "from": preferred.public(), "stage": stage,
                 "resume_message": message, "experiment": experiment, "execution_id": execution_id}
        self.lab.store.update_turn(turn.id, state=WAITING_FALLBACK, context={
            **turn.context, "fallback_offer": offer, "provider_failure": failure.public()})
        self.lab._say(turn.project_id, line)
        self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode,
                         failure_class=failure.failure_class, preferred_route=preferred.label)
        best = decision.options[0].label if decision.options else "another model"
        self.app.attention.raise_item(
            kind=att.DECISION, needs_user=True, project_id=turn.project_id,
            title=f"{preferred.label} is unavailable — continue with {best}?", detail=line,
            dedupe_key=f"fallback:{turn.id}", payload={"fallback": "lab", "turn_id": turn.id})

    def _wait(self, turn, decision, failure, preferred, *, stage: str, message: str, experiment: bool = False,
              execution_id: str = "") -> None:
        turn = self.lab.store.turn(turn.id)
        adhd = self._adhd(turn.project_id)
        line = P.message(decision, failure, preferred, adhd=adhd)
        offer = {"options": [c.public() for c in decision.options], "message": line, "reason": decision.reason,
                 "why": decision.why, "failure": failure.public(), "from": preferred.public(), "stage": stage,
                 "resume_message": message, "experiment": experiment, "execution_id": execution_id}
        self.lab.store.update_turn(turn.id, state=WAITING_PROVIDER, context={
            **turn.context, "fallback_offer": offer, "provider_failure": failure.public()})
        self.lab._say(turn.project_id, line)
        self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode,
                         failure_class=failure.failure_class, preferred_route=preferred.label)
        if failure.failure_class in (F.QUOTA_EXHAUSTED, F.PROVIDER_AUTH, F.PROVIDER_OUTAGE, F.AUTH_EXPIRED,
                                     F.CREDENTIAL_INVALID, F.CREDENTIAL_MISSING) or decision.why in ("only", "capability"):
            self.res.history(turn.project_id, kind="provider.unavailable", ref_kind="turn", ref_id=turn.id,
                             system="lab", summary=f"{failure.summary.rstrip('.')}; the work waits",
                             refs={"turn_id": turn.id, "from": preferred.label, "failure_class": failure.failure_class,
                                   "why": decision.why})
        if decision.needs_you or failure.user_action:
            kind = att.CREDENTIAL if failure.user_action else att.DECISION
            self.app.attention.raise_item(
                kind=kind, needs_user=True, project_id=turn.project_id,
                title=f"{preferred.label} is unavailable — the work is waiting", detail=line,
                dedupe_key=f"fallback:{turn.id}", payload={"fallback": "lab", "turn_id": turn.id})

    # ── Chris answers ────────────────────────────────────────────────────────
    def waiting(self, project_id: str):
        for turn in reversed(self.lab.store.turns(project_id, limit=10)):
            if turn.state in (WAITING_FALLBACK, WAITING_PROVIDER):
                return turn
        return None

    def words(self, turn, text: str, folded: str, author: str) -> dict | None:
        """Chris's reply while a turn waits on a provider decision; None when he is saying something else."""
        offer = turn.context.get("fallback_offer") or {}
        named = self._named_option(offer, folded)
        if _AGAIN.match(folded) and not named:
            self.lab._heard(turn.project_id, text)
            return {"turn": self.retry_preferred(turn.id, author=author).as_product()}
        if named or _YES.match(folded):
            self.lab._heard(turn.project_id, text)
            return {"turn": self.accept(turn.id, route_id=named, author=author).as_product()}
        if _NO.match(folded):
            self.lab._heard(turn.project_id, text)
            return {"turn": self.decline(turn.id).as_product()}
        return None

    def _named_option(self, offer: dict, folded: str) -> str:
        match = re.match(r"^(?:ok(?:ay)?,?\s+)?(?:use|switch to|go with|continue with|try)\s+(.+)$", folded)
        if not match:
            return ""
        said = match.group(1).strip(" .!")
        for option in offer.get("options") or []:
            if prefs_mod.names(said.split()[0], option.get("account", ""), option.get("model", "")) or \
                    said in (option.get("label") or "").lower():
                return option["route_id"]
        return ""

    def accept(self, turn_id: str, *, route_id: str = "", author: str = "human:chris"):
        turn = self.lab.store.turn(turn_id)
        offer = turn.context.get("fallback_offer") or {}
        options = offer.get("options") or []
        if turn.state not in (WAITING_FALLBACK, WAITING_PROVIDER) or not options:
            if turn.state == WAITING_PROVIDER:
                return self.retry_preferred(turn_id, author=author)
            from .service import LabRefused
            raise LabRefused("Nothing is waiting for a model choice.")
        option = next((o for o in options if o["route_id"] == route_id), options[0])
        candidate = self.res.candidate(option["route_id"], project_id=turn.project_id, tier=option.get("tier",
                                                                                                        "standard"),
                                       source=option.get("source", ""))
        if candidate is None:
            from .service import LabRefused
            raise LabRefused("That model is no longer configured.")
        failure = F.ProviderFailure(**{k: v for k, v in (offer.get("failure") or {}).items()
                                       if k in F.ProviderFailure.__dataclass_fields__})
        preferred = P.Candidate(**{k: v for k, v in (offer.get("from") or {}).items()
                                   if k in ("route_id", "account", "model", "tier", "source")})
        self.app.attention.resolve_key(f"fallback:{turn.id}", f"continue with {candidate.label}")
        self._set_fallback(turn, candidate, preferred, failure, P.Decision(P.FALLBACK, candidate, reason="you chose it"),
                           by="you")
        self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode, approval="yes")
        turn = self.lab.store.turn(turn.id)
        self.lab.store.update_turn(turn.id, context={**turn.context, "fallback_offer": {}})
        return self._resume(turn.id, offer, author=author)

    def retry_preferred(self, turn_id: str, *, author: str = "human:chris"):
        """Chris says to try the preferred model again: his word outweighs remembered evidence for this attempt."""
        turn = self.lab.store.turn(turn_id)
        offer = turn.context.get("fallback_offer") or {}
        source = offer.get("from") or {}
        if source.get("account"):
            self.res.health.record_success(source["account"], source.get("model", ""))
        self.app.attention.resolve_key(f"fallback:{turn.id}", "try again")
        self.lab.store.update_turn(turn.id, context={**turn.context, "fallback_offer": {}, "route_attempts": []})
        return self._resume(turn.id, offer, author=author)

    def decline(self, turn_id: str):
        turn = self.lab.store.turn(turn_id)
        offer = turn.context.get("fallback_offer") or {}
        who = (offer.get("from") or {}).get("label") or "the model"
        self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode, approval="no")
        self.app.attention.resolve_key(f"fallback:{turn.id}", "wait")
        turn = self.lab.store.update_turn(turn.id, state=WAITING_PROVIDER)
        self.lab._say(turn.project_id, f"OK — it waits for {who}. Say “try again” when you want another go.")
        return turn

    def _resume(self, turn_id: str, offer: dict, *, author: str):
        turn = self.lab.store.turn(turn_id)
        message = offer.get("resume_message") or turn.text
        self.lab.store.update_turn(turn.id, state="working")
        if offer.get("stage") == "before":
            if offer.get("experiment") or turn.mode == TRY and not turn.copy_path:
                return self.lab._start_experiment(turn.id, message, author=author, record_user=False)
            return self.lab._start(turn.id, message, author=author, record_user=False)
        record = self.app.executions.get(offer["execution_id"]) if offer.get("execution_id") else None
        if (turn.context.get("fallback") or {}).get("route_id"):
            self._relaunch(turn.id, record, message)
        elif record is not None:
            self.lab._launch(record, turn.id, message, author=author, resume=True)
        return self.lab.store.turn(turn.id)

    # ── the rest of the turn ─────────────────────────────────────────────────
    def succeeded(self, turn, record) -> None:
        """A finished run is the evidence its route works again; a fallback that finished is recorded as working."""
        try:
            preferred = self.preferred(turn, record)
            if preferred is not None:
                self.res.health.record_success(preferred.account, preferred.model)
            if (turn.context.get("fallback") or {}).get("route_id"):
                self.res.outcome(turn.id, project_id=turn.project_id, system="lab", kind=turn.mode, fallback_ok=1)
                self.res.label(turn.id, worked=True)
        except Exception:
            log.exception("recording provider health for %s failed", turn.id)
