"""What kind of provider failure happened, decided from facts: one normalized shape for every route.

The runtime reports a failed run as error text, and (Hermes) its own classifier's verdict (``failure_reason``,
``failure_retryable``). This module turns that into a :class:`ProviderFailure`: a class, whether trying again can help,
how long recovery is likely to take, whether anyone needs to act, and a short summary a person can read. The raw text is
kept (redacted) for internal diagnostics only; nothing here is shown to Chris verbatim.

The distinctions that matter most:

* a rate limit (wait a little) is not a quota wall (wait until reset) is not an outage (use someone else for now);
* a rejected credential Chris configured (fix the key) is not a provider or session auth failure on a subscription
  account (nothing for Chris to configure; the provider's own sign-in is broken, as in the Codex incident where the
  ChatGPT-authenticated backend answered ``401 Incorrect API key provided`` with no API key configured at all);
* a missing model is about one model, not the whole account.

Provider-specific readers exist only where a provider's wording needs one; everything ends in the same shape.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace

# ── the taxonomy ─────────────────────────────────────────────────────────────
RATE_LIMITED = "rate_limited"              # 429 / throttled: short wait, often retryable
QUOTA_EXHAUSTED = "quota_exhausted"        # usage/credit/weekly limit: unavailable until reset
PROVIDER_AUTH = "provider_auth"            # the provider's own sign-in/session failed (subscription account)
AUTH_EXPIRED = "auth_expired"              # a sign-in that has expired: signing in again fixes it
CREDENTIAL_INVALID = "credential_invalid"  # a key Chris configured is rejected: only Chris can fix it
CREDENTIAL_MISSING = "credential_missing"  # nothing configured to authenticate with
MODEL_UNAVAILABLE = "model_unavailable"    # 404 / unknown / disabled model: about one model
PROVIDER_OUTAGE = "provider_outage"        # 5xx / overloaded / declared incident
NETWORK = "network"                        # could not reach the provider
TIMEOUT = "timeout"                        # reached it, but it did not answer in time
MALFORMED = "malformed_response"           # the provider answered with something unreadable
CONFIG_ERROR = "config_error"              # a local setting is wrong (endpoint, adapter, TLS)
CAPABILITY = "capability_unsupported"      # the route cannot do what this work needs
CONTENT_POLICY = "content_policy"          # the provider refused this request's content
CONTEXT_OVERFLOW = "context_overflow"      # too much context for this model
CANCELLED = "cancelled"                    # Chris (or Verdell) stopped it
BUDGET = "budget"                          # the run ended without an error: out of steps
UNKNOWN = "unknown"

#: Classes that are about the provider or route, where another route could keep the work moving.
PROVIDER_CLASSES = frozenset({RATE_LIMITED, QUOTA_EXHAUSTED, PROVIDER_AUTH, AUTH_EXPIRED, CREDENTIAL_INVALID,
                              CREDENTIAL_MISSING, MODEL_UNAVAILABLE, PROVIDER_OUTAGE, NETWORK, TIMEOUT, MALFORMED,
                              CAPABILITY, CONTEXT_OVERFLOW})


@dataclass(frozen=True)
class Rule:
    """How each class behaves: facts about the class, not about any provider."""

    retryable: bool
    #: Verdell-level retries on the same route (Hermes has already retried inside the run).
    retries: int
    #: First retry delay in seconds; doubles per retry.
    backoff: float
    #: Health state the route is put in, and for how long (seconds) when the failure says nothing more precise.
    health: str
    ttl: float
    #: Which part of the route is suppressed: the whole ``account`` or just this ``model``.
    scope: str = "account"
    auth: bool = False
    quota: bool = False
    capability: bool = False
    #: Only Chris can put this right (a key, a setting). Work can still continue elsewhere meanwhile.
    user_action: bool = False
    fallback: bool = True


RULES: dict[str, Rule] = {
    RATE_LIMITED: Rule(True, 1, 5.0, "rate_limited", 120.0),
    QUOTA_EXHAUSTED: Rule(False, 0, 0.0, "quota_exhausted", 6 * 3600.0, quota=True),
    PROVIDER_AUTH: Rule(False, 0, 0.0, "auth_failed", 20 * 60.0, auth=True),
    AUTH_EXPIRED: Rule(False, 0, 0.0, "auth_failed", 12 * 3600.0, auth=True, user_action=True),
    CREDENTIAL_INVALID: Rule(False, 0, 0.0, "auth_failed", 24 * 3600.0, auth=True, user_action=True),
    CREDENTIAL_MISSING: Rule(False, 0, 0.0, "auth_failed", 24 * 3600.0, auth=True, user_action=True),
    MODEL_UNAVAILABLE: Rule(False, 0, 0.0, "unavailable", 3600.0, scope="model", user_action=True),
    PROVIDER_OUTAGE: Rule(True, 1, 3.0, "unavailable", 10 * 60.0),
    NETWORK: Rule(True, 1, 2.0, "degraded", 120.0),
    TIMEOUT: Rule(True, 1, 2.0, "degraded", 180.0),
    MALFORMED: Rule(True, 1, 1.0, "degraded", 300.0, scope="model"),
    CONFIG_ERROR: Rule(False, 0, 0.0, "unavailable", 3600.0, user_action=True, fallback=True),
    CAPABILITY: Rule(False, 0, 0.0, "healthy", 0.0, scope="model", capability=True),
    CONTENT_POLICY: Rule(False, 0, 0.0, "healthy", 0.0, fallback=False),
    CONTEXT_OVERFLOW: Rule(False, 0, 0.0, "healthy", 0.0, scope="model", capability=True),
    CANCELLED: Rule(False, 0, 0.0, "healthy", 0.0, fallback=False),
    BUDGET: Rule(False, 0, 0.0, "healthy", 0.0, fallback=False),
    UNKNOWN: Rule(True, 1, 2.0, "healthy", 0.0, fallback=False),
}


@dataclass(frozen=True)
class ProviderFailure:
    failure_class: str
    account: str = ""
    model: str = ""
    route_id: str = ""
    status: int | None = None
    code: str = ""
    retryable: bool = False
    #: Seconds until the provider is likely usable again, when known (Retry-After, a reset time).
    recovery_s: float | None = None
    #: Absolute reset time (epoch seconds), when the provider said one.
    resets_at: float | None = None
    auth_related: bool = False
    quota_related: bool = False
    capability_related: bool = False
    user_action: bool = False
    fallback_allowed: bool = True
    #: A person-readable line, built here (never the provider's raw text).
    summary: str = ""
    #: A declared or strongly evidenced provider-side incident (not the user's setup).
    incident: bool = False
    #: Internal diagnostic reference (a ``route_failures`` row); raw text never leaves the server.
    raw_ref: str = ""
    raw: str = field(default="", repr=False)

    @property
    def rule(self) -> Rule:
        return RULES.get(self.failure_class, RULES[UNKNOWN])

    @property
    def provider_related(self) -> bool:
        return self.failure_class in PROVIDER_CLASSES

    def public(self) -> dict:
        """What a client may see: class, summary and timing. No raw text, no keys."""
        return {"failure_class": self.failure_class, "account": self.account, "model": self.model,
                "status": self.status, "retryable": self.retryable, "summary": self.summary,
                "resets_at": self.resets_at, "recovery_s": self.recovery_s, "user_action": self.user_action,
                "incident": self.incident}

    def with_ref(self, raw_ref: str) -> "ProviderFailure":
        return replace(self, raw_ref=raw_ref)


# ── redaction ────────────────────────────────────────────────────────────────
_SECRET = re.compile(
    r"(?:sk|pk|rk|sess|org|proj|xai|gsk)[-_][A-Za-z0-9_\-]{2,}[A-Za-z0-9_\-*.…]*"  # vendor key shapes, even cut
    r"|AIza[0-9A-Za-z_\-]{10,}"
    r"|(?<=[Bb]earer )[A-Za-z0-9._\-]{8,}"
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-.]+"                                     # JWTs (OAuth access tokens)
    r"|(?<![A-Za-z0-9])[A-Fa-f0-9]{32,}(?![A-Za-z0-9])")


def redact(text: str, limit: int = 2000) -> str:
    """Error text with anything key-shaped removed. Used before storing or logging raw provider errors."""
    cleaned = _SECRET.sub("[redacted]", str(text or ""))
    return cleaned[:limit]


# ── reading the facts out of the error ───────────────────────────────────────
_STATUS = re.compile(r"(?:HTTP|status(?:[ _]code)?|Error code|code)[\s:=]*\(?(\d{3})\b|\b(\d{3})\s+(?:Unauthorized|"
                     r"Forbidden|Not Found|Too Many Requests|Internal Server Error|Bad Gateway|Service Unavailable|"
                     r"Gateway Timeout|Payment Required)\b", re.I)
_RETRY_AFTER = re.compile(r"(?:retry[- ]after|try again in|retry in|resets? in|reset in)\s*:?\s*(\d+(?:\.\d+)?)\s*"
                          r"(ms|milliseconds?|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?)?\b", re.I)
#: Claude Code's own wall: "Claude AI usage limit reached|1759420800" (the epoch it resets).
_CLAUDE_RESET = re.compile(r"usage limit reached\|(\d{10})")
_RESET_AT = re.compile(r"(?:resets?_?at|reset at)[\"':= ]+(\d{10})", re.I)

_QUOTA = re.compile(r"usage limit|weekly limit|5-hour limit|monthly limit|daily limit|quota|insufficient_quota|"
                    r"credit(?:s)? (?:exhausted|balance|limit)|billing|payment required|out of (?:usage|credits)|"
                    r"usage_limit_reached|exceeded your current quota|plan limit", re.I)
_RATE = re.compile(r"rate[ _-]?limit|too many requests|\b429\b|throttl|slow down|requests per minute|tpm|rpm limit",
                   re.I)
_AUTH = re.compile(r"\b401\b|\b403\b|unauthori[sz]ed|forbidden|invalid[_ ]api[_ ]key|incorrect api key|"
                   r"authentication|not authenticated|invalid[_ ]token|token (?:is )?(?:invalid|revoked)|"
                   r"permission denied", re.I)
_EXPIRED = re.compile(r"expired|token has expired|session (?:has )?expired|re-?authenticate|sign in again|log ?in again|"
                      r"refresh token", re.I)
_MODEL = re.compile(r"model[_ ]not[_ ]found|does not exist|unknown model|invalid model|unsupported model|no such model|"
                    r"not a valid model|model (?:is )?(?:not available|disabled|deprecated|retired)|"
                    r"model names are|\b404\b", re.I)
_OUTAGE = re.compile(r"\b5\d\d\b|internal server error|bad gateway|service unavailable|gateway timeout|overloaded|"
                     r"server error|upstream (?:error|connect)|incident|degraded performance|temporarily unavailable",
                     re.I)
_TIMEOUT = re.compile(r"timed? ?out|timeout|deadline exceeded|read timeout|took too long", re.I)
_NETWORK = re.compile(r"can't reach the model provider|connection (?:refused|reset|error|aborted|lost)|"
                      r"name or service not known|temporary failure in name resolution|network (?:is )?unreachable|"
                      r"no route to host|getaddrinfo|dns|reset by peer|\beof\b|ssl|certificate", re.I)
_MALFORMED = re.compile(r"malformed|unexpected token|json ?decode|invalid json|expected ident at line|"
                        r"provider_stream_non_json|could not parse", re.I)
_CAPABILITY = re.compile(r"does not support (?:tools|tool|function|images?|vision)|tools? (?:are|is) not supported|"
                         r"no endpoints? (?:found )?that support|image input is not supported|"
                         r"multimodal .* unsupported", re.I)
_CONTEXT = re.compile(r"context (?:length|window)|maximum context|too many tokens|prompt is too long|"
                      r"payload too large|\b413\b", re.I)
_POLICY = re.compile(r"content (?:policy|filter)|safety (?:filter|system)|flagged|refused for policy", re.I)
_CANCELLED = re.compile(r"\binterrupted\b|cancell?ed by|stopped by", re.I)

#: Hermes's own classifier (agent.error_classifier.FailoverReason) → this taxonomy, before provider-specific reading.
_HERMES = {
    "auth": PROVIDER_AUTH, "auth_permanent": PROVIDER_AUTH, "billing": QUOTA_EXHAUSTED, "rate_limit": RATE_LIMITED,
    "upstream_rate_limit": RATE_LIMITED, "overloaded": PROVIDER_OUTAGE, "server_error": PROVIDER_OUTAGE,
    "timeout": TIMEOUT, "ssl_cert_verification": CONFIG_ERROR, "context_overflow": CONTEXT_OVERFLOW,
    "payload_too_large": CONTEXT_OVERFLOW, "long_context_tier": QUOTA_EXHAUSTED, "model_not_found": MODEL_UNAVAILABLE,
    "provider_policy_blocked": CAPABILITY, "content_policy_blocked": CONTENT_POLICY,
    # A 400 is about the request Verdell sent, not the provider being unavailable: the work's own ladder handles it.
    "format_error": UNKNOWN,
    "multimodal_tool_content_unsupported": CAPABILITY, "unknown": UNKNOWN,
}

#: Accounts that sign in with the provider's own subscription (no key Chris pasted).
SUBSCRIPTION_ACCOUNTS = frozenset({"openai-codex", "codex", "claude-code", "xai-oauth"})


def status_of(text: str) -> int | None:
    for match in _STATUS.finditer(text or ""):
        value = int(match.group(1) or match.group(2))
        if 400 <= value <= 599:
            return value
    return None


def _seconds(amount: str, unit: str | None) -> float:
    value = float(amount)
    unit = (unit or "s").lower()
    if unit.startswith("ms") or unit.startswith("milli"):
        return value / 1000.0
    if unit.startswith("m"):
        return value * 60.0
    if unit.startswith("h"):
        return value * 3600.0
    if unit.startswith("d"):
        return value * 86400.0
    return value


def classify(error: str, *, failure_reason: str = "", failure_retryable: bool | None = None, account: str = "",
             model: str = "", route_id: str = "", auth_kind: str = "", credential_configured: bool | None = None,
             now: float | None = None) -> ProviderFailure:
    """The normalized failure for one failed run on one route. Deterministic: same inputs, same answer.

    ``auth_kind`` is the account's (``subscription``, ``api_key``, ``local``); ``credential_configured`` says whether a
    key Chris supplied was actually in use. Together they separate "your key is wrong" from "the provider's own
    sign-in failed".
    """
    now = time.time() if now is None else now
    text = " ".join(str(error or "").split())
    account = (account or "").strip().lower()
    subscription = auth_kind == "subscription" or account in SUBSCRIPTION_ACCOUNTS
    status = status_of(text)
    cls = _base_class(text, status, failure_reason)
    # Provider-specific readings, only where wording needs one; all end in the shared taxonomy.
    reader = _READERS.get(account)
    if reader is not None:
        cls = reader(text, status, cls)
    cls = _auth_kind(cls, text, subscription=subscription, credential_configured=credential_configured)
    recovery, resets_at = _recovery(text, now)
    rule = RULES.get(cls, RULES[UNKNOWN])
    retryable = rule.retryable
    if failure_retryable is False and cls in (UNKNOWN, MALFORMED):
        retryable = False  # the runtime already knows another identical attempt cannot differ
    if cls == RATE_LIMITED and recovery is not None and recovery > 60:
        retryable = False  # a long wall is waited out elsewhere, not retried here
    incident = cls in (PROVIDER_OUTAGE, PROVIDER_AUTH) or bool(re.search(r"\bincident\b", text, re.I))
    failure = ProviderFailure(
        failure_class=cls, account=account, model=model, route_id=route_id, status=status,
        code=(failure_reason or "")[:60], retryable=retryable, recovery_s=recovery, resets_at=resets_at,
        auth_related=rule.auth, quota_related=rule.quota, capability_related=rule.capability,
        user_action=rule.user_action, fallback_allowed=rule.fallback, incident=incident, raw=redact(text))
    return replace(failure, summary=summary(failure))


def _base_class(text: str, status: int | None, failure_reason: str) -> str:
    if not text and not failure_reason:
        return BUDGET
    if _CANCELLED.search(text) and not status:
        return CANCELLED
    # Specific wording beats a generic status: "429 ... usage limit" is a quota wall, not a rate limit.
    if _QUOTA.search(text) and not (status is not None and status >= 500):
        return QUOTA_EXHAUSTED
    if _POLICY.search(text):
        return CONTENT_POLICY
    if _CAPABILITY.search(text):
        return CAPABILITY
    if _CONTEXT.search(text):
        return CONTEXT_OVERFLOW
    hermes = _HERMES.get((failure_reason or "").strip().lower())
    if hermes is not None and hermes not in (UNKNOWN, PROVIDER_AUTH):
        return hermes
    if status in (401, 403) or _AUTH.search(text) or hermes == PROVIDER_AUTH:
        return AUTH_EXPIRED if _EXPIRED.search(text) else CREDENTIAL_INVALID
    if status == 404 or _MODEL.search(text):
        return MODEL_UNAVAILABLE
    if status == 429 or _RATE.search(text):
        return RATE_LIMITED
    if status == 402:
        return QUOTA_EXHAUSTED
    if (status is not None and status >= 500) or _OUTAGE.search(text):
        return PROVIDER_OUTAGE
    if _TIMEOUT.search(text):
        return TIMEOUT
    if _NETWORK.search(text):
        return NETWORK
    if _MALFORMED.search(text):
        return MALFORMED
    if re.search(r"max_iterations|ran out of (?:steps|iterations)|iteration limit", text, re.I):
        return BUDGET
    return UNKNOWN


def _auth_kind(cls: str, text: str, *, subscription: bool, credential_configured: bool | None) -> str:
    """Whose problem an auth failure is. On a subscription account nothing Chris configured was sent, so a rejected
    'API key' is the provider's own session failing (the Codex incident), not a key to set up."""
    if cls not in (CREDENTIAL_INVALID, AUTH_EXPIRED):
        return cls
    if cls == AUTH_EXPIRED:
        return AUTH_EXPIRED
    if subscription and not credential_configured:
        return PROVIDER_AUTH
    if credential_configured is False:
        return CREDENTIAL_MISSING
    return CREDENTIAL_INVALID


def _recovery(text: str, now: float) -> tuple[float | None, float | None]:
    for pattern in (_CLAUDE_RESET, _RESET_AT):
        match = pattern.search(text)
        if match:
            at = float(match.group(1))
            return max(0.0, at - now), at
    match = _RETRY_AFTER.search(text)
    if match:
        seconds = _seconds(match.group(1), match.group(2))
        return seconds, now + seconds
    return None, None


# ── provider-specific readers ────────────────────────────────────────────────
def _codex(text: str, status: int | None, cls: str) -> str:
    """Codex through ChatGPT sign-in. Its backend words a broken session as 'Incorrect API key provided' (401)."""
    if re.search(r"usage limit|you've hit your|usage_limit_reached|rate_limit_exceeded.*plan", text, re.I):
        return QUOTA_EXHAUSTED
    if cls in (CREDENTIAL_INVALID, PROVIDER_AUTH) and not _EXPIRED.search(text):
        return CREDENTIAL_INVALID  # _auth_kind turns this into PROVIDER_AUTH: no key of Chris's was sent
    return cls


def _claude_code(text: str, status: int | None, cls: str) -> str:
    """Claude Code subscription: weekly / 5-hour walls, and OAuth tokens that expire."""
    if re.search(r"usage limit reached|weekly limit|5-hour limit|out of (?:extra )?usage|limit will reset", text, re.I):
        return QUOTA_EXHAUSTED
    if re.search(r"oauth token (?:has )?expired|token has expired|please run /login", text, re.I):
        return AUTH_EXPIRED
    return cls


def _openrouter(text: str, status: int | None, cls: str) -> str:
    """OpenRouter: a 429 is usually one upstream's limit (the key is healthy); a 402 is the account's credits."""
    if status == 402 or re.search(r"insufficient credits|more credits|credit limit", text, re.I):
        return QUOTA_EXHAUSTED
    if status == 429 or re.search(r"rate-?limited upstream|temporarily rate-?limited", text, re.I):
        return RATE_LIMITED
    return cls


_READERS = {"openai-codex": _codex, "codex": _codex, "claude-code": _claude_code, "openrouter": _openrouter}


# ── words ────────────────────────────────────────────────────────────────────
_SPOKEN = {"openai-codex": "Codex", "codex": "Codex", "claude-code": "Claude", "anthropic": "Claude",
           "openai-api": "OpenAI", "xai": "Grok", "xai-oauth": "Grok", "openrouter": "OpenRouter", "gemini": "Gemini",
           "deepseek": "DeepSeek", "ollama": "the local model", "local": "the local model"}
_MODEL_NAMES = re.compile(r"(luna|terra|sol|astra|opus|sonnet|haiku|fable|grok|gemini|deepseek|qwen|llama)", re.I)


def spoken(account: str, model: str = "") -> str:
    """How Chris calls a route: 'Codex', 'Claude', 'Luna'. Model names only where they are what people say."""
    found = _MODEL_NAMES.search(model or "")
    name = found.group(1).lower() if found else ""
    if name in ("luna", "terra", "sol", "astra"):
        return name.title()
    if name == "haiku" and account in ("claude-code", "anthropic", "openrouter"):
        return "Haiku"
    return _SPOKEN.get((account or "").lower(), (account or "the provider").title())


def who(failure: ProviderFailure, label: str = "") -> str:
    """Who failed, as Chris would say it: the provider when the whole account is affected ("Codex is down"), the
    model when only it is ("Luna isn't available")."""
    if not failure.account:
        return label or "The model"
    return spoken(failure.account, failure.model) if failure.rule.scope == "model" else spoken(failure.account)


def summary(failure: ProviderFailure) -> str:
    who_ = who(failure)
    until = _until(failure.resets_at)
    cls = failure.failure_class
    if cls == QUOTA_EXHAUSTED:
        return f"{who_} is out of usage{' until ' + until if until else ' until its limit resets'}."
    if cls == RATE_LIMITED:
        return f"{who_} is rate-limited right now."
    if cls == PROVIDER_AUTH:
        return f"{who_}'s own sign-in is failing on the provider's side; nothing in your setup needs changing."
    if cls == AUTH_EXPIRED:
        return f"{who_}'s sign-in has expired."
    if cls == CREDENTIAL_INVALID:
        return f"{who_} rejected the key configured for it."
    if cls == CREDENTIAL_MISSING:
        return f"{who_} has no credential configured."
    if cls == MODEL_UNAVAILABLE:
        return f"{failure.model or 'That model'} isn't available on {spoken(failure.account)} right now."
    if cls == PROVIDER_OUTAGE:
        return f"{who_} is having a service problem."
    if cls == NETWORK:
        return f"{who_} couldn't be reached."
    if cls == TIMEOUT:
        return f"{who_} didn't answer in time."
    if cls == MALFORMED:
        return f"{who_} sent back an unreadable answer."
    if cls == CONFIG_ERROR:
        return f"{who_}'s connection settings don't work."
    if cls == CAPABILITY:
        return f"{who_} can't do what this work needs."
    if cls == CONTEXT_OVERFLOW:
        return f"This work is too large for {who_}'s context."
    if cls == CONTENT_POLICY:
        return f"{who_} declined this request."
    if cls == CANCELLED:
        return "Stopped."
    if cls == BUDGET:
        return "The work ran out of steps before finishing."
    return f"{who_} failed unexpectedly."


def _until(at: float | None) -> str:
    if not at:
        return ""
    from datetime import datetime
    moment = datetime.fromtimestamp(at)
    today = datetime.now().date()
    clock = moment.strftime("%-I:%M %p").lower()
    if moment.date() == today:
        return clock
    return f"{moment.strftime('%a')} {clock}"
