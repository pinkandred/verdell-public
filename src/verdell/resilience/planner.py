"""The least disruptive response to one provider failure, decided from facts. No model is consulted here.

Inputs are facts: the normalized failure, the route that failed and how it was chosen (automatically, named by Chris,
"only" that one, or a Collective member's own voice), the quality the task needs, the capabilities it needs, how many
attempts it has had, Chris's standing preferences, and the candidate routes Verdell already has configured, each with
its health, capabilities, strength and cost. The output is one action:

``retry``     the same route, once, after a short wait (a timeout, a blip, a short Retry-After);
``fallback``  continue on another route now (equivalent, allowed, capable, not silently weaker or pricier);
``ask``       offer the best fallback and wait for Chris (he named the model, it would cost more, it would be weaker,
              or he asked to be asked);
``wait``      nothing acceptable can take it (he said "only", nothing capable is connected, or he turned fallback off);
``stop``      not a provider problem, or the attempt cap is reached; the caller's usual handling applies.

Strength is the tier a route is configured for (``worker`` light, ``conversation`` standard, ``reasoning`` deep): routes
stay configuration, and no provider is preferred for its name.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import failures as F
from .failures import ProviderFailure, spoken
from .preferences import Preferences

RETRY, FALLBACK, ASK, WAIT, STOP = "retry", "fallback", "ask", "wait", "stop"
TIERS = ("light", "standard", "deep")
RANK = {tier: n for n, tier in enumerate(TIERS)}
#: Hard caps per task, whatever the failures: attempts in all (first run, retries, fallbacks) and fallbacks.
MAX_ATTEMPTS, MAX_FALLBACKS = 4, 2
#: Longer than this is waited out by moving on, not by holding the task.
MAX_RETRY_WAIT = 30.0
#: A fallback this much dearer is "meaningfully more expensive" (moving onto a metered account always is; one tier up
#: on the same kind of account is not).
COSTLIER = 2
#: How a route was chosen for this task.
AUTOMATIC, PREFER, ONLY, MEMBER = "", "prefer", "only", "member"


@dataclass(frozen=True)
class Candidate:
    route_id: str
    account: str
    model: str
    #: The configured strength of this route (light / standard / deep).
    tier: str = "standard"
    #: Relative cost: higher costs more. Metered accounts cost real money beside flat subscriptions.
    cost: int = 2
    capabilities: frozenset = frozenset({"tools"})
    #: ``rule`` (Chris's standing rule), ``configured`` (a route's configured fallback), ``role:<name>``.
    source: str = ""
    health: str = "healthy"
    #: Why it cannot run at all (no credential, switched off), from the resolver.
    refused: str = ""

    @property
    def label(self) -> str:
        return spoken(self.account, self.model)

    def public(self) -> dict:
        return {"route_id": self.route_id, "account": self.account, "model": self.model, "label": self.label,
                "tier": self.tier, "source": self.source}


@dataclass(frozen=True)
class Situation:
    failure: ProviderFailure
    preferred: Candidate
    candidates: tuple[Candidate, ...] = ()
    explicit: str = AUTOMATIC
    #: The quality this task needs. A fallback below it is never taken silently.
    needed_tier: str = "standard"
    needs: frozenset = frozenset({"tools"})
    #: Retries already made on the preferred route for this task.
    retries: int = 0
    fallbacks: int = 0
    attempts: int = 1
    prefs: Preferences = field(default_factory=Preferences)


@dataclass(frozen=True)
class Decision:
    action: str
    candidate: Candidate | None = None
    #: What Chris may choose from when asked (best first).
    options: tuple[Candidate, ...] = ()
    delay: float = 0.0
    #: Bounded, deterministic reason for the Details view. Never anyone's reasoning.
    reason: str = ""
    #: Only a person can move this forward.
    needs_you: bool = False
    #: ``auto``, ``rule`` (Chris's standing rule), ``you`` (Chris approved), or empty.
    by: str = ""
    rejected: tuple[tuple[str, str], ...] = ()
    #: Why Chris is asked or the work waits: ``named``, ``costlier``, ``weaker``, ``ask_mode``, ``only``, ``none``,
    #: ``capability``, ``off``.
    why: str = ""

    def public(self) -> dict:
        return {"action": self.action, "candidate": self.candidate.public() if self.candidate else None,
                "options": [c.public() for c in self.options], "delay": self.delay, "reason": self.reason,
                "needs_you": self.needs_you, "by": self.by, "why": self.why,
                "rejected": [{"route": r, "why": w} for r, w in self.rejected]}


def decide(s: Situation) -> Decision:
    failure, rule = s.failure, s.failure.rule
    if not failure.provider_related:
        if failure.failure_class == F.UNKNOWN and failure.retryable and s.retries < rule.retries \
                and s.attempts < MAX_ATTEMPTS:
            return Decision(RETRY, delay=rule.backoff, reason="an unexpected failure; one more try")
        return Decision(STOP, reason="not a provider problem")
    if s.attempts >= MAX_ATTEMPTS:
        return Decision(STOP, reason=f"stopped after {s.attempts} attempts", why="cap")
    # 1. A short, honest retry on the same route when the failure says one can help.
    if failure.retryable and s.retries < rule.retries:
        delay = rule.backoff * (2 ** s.retries)
        if failure.recovery_s is not None:
            delay = max(delay, failure.recovery_s)
        if delay <= MAX_RETRY_WAIT:
            return Decision(RETRY, delay=round(delay, 2), reason=_retry_reason(failure))
    if not rule.fallback:
        return Decision(STOP, reason="another model would not help with this")
    who = s.preferred.label
    if s.explicit == ONLY:
        return Decision(WAIT, needs_you=True, why="only", reason=f"you asked for {who} only")
    if s.fallbacks >= MAX_FALLBACKS:
        return Decision(WAIT, needs_you=True, why="cap", reason="fallbacks are exhausted for this task")
    accepted, rejected = _filter(s)
    if not accepted:
        why = "capability" if any(w.startswith("can't") for _, w in rejected) else "none"
        return Decision(WAIT, needs_you=True, why=why, rejected=tuple(rejected),
                        reason="no other connected model can take this" if why == "none"
                        else "no other connected model has what this work needs")
    ranked = _rank(accepted, s)
    strong = [c for c in ranked if RANK.get(c.tier, 1) >= RANK.get(s.needed_tier, 1) or c.source == "rule"]
    if not strong:
        return Decision(ASK, options=tuple(ranked[:3]), needs_you=True, why="weaker", rejected=tuple(rejected),
                        reason=f"this needs a {s.needed_tier} model and only weaker ones are available")
    best = strong[0]
    fits = _fit_reason(best, s)
    if best.source == "rule":
        # Chris's own standing rule: it answers even for a model he named.
        return Decision(FALLBACK, best, options=tuple(strong[:3]), by="rule", rejected=tuple(rejected),
                        reason=f"your rule: if {who} is unavailable, use {best.label}")
    if s.explicit in (PREFER, MEMBER):
        return Decision(ASK, options=tuple(strong[:3]), needs_you=True, why="named", rejected=tuple(rejected),
                        reason=(f"you chose {who} for this" if s.explicit == PREFER
                                else "this member's own model would change") + f"; {best.label} {fits}")
    if s.prefs.mode == "off":
        return Decision(WAIT, options=tuple(strong[:3]), needs_you=True, why="off", rejected=tuple(rejected),
                        reason="automatic fallback is off")
    if s.prefs.mode == "ask":
        return Decision(ASK, options=tuple(strong[:3]), needs_you=True, why="ask_mode", rejected=tuple(rejected),
                        reason=f"you asked to be asked before switching; {best.label} {fits}")
    if best.cost - s.preferred.cost >= COSTLIER and s.prefs.ask_costlier:
        return Decision(ASK, options=tuple(strong[:3]), needs_you=True, why="costlier", rejected=tuple(rejected),
                        reason=f"{best.label} {fits}, but costs more")
    return Decision(FALLBACK, best, options=tuple(strong[:3]), by="auto", rejected=tuple(rejected), reason=fits)


def _retry_reason(failure: ProviderFailure) -> str:
    return {F.RATE_LIMITED: "rate-limited briefly; waiting as the provider asked", F.TIMEOUT: "a timeout; one short retry",
            F.NETWORK: "a network blip; one short retry", F.PROVIDER_OUTAGE: "a service error; one retry after a pause",
            F.MALFORMED: "an unreadable answer; one retry"}.get(failure.failure_class, "one short retry")


def _filter(s: Situation) -> tuple[list[Candidate], list[tuple[str, str]]]:
    failure, preferred = s.failure, s.preferred
    model_only = failure.rule.scope == "model"
    accepted, rejected, seen = [], [], set()
    for c in s.candidates:
        key = (c.account, c.model)
        if key in seen or key == (preferred.account, preferred.model):
            continue
        seen.add(key)
        if c.account == preferred.account and not model_only:
            continue  # the whole account is down: its other models are too
        if c.refused:
            rejected.append((c.label, f"not usable: {c.refused}"))
        elif c.health in ("rate_limited", "quota_exhausted", "auth_failed", "unavailable"):
            rejected.append((c.label, "also unavailable right now"))
        elif s.prefs.refuses(c.account, c.model):
            rejected.append((c.label, "you said never to fall back to it"))
        elif not s.needs <= c.capabilities:
            missing = ", ".join(sorted(s.needs - c.capabilities))
            rejected.append((c.label, f"can't do what this needs ({missing})"))
        else:
            accepted.append(c)
    return accepted, rejected


def _rank(accepted: list[Candidate], s: Situation) -> list[Candidate]:
    need = RANK.get(s.needed_tier, 1)
    pref = RANK.get(s.preferred.tier, 1)

    def key(item):
        n, c = item
        rank = RANK.get(c.tier, 1)
        source = 0 if c.source == "rule" else 1 if c.source == "configured" else 2
        if need == 0:
            # A small task: the cheapest capable route is the right one.
            fit = (0 if rank >= need else 1, c.cost)
        else:
            fit = (0 if rank == pref else 1 if rank > pref else 2, abs(c.cost - s.preferred.cost))
        return (source, *fit, 0 if c.health == "healthy" else 1, n)

    return [c for _, c in sorted(enumerate(accepted), key=key)]


def _fit_reason(c: Candidate, s: Situation) -> str:
    if c.source == "configured":
        return "is the configured fallback for this route"
    if RANK.get(c.tier, 1) == RANK.get(s.preferred.tier, 1):
        return "has equivalent capability for this work"
    if RANK.get(c.tier, 1) > RANK.get(s.preferred.tier, 1):
        return "is a stronger configured route"
    return "is enough for a small change"


# ── what Verdell says ────────────────────────────────────────────────────────
_SHORT = {F.QUOTA_EXHAUSTED: "out of usage", F.RATE_LIMITED: "rate-limited", F.PROVIDER_AUTH: "down",
          F.PROVIDER_OUTAGE: "down", F.NETWORK: "unreachable", F.TIMEOUT: "not answering",
          F.MODEL_UNAVAILABLE: "unavailable", F.AUTH_EXPIRED: "signed out", F.CREDENTIAL_INVALID: "rejecting its key",
          F.CREDENTIAL_MISSING: "not set up", F.MALFORMED: "misbehaving", F.CONFIG_ERROR: "misconfigured",
          F.CAPABILITY: "not able to do this", F.CONTEXT_OVERFLOW: "out of room for this"}


def message(d: Decision, failure: ProviderFailure, preferred: Candidate, *, adhd: bool, small: bool = False,
            waiting_for: str = "") -> str:
    """The one line (two at most) Chris reads. Diagnostics stay behind Details."""
    who = F.who(failure, preferred.label)
    state = _SHORT.get(failure.failure_class, "unavailable")
    fix = _fix(failure)
    if d.action == RETRY:
        return ""  # a retry is not news
    if d.action == FALLBACK and d.candidate is not None:
        to = d.candidate.label
        if adhd:
            return f"{who} is {state}, so I continued with {to}."
        change = "this small change" if small else "this"
        return f"{failure.summary} I switched {change} to {to}." + (f" {fix}" if fix else "")
    if d.action == ASK and d.options:
        names = [c.label for c in d.options[:2]]
        if d.why == "weaker":
            if adhd:
                return f"{who} is {state}. This needs a stronger model. Use {names[0]} anyway, or wait?"
            return (f"{failure.summary} This task needs a stronger model than what's available, so I need you to "
                    f"choose: {' or '.join(names)}, or wait.")
        if adhd:
            return f"{who} is {state}. I can continue this with {names[0]}. Continue?"
        extra = {"costlier": f" ({names[0]} costs more.)", "named": "", "ask_mode": ""}.get(d.why, "")
        return f"{failure.summary} Continue with {names[0]}?{extra} Say “continue” or “wait”."
    if d.why == "only":
        return (f"{who} is {state}. You asked for {who} only, so this waits." if adhd else
                f"{failure.summary} You asked for {who} only, so this waits{waiting_for}. Say “use another model” "
                "to let me switch.") + (f" {fix}" if fix and not adhd else "")
    if d.why == "off":
        return f"{who} is {state}. Automatic fallback is off, so this waits." if adhd else \
            f"{failure.summary} Automatic fallback is off, so this waits{waiting_for}. Say “continue” to use " \
            f"{d.options[0].label if d.options else 'another model'}."
    if d.why == "capability":
        return f"{who} is {state}, and nothing else connected can do this. It waits." if adhd else \
            f"{failure.summary} No other connected model can do what this work needs, so it waits{waiting_for}."
    if d.action == WAIT:
        base = f"{who} is {state} and there's no other model to use. It waits." if adhd else \
            f"{failure.summary} There's no other connected model that can take this, so it waits{waiting_for}."
        return base + (f" {fix}" if fix and not adhd else "")
    return failure.summary


def _fix(failure: ProviderFailure) -> str:
    if failure.failure_class in (F.CREDENTIAL_INVALID, F.CREDENTIAL_MISSING):
        return "Fix its key in Settings → Models when you can."
    if failure.failure_class == F.AUTH_EXPIRED:
        return f"Sign in to {spoken(failure.account)} again when you can."
    return ""
