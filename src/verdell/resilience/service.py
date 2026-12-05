"""Provider resilience for every system: facts about a failure, the routes Verdell could use instead, and the record.

Owns: classifying a failed run (:mod:`.failures`), provider health (:mod:`.health`), Chris's fallback preferences
(:mod:`.preferences`), building the candidate set from routes Verdell already has configured, and asking the planner
(:mod:`.planner`) what to do. Callers (LAB, the work service) own what a decision means for their work: relaunching,
asking, waiting.

Candidates come only from configuration, in this order: Chris's standing rule for the failing name, the fallback
stored on the failing route's policy (``route_policies.fallback_account``/``fallback_model``, recorded since routing
began and applied from this slice), then the other configured role routes. Each is checked by the same route resolver
as any launch (switched on, credential present, adapter available), so a fallback is never a route that could not run.

A decision provider may be asked, in shadow, which of several equivalent candidates it would pick and whether a retry is worth it. It
never adds a candidate, never removes one, and its absence or failure changes nothing.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import replace

from ..routing import RouteUnavailable
from . import failures as F
from . import planner as P
from .failures import ProviderFailure, classify
from .health import Health, ProviderHealth
from .preferences import PreferenceStore

log = logging.getLogger("verdell.resilience")

#: A route's strength is the role Chris configured it for (routes stay configuration: invariant I3).
ROLE_TIER = {"reasoning": "deep", "conversation": "standard", "planning": "standard", "reviewer": "standard",
             "deliverable_review": "standard", "worker": "light", "": "standard"}
TIER_COST = {"light": 1, "standard": 2, "deep": 3}
#: Paying per token, beside a flat subscription or a local model, is "meaningfully more" by itself.
METERED_COST = 3
#: Model ids known not to call tools (so they cannot do coding or file work).
_NO_TOOLS = re.compile(r"deepseek-reasoner|(?:^|[/:-])o1-(?:mini|preview)|embed|tts|whisper|image|dall-e|:free$", re.I)
_LONG_CONTEXT = re.compile(r"gemini|claude|opus|sonnet|gpt-5|gpt-6|astra|luna|terra|sol|grok-4", re.I)


class Resilience:
    def __init__(self, app) -> None:
        self.app = app
        self.health = ProviderHealth(app.db)
        self.preferences = PreferenceStore(app.settings)
        #: How a retry waits. Tests replace it; the served app sleeps in a background thread.
        self.sleep = time.sleep
        #: Extra capability facts per account/model ("image_generation" on a route that has it), set by settings.
        self.declared: dict[str, frozenset] = {}
        #: Shadow questions awaiting what actually happened (subject -> (verdict, chosen candidate's number)).
        self._shadowed: dict[str, tuple] = {}

    # ── facts ────────────────────────────────────────────────────────────────
    def classify(self, error: str, *, route: dict, failure: dict | None = None) -> ProviderFailure:
        """The normalized failure for a run on ``route`` (a route snapshot or ``{"account", "model", "route_id"}``)."""
        account = str(route.get("account") or route.get("provider") or "").lower()
        rec = self.app.providers.get(account) if account else None
        credential_env = str(route.get("credential_env") or (rec.credential_env if rec else "") or "")
        configured = bool(credential_env) and self.app.secrets.present(credential_env)
        failure = failure or {}
        return classify(error or "", failure_reason=str(failure.get("failure_reason") or ""),
                        failure_retryable=failure.get("failure_retryable"), account=account,
                        model=str(route.get("model") or ""), route_id=str(route.get("route_id") or ""),
                        auth_kind=rec.auth_kind if rec else "", credential_configured=configured,
                        now=self.health.clock())

    def failure_from_health(self, health: Health, preferred: P.Candidate) -> ProviderFailure:
        """What a known-unavailable route would fail with, so it is not called just to find out again."""
        cls = health.failure_class or F.PROVIDER_OUTAGE
        rule = F.RULES.get(cls, F.RULES[F.UNKNOWN])
        until = health.until if cls in (F.QUOTA_EXHAUSTED, F.RATE_LIMITED) else None
        failure = ProviderFailure(failure_class=cls, account=preferred.account, model=preferred.model,
                                  route_id=preferred.route_id, retryable=False, resets_at=until,
                                  recovery_s=max(0.0, health.until - self.health.clock()),
                                  auth_related=rule.auth, quota_related=rule.quota, user_action=rule.user_action,
                                  fallback_allowed=rule.fallback, incident=cls in (F.PROVIDER_OUTAGE, F.PROVIDER_AUTH))
        return replace(failure, summary=F.summary(failure))

    def capabilities(self, account: str, model: str) -> frozenset:
        caps = set()
        if not _NO_TOOLS.search(model or ""):
            caps.add("tools")
        if _LONG_CONTEXT.search(model or ""):
            caps.add("long_context")
        try:
            vision = self.app.product_settings.vision_models()
            rec = self.app.providers.get(account)
            if model in (vision.get(account) or ()) or (self.app.backend.configured and self.app.backend.native_vision(
                    rec.hermes_provider if rec else account, model)):
                caps.add("vision")
        except Exception:
            pass
        caps |= set(self.declared.get(account, ())) | set(self.declared.get(f"{account}:{model}", ()))
        return frozenset(caps)

    def cost(self, account: str, tier: str) -> int:
        rec = self.app.providers.get(account)
        metered = rec is not None and rec.auth_kind == "api_key"
        return TIER_COST.get(tier, 2) + (METERED_COST if metered else 0)

    def usable(self, route_id: str, project_id: str = "") -> str:
        """Why this route cannot run right now (empty when it can), from the same checks as any launch."""
        try:
            self.app.route_resolver.resolve(None, project_id, override_route_id=route_id)
            return ""
        except RouteUnavailable as exc:
            return exc.reason or exc.category or "unavailable"
        except Exception as exc:  # a resolver problem is a reason not to use the route, never a crash
            return str(exc)[:160] or "unavailable"

    def candidate(self, route_id: str, *, project_id: str = "", tier: str = "standard", source: str = "",
                  check: bool = True) -> P.Candidate | None:
        try:
            route = self.app.routes.get(route_id)
        except (RouteUnavailable, LookupError):
            return None
        account = (route.account or route.provider or "").lower()
        return P.Candidate(route_id=route.id, account=account, model=route.model, tier=tier,
                           cost=self.cost(account, tier), capabilities=self.capabilities(account, route.model),
                           source=source, health=self.health.state(account, route.model).state,
                           refused=self.usable(route.id, project_id) if check else "")

    def role_route(self, project_id: str, role: str) -> str:
        """The route Verdell's own work runs on for a role here: the first written layer, usable or not."""
        if role in ("reasoning", "vision"):
            for scope, scope_id in (("project", project_id), ("global", "")):
                policy = self.app.routes.policy(scope, scope_id, role) if scope_id or scope == "global" else None
                if policy is not None and policy.route_id:
                    return policy.route_id
            return ""
        for layer in self.app.route_resolver.inspect(None, project_id, role=role):
            if layer.route is not None:
                return layer.route.id
        return ""

    # ── the candidate set ────────────────────────────────────────────────────
    def candidates(self, project_id: str, preferred: P.Candidate, *, role: str = "") -> list[P.Candidate]:
        prefs = self.preferences.get()
        out: list[P.Candidate] = []
        use = prefs.rule_for(preferred.account, preferred.model)
        if use:
            route_id = self._named_route(use)
            found = self.candidate(route_id, project_id=project_id, tier=preferred.tier, source="rule") \
                if route_id else None
            if found is not None:
                out.append(found)
        for scope, scope_id in (("project", project_id), ("global", "")):
            if scope == "project" and not project_id:
                continue
            for policy_role in dict.fromkeys((role, "")):
                policy = self.app.routes.policy(scope, scope_id, policy_role)
                if policy is None or not policy.fallback_account:
                    continue
                route_id = self._account_route(policy.fallback_account, policy.fallback_model)
                found = self.candidate(route_id, project_id=project_id, tier=ROLE_TIER.get(policy_role, "standard"),
                                       source="configured") if route_id else None
                if found is not None:
                    out.append(found)
        tiers: dict[tuple, str] = {}
        routes: dict[tuple, tuple[str, str]] = {}
        for role_name in ("reasoning", "conversation", "planning", "reviewer", "worker"):
            route_id = self.role_route(project_id, role_name)
            if not route_id:
                continue
            try:
                route = self.app.routes.get(route_id)
            except (RouteUnavailable, LookupError):
                continue
            key = ((route.account or route.provider).lower(), route.model)
            written = self._written_for(project_id, role_name)
            tier = ROLE_TIER[role_name] if written else "standard"
            if key not in tiers or P.RANK[tier] > P.RANK[tiers[key]]:
                tiers[key], routes[key] = tier, (route_id, role_name)
        for key, (route_id, role_name) in routes.items():
            found = self.candidate(route_id, project_id=project_id, tier=tiers[key], source=f"role:{role_name}")
            if found is not None:
                out.append(found)
        return out

    def _written_for(self, project_id: str, role: str) -> bool:
        return any(self.app.routes.policy(scope, scope_id, role) is not None
                   for scope, scope_id in (("project", project_id), ("global", "")) if scope_id or scope == "global")

    def _named_route(self, name: str) -> str:
        from .. import model_choice
        try:
            choice, _why = model_choice.resolve(self.app, name)
            return model_choice.route_id(self.app, choice) if choice is not None else ""
        except Exception:
            log.exception("resolving the fallback %r failed", name)
            return ""

    def _account_route(self, account: str, model: str) -> str:
        from .. import model_choice
        rec = self.app.providers.get(account)
        if rec is None:
            return ""
        model = model or rec.default_model or next(iter(model_choice.models_for(self.app, account)), "")
        if not model:
            return ""
        try:
            return model_choice.route_id(self.app, model_choice.ModelChoice(account, model, model, "fallback"))
        except Exception:
            return ""

    # ── deciding ─────────────────────────────────────────────────────────────
    def decide(self, situation: P.Situation, *, project_id: str = "", subject: str = "", task: str = "") -> P.Decision:
        decision = P.decide(situation)
        self._shadow(situation, decision, project_id=project_id, subject=subject, task=task)
        return decision

    def _shadow(self, s: P.Situation, d: P.Decision, *, project_id: str, subject: str, task: str) -> None:
        """A provider's read beside the rule's answer, for calibration only. Asked only once the facts define the choices."""
        if d.action not in (P.FALLBACK, P.ASK, P.RETRY) or (d.action != P.RETRY and len(d.options) < 2):
            return
        try:
            from ..steering.engine import safely
            questions = {f"close_enough_{n}": f"Would candidate {n} do this task about as well as {s.preferred.label}?"
                         for n, _ in enumerate(d.options, 1)}
            questions["retry_worthwhile"] = (f"Is trying {s.preferred.label} again in a minute likely to work, rather "
                                             "than waste another attempt?")
            verdict = safely(self.app.decisions, "fallback_choice", {
                "task": task[:800], "failure": s.failure.summary, "preferred": s.preferred.label,
                "candidates": [f"{c.label} ({c.tier})" for c in d.options]},
                origin="resilience.fallback", project_id=project_id, subject=subject,
                authority={"_kind": d.action, "chosen": d.candidate.label if d.candidate else ""},
                questions=questions)
            if verdict.ref and d.candidate is not None and subject:
                self._shadowed[subject] = (verdict, d.options.index(d.candidate) + 1
                                           if d.candidate in d.options else 0)
                if len(self._shadowed) > 256:
                    self._shadowed.pop(next(iter(self._shadowed)))
        except Exception:
            log.debug("fallback shadow question failed", exc_info=True)

    def label(self, subject: str, *, worked: bool) -> None:
        """Calibration: whether the fallback the rules chose actually did the work (what a provider's read is checked against)."""
        verdict, index = self._shadowed.pop(subject, (None, 0))
        if verdict is None or not index:
            return
        try:
            self.app.decisions.label(verdict, f"close_enough_{index}", worked, "downstream_check")
        except Exception:
            log.debug("labelling the fallback shadow question failed", exc_info=True)

    # ── the record ───────────────────────────────────────────────────────────
    def record(self, failure: ProviderFailure, *, project_id: str = "", subject_id: str = "") -> ProviderFailure:
        if not failure.provider_related:
            return failure
        return failure.with_ref(self.health.record_failure(failure, project_id=project_id, subject_id=subject_id))

    def outcome(self, subject_id: str, *, project_id: str = "", system: str = "", kind: str = "", **fields) -> None:
        try:
            self.app.route_outcomes.ensure(subject_id=subject_id, project_id=project_id, system=system, kind=kind)
            self.app.route_outcomes.update(subject_id, **fields)
        except Exception:
            log.exception("recording the fallback outcome for %s failed", subject_id)

    def history(self, project_id: str, *, kind: str, summary: str, ref_kind: str, ref_id: str, system: str,
                refs: dict | None = None) -> None:
        """Meaningful routing history only: a switch, or work waiting on a provider. Never a retry."""
        if not (project_id or "").startswith("prj_"):
            return
        try:
            from ..history import events as history
            self.app.history.events.append(project_id=project_id, kind=kind, ref_kind=ref_kind, ref_id=ref_id,
                                           summary=summary, weight=history.ORDINARY, actor="verdell", system=system,
                                           refs=refs or {}, search=summary)
        except Exception:
            log.exception("recording the fallback in project history failed")

    def view(self) -> dict:
        """Settings: preferences and what is currently known to be unavailable (no raw errors)."""
        return {"preferences": self.preferences.get().as_dict(),
                "health": [h.public() for h in self.health.current()]}

    # ── work outside LAB (pieces, tasks, conversations) ──────────────────────
    def for_record(self, record, error: str, failure_info: dict | None, *, role: str):
        """Classify a failed execution on the route its last segment ran, and decide. Returns ``(failure, preferred,
        decision)``; ``decision`` is None when this is not a provider problem (the caller's own handling applies)."""
        from ..identity import VERDELL_ID
        segments = self.app.executions.segments(record.id)
        route = (segments[-1].get("route") or {}) if segments else {}
        failure = self.classify(error, route=route, failure=failure_info)
        if not failure.provider_related or not route.get("route_id"):
            return failure, None, None
        project_id = record.project_id if record.project_id.startswith("prj_") else ""
        failure = self.record(failure, project_id=project_id, subject_id=record.id)
        override = self.app.settings.get(f"fallback:exec:{record.id}") or {}
        resolved_from = route.get("resolved_from", "")
        if override.get("route_id") == route.get("route_id"):
            explicit = P.AUTOMATIC  # already a fallback this work agreed to
        elif record.member_id != VERDELL_ID and resolved_from in ("member-default", "project-assignment"):
            explicit = P.MEMBER  # a Collective member's own voice: changing it changes who is speaking
        elif resolved_from == "explicit-override":
            explicit = P.PREFER
        else:
            explicit = P.AUTOMATIC
        tier = ROLE_TIER.get(role, "standard") if self._written_for(project_id, role) else "standard"
        preferred = self.candidate(route["route_id"], project_id=project_id, tier=tier, source="preferred",
                                   check=False)
        if preferred is None:
            return failure, None, None
        key = f"fallback:attempts:{record.id}"
        attempts = list(self.app.settings.get(key) or [])
        situation = P.Situation(
            failure=failure, preferred=preferred,
            candidates=tuple(self.candidates(project_id, preferred, role=role)), explicit=explicit, needed_tier=tier,
            retries=sum(1 for a in attempts if a.get("action") == P.RETRY and a.get("route_id") == preferred.route_id),
            fallbacks=sum(1 for a in attempts if a.get("action") == P.FALLBACK), attempts=len(attempts) + 1,
            prefs=self.preferences.get())
        decision = self.decide(situation, project_id=project_id, subject=record.id, task=record.title)
        attempts.append({"route_id": preferred.route_id, "failure_class": failure.failure_class,
                         "action": decision.action, "at": self.health.clock()})
        self.app.settings.put(key, attempts[-12:])
        self.outcome(record.id, project_id=project_id, system="collective", kind=record.kind,
                     failure_class=failure.failure_class, preferred_route=preferred.label,
                     retries=sum(1 for a in attempts if a.get("action") == P.RETRY))
        return failure, preferred, decision

    def preflight(self, record, route, *, role: str):
        """Before a launch outside LAB: a route known to be down is not called. Returns the route to use (the same one,
        or an automatic fallback's), or raises :class:`ProviderUnavailable` with the line to show."""
        from ..identity import VERDELL_ID
        account = (route.route.account or route.route.provider or "").lower()
        health = self.health.state(account, route.route.model)
        if not health.blocking:
            return route
        project_id = record.project_id if record.project_id.startswith("prj_") else ""
        tier = ROLE_TIER.get(role, "standard") if self._written_for(project_id, role) else "standard"
        preferred = self.candidate(route.route.id, project_id=project_id, tier=tier, source="preferred", check=False)
        if preferred is None:
            return route
        explicit = P.MEMBER if record.member_id != VERDELL_ID and route.source in (
            "member-default", "project-assignment") else P.PREFER if route.source == "explicit-override" else ""
        failure = self.failure_from_health(health, preferred)
        decision = self.decide(P.Situation(failure=failure, preferred=preferred,
                                           candidates=tuple(self.candidates(project_id, preferred, role=role)),
                                           explicit=explicit, needed_tier=tier, retries=99,
                                           prefs=self.preferences.get()),
                               project_id=project_id, subject=record.id, task=record.title)
        adhd = self._adhd(project_id)
        if decision.action == P.FALLBACK and decision.candidate is not None:
            self.app.settings.put(f"fallback:exec:{record.id}", {**decision.candidate.public(),
                                                                 "from": preferred.public(), "by": decision.by})
            self.outcome(record.id, project_id=project_id, system="collective", kind=record.kind,
                         failure_class=failure.failure_class, preferred_route=preferred.label,
                         fallback_route=decision.candidate.label, fallback_by=decision.by)
            return self.app.route_resolver.resolve(None, project_id, override_route_id=decision.candidate.route_id,
                                                   role=role)
        raise ProviderUnavailable(P.message(decision, failure, preferred, adhd=adhd), decision=decision,
                                  failure=failure)

    def succeeded(self, record) -> None:
        segments = self.app.executions.segments(record.id)
        route = (segments[-1].get("route") or {}) if segments else {}
        account = str(route.get("account") or route.get("provider") or "").lower()
        if account:
            self.health.record_success(account, str(route.get("model") or ""))
        if (self.app.settings.get(f"fallback:exec:{record.id}") or {}).get("route_id"):
            self.outcome(record.id, project_id=record.project_id, system="collective", kind=record.kind,
                         fallback_ok=1)
            self.label(record.id, worked=True)

    def _adhd(self, project_id: str) -> bool:
        try:
            return bool(self.app.interaction.effective(project_id).adhd_mode)
        except Exception:
            return False


class ProviderUnavailable(RuntimeError):
    """A launch that would go to a route known to be down, and no automatic fallback is allowed. The message is the
    line Chris reads."""

    def __init__(self, message: str, *, decision=None, failure=None) -> None:
        super().__init__(message)
        self.decision, self.failure = decision, failure
