"""Autonomy: how far Verdell may carry work without Chris.

Resolution is layered and explicit::

    global profile  →  project override  →  work-context override

Each layer is a profile name (``guided`` / ``balanced`` / ``high`` / ``custom``) plus, for ``custom``, the
switches Chris set in Settings. The result is one :class:`AutonomyPolicy` that the work service consults at
every decision point of the ladder::

    DECIDE → EXPERIMENT → RETRY → VARY/HANDOFF → NEEDS YOU

Failure alone never means NEEDS YOU. A person is asked only for a real decision: a consequential action, a
credential only Chris can provide, or work the ladder could not carry any further when policy says to ask.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

PROFILES = ("guided", "balanced", "high", "custom")

GUIDED = "guided"
BALANCED = "balanced"
HIGH = "high"
CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class AutonomyPolicy:
    profile: str
    #: Automatic re-attempts of the same approach after a recoverable failure.
    max_retries: int
    #: May the member be told to try a different approach after a failure (EXPERIMENT/VARY)?
    vary_approach: bool
    #: May work move to another Collective member when its owner cannot finish (HANDOFF)?
    handoff: bool
    #: May an agent use temporary runtime helpers (delegation)?
    delegate: bool
    #: May agents edit files inside approved workspaces without asking?
    reversible_edits: bool
    #: May Verdell create or change schedules when Chris asks in conversation?
    schedule: bool
    #: May the Collective start the next workbench pieces on its own once Chris hands the work over?
    continue_work: bool
    #: Must Chris approve each autonomous start before it runs?
    confirm_starts: bool
    #: May flagged high-consequence commands run without asking?
    consequential_actions: bool
    #: May agents read outside approved workspaces (never secrets)?
    read_outside_workspace: bool
    #: Tool-loop budget for one run segment.
    max_iterations: int
    #: Daily spend cap in dollars against known-priced usage. 0 = no cap.
    daily_spend_limit: float = 0.0
    #: May inline scripts run without asking? The runtime flags them only because it cannot inspect them;
    #: they are no more consequential than running a script file. Destructive commands always ask.
    opaque_scripts: bool = True
    #: May Verdell choose (and change) which member is the specialist for a craft in a project without asking?
    assign_specialists: bool = True
    #: Production jobs one run may submit. Local generation holds the GPU; variations are chosen, not sprayed.
    production_jobs: int = 8
    source: str = "global"

    def as_dict(self) -> dict:
        return asdict(self)

    def describe(self) -> str:
        """A sentence an agent can read to understand how much latitude it has."""
        parts = []
        if self.profile == GUIDED:
            parts.append("Autonomy is Guided: prefer small, reversible steps and check in before anything significant.")
        elif self.profile == HIGH:
            parts.append("Autonomy is High: carry the work end to end; only stop for genuine decisions.")
        else:
            parts.append("Autonomy is Balanced: work independently, retry and adjust quietly, "
                         "and ask Chris only about consequential or genuinely ambiguous choices.")
        if not self.delegate:
            parts.append("Do not use temporary helper agents.")
        if not self.consequential_actions:
            parts.append("Destructive or high-consequence commands require Chris's approval; Verdell will ask him.")
        return " ".join(parts)


_BASE = {
    GUIDED: AutonomyPolicy(GUIDED, max_retries=1, vary_approach=False, handoff=False, delegate=False,
                           reversible_edits=True, schedule=True, continue_work=False, confirm_starts=True,
                           consequential_actions=False, read_outside_workspace=False, max_iterations=40,
                           opaque_scripts=False, assign_specialists=False, production_jobs=4),
    BALANCED: AutonomyPolicy(BALANCED, max_retries=2, vary_approach=True, handoff=True, delegate=True,
                             reversible_edits=True, schedule=True, continue_work=True, confirm_starts=False,
                             consequential_actions=False, read_outside_workspace=True, max_iterations=70),
    HIGH: AutonomyPolicy(HIGH, max_retries=3, vary_approach=True, handoff=True, delegate=True,
                         reversible_edits=True, schedule=True, continue_work=True, confirm_starts=False,
                         consequential_actions=False, read_outside_workspace=True, max_iterations=120,
                         production_jobs=12),
}


def policy_for(profile: str, custom: dict | None = None, *, source: str = "global") -> AutonomyPolicy:
    """The policy for one stored layer. Unknown profiles read as Balanced rather than failing open."""
    profile = (profile or BALANCED).strip().lower()
    custom = custom if isinstance(custom, dict) else {}
    if profile not in _BASE and profile != CUSTOM:
        profile = BALANCED
    base = _BASE.get(profile, _BASE[BALANCED])
    limit = _spend_limit(custom)
    if profile != CUSTOM:
        return replace(base, daily_spend_limit=limit, source=source)
    policy = replace(base, profile=CUSTOM, daily_spend_limit=limit, source=source)
    if custom.get("masterAutonomy") is False:
        policy = replace(_BASE[GUIDED], profile=CUSTOM, max_retries=0, daily_spend_limit=limit, source=source)
    if "autoReplanJobs" in custom:
        policy = replace(policy, vary_approach=bool(custom["autoReplanJobs"]))
    if "autoSwitchModels" in custom:
        # Moving work to another member (who may use a different model) is a recorded Verdell decision,
        # never a silent provider fallback.
        policy = replace(policy, handoff=bool(custom["autoSwitchModels"]))
    if "showExecutionPlanBeforeStart" in custom:
        policy = replace(policy, confirm_starts=bool(custom["showExecutionPlanBeforeStart"]))
    if "allowConsequentialActions" in custom:
        policy = replace(policy, consequential_actions=bool(custom["allowConsequentialActions"]))
    if "autoCreateSpecialists" in custom:
        policy = replace(policy, assign_specialists=bool(custom["autoCreateSpecialists"]))
    if "allowDelegation" in custom:
        policy = replace(policy, delegate=bool(custom["allowDelegation"]))
    return policy


def resolve(settings, *, project_id: str = "", work_profile: str = "") -> AutonomyPolicy:
    """Global → project → work. The most specific written layer wins; the daily cap is always global."""
    stored = settings.autonomy()
    policy = policy_for(stored.get("profile", BALANCED), stored.get("custom"), source="global")
    cap = policy.daily_spend_limit
    if project_id:
        project = settings.get(f"autonomy:project:{project_id}")
        if isinstance(project, dict) and project.get("profile"):
            policy = policy_for(project["profile"], project.get("custom") or stored.get("custom"), source="project")
    if work_profile:
        policy = policy_for(work_profile, stored.get("custom"), source="work")
    return replace(policy, daily_spend_limit=cap)


def _spend_limit(custom: dict) -> float:
    limits = custom.get("spendingLimits") or custom.get("spending_limits") or {}
    try:
        value = float(limits.get("daily", 0) or 0) if isinstance(limits, dict) else 0.0
    except (TypeError, ValueError):
        value = 0.0
    return max(0.0, value)


# ── the ladder ───────────────────────────────────────────────────────────────
DECIDE = "decide"
RETRY = "retry"
VARY = "vary"
HANDOFF = "handoff"
NEEDS_YOU = "needs_you"
STOP = "stop"

_TRANSIENT = ("timeout", "timed out", "rate limit", "429", "502", "503", "504", "overloaded", "connection",
              "temporarily", "try again", "server error", "stream", "reset by peer", "eof", "quota",
              "resource exhausted")
_CREDENTIAL = ("401", "403", "unauthorized", "invalid api key", "authentication", "not authenticated",
               "credential", "permission denied for model", "api key")


_CONFIG = ("model names are", "model not found", "model_not_found", "does not exist", "unknown model",
           "invalid model", "unsupported model", "no such model", "not a valid model")


def classify_failure(error: str) -> str:
    """``credential`` | ``config`` | ``transient`` | ``budget`` | ``other``. Heuristic on runtime error text."""
    text = (error or "").lower()
    if not text:
        return "budget"  # ended without completing and without an error: out of steps
    if any(token in text for token in _CREDENTIAL):
        return "credential"
    if any(token in text for token in _CONFIG):
        return "config"  # the route names a model the provider does not serve: only Chris can fix the setting
    if any(token in text for token in _TRANSIENT):
        return "transient"
    if "max_iterations" in text or "iteration" in text:
        return "budget"
    return "other"


def next_step(policy: AutonomyPolicy, *, attempts: int, failure: str, handoff_available: bool) -> str:
    """Where the ladder goes after a failed attempt. ``attempts`` counts attempts already made."""
    if failure == "credential":
        return NEEDS_YOU  # only Chris can provide or fix a credential
    if failure == "config":
        # Retrying the same misconfigured model cannot help. Keep the work moving if someone else can take it;
        # the work service tells Chris about the setting either way.
        return HANDOFF if policy.handoff and handoff_available else NEEDS_YOU
    retries_used = max(0, attempts - 1)
    if failure in ("transient", "budget") and retries_used < policy.max_retries:
        return RETRY
    if policy.vary_approach and retries_used < policy.max_retries + 1:
        return VARY
    if policy.handoff and handoff_available:
        return HANDOFF
    return STOP
