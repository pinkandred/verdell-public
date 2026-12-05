"""Slice 12: provider failures are classified from facts, deterministically, with no model call.

Each fixture is a real error shape: the text Hermes reports for a failed run, plus its own verdict when it gives one.
"""

from __future__ import annotations

import time

import pytest

from verdell.resilience import failures as F
from verdell.resilience import planner as P
from verdell.resilience.failures import classify, redact
from verdell.resilience.health import ProviderHealth
from verdell.resilience.preferences import Preferences, names, read
from verdell.storage import Database

NOW = 1_800_000_000.0

#: The Codex incident, as it reached Verdell: ChatGPT sign-in, no API key anywhere, and a 401 that blames a key.
CODEX_INCIDENT = {"error": "HTTP 401: Incorrect API key provided: sk-svcac…. You can find your API key at "
                           "https://platform.openai.com/account/api-keys.",
                  "failure": {"failure_reason": "auth", "failure_retryable": False}}


def test_the_codex_incident_is_the_providers_session_failing_not_a_key_to_configure():
    f = classify(CODEX_INCIDENT["error"], failure_reason="auth", failure_retryable=False, account="openai-codex",
                 model="gpt-5.6-luna", auth_kind="subscription", credential_configured=False, now=NOW)
    assert f.failure_class == F.PROVIDER_AUTH
    assert f.status == 401 and f.auth_related and not f.retryable and f.fallback_allowed
    assert not f.user_action  # nothing for Chris to set up
    assert "API key" not in f.summary and "key" not in f.summary.lower()
    assert f.summary == "Codex's own sign-in is failing on the provider's side; nothing in your setup needs changing."
    assert "sk-svcac" not in f.raw and "[redacted]" in f.raw
    assert "sk-svcac" not in str(f.public())


def test_the_same_401_on_a_key_chris_configured_is_his_key_to_fix():
    f = classify("HTTP 401: Incorrect API key provided: sk-live-abcdef123456", account="openai-api",
                 auth_kind="api_key", credential_configured=True, now=NOW)
    assert f.failure_class == F.CREDENTIAL_INVALID and f.user_action and not f.retryable
    assert "sk-live" not in f.raw


def test_an_expired_sign_in_is_not_a_bad_key():
    f = classify("OAuth token has expired. Please run /login", account="claude-code", auth_kind="subscription",
                 now=NOW)
    assert f.failure_class == F.AUTH_EXPIRED and f.user_action


@pytest.mark.parametrize("error, account, expected, retryable", [
    ("HTTP 429: Rate limit exceeded. Retry-After: 3", "openrouter", F.RATE_LIMITED, True),
    ("HTTP 429: This model is temporarily rate-limited upstream. Retry after 120 seconds", "openrouter",
     F.RATE_LIMITED, False),
    ("HTTP 402: Insufficient credits. Add more credits", "openrouter", F.QUOTA_EXHAUSTED, False),
    (f"Claude AI usage limit reached|{int(NOW) + 7200}", "claude-code", F.QUOTA_EXHAUSTED, False),
    ("You've reached your weekly limit. Your limit will reset Monday.", "claude-code", F.QUOTA_EXHAUSTED, False),
    ("You've hit your usage limit. Try again in 3 days.", "openai-codex", F.QUOTA_EXHAUSTED, False),
    ("HTTP 503: Service Unavailable", "anthropic", F.PROVIDER_OUTAGE, True),
    ("HTTP 529: Overloaded", "anthropic", F.PROVIDER_OUTAGE, True),
    ("Request timed out.", "deepseek", F.TIMEOUT, True),
    ("Hermes can't reach the model provider. You may be offline.", "deepseek", F.NETWORK, True),
    ("HTTP 404: The model `gpt-9` does not exist", "openai-api", F.MODEL_UNAVAILABLE, False),
    ("HTTP 400: This model does not support tools", "ollama", F.CAPABILITY, False),
    ("Malformed provider streaming response: expected ident at line 1", "deepseek", F.MALFORMED, True),
    ("", "deepseek", F.BUDGET, False),
])
def test_classes(error, account, expected, retryable):
    f = classify(error, account=account, auth_kind="api_key", credential_configured=True, now=NOW)
    assert (f.failure_class, f.retryable) == (expected, retryable)


def test_hermes_verdict_is_used_when_the_text_is_bare():
    assert classify("boom", failure_reason="server_error", account="xai", now=NOW).failure_class == F.PROVIDER_OUTAGE
    assert classify("boom", failure_reason="billing", account="xai", now=NOW).failure_class == F.QUOTA_EXHAUSTED
    assert classify("boom", failure_reason="timeout", account="xai", now=NOW).failure_class == F.TIMEOUT


def test_a_known_reset_is_kept():
    f = classify(f"Claude AI usage limit reached|{int(NOW) + 7200}", account="claude-code", now=NOW)
    assert f.resets_at == NOW + 7200 and f.recovery_s == 7200
    f = classify("HTTP 429: Rate limit exceeded. Retry-After: 3", account="openrouter", now=NOW)
    assert f.recovery_s == 3


def test_rate_limit_wording_is_not_a_quota():
    f = classify("Rate limit reached for gpt-5 in organization org-abc123 on requests per min (RPM): Limit 500",
                 account="openai-api", now=NOW)
    assert f.failure_class == F.RATE_LIMITED
    assert "org-abc123" not in f.raw


def test_redaction():
    text = redact("Bearer abcdefghijklmnop sk-ant-api03-XYZ eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig "
                  "xai-abc123 AIzaSyA1234567890")
    for secret in ("abcdefghijklmnop", "sk-ant", "eyJhbGci", "xai-abc", "AIzaSy"):
        assert secret not in text


# ── health: evidence, expiry, recovery ───────────────────────────────────────
def test_health_expires_and_a_success_clears_it(tmp_path):
    clock = [NOW]
    health = ProviderHealth(Database(tmp_path / "h.db"), clock=lambda: clock[0])
    health.record_failure(classify("HTTP 503: Service Unavailable", account="anthropic", now=NOW))
    assert health.state("anthropic", "opus").state == "unavailable" and health.state("anthropic").blocking
    clock[0] += 11 * 60  # an outage from eleven minutes ago says nothing now
    assert health.state("anthropic").state == "healthy"
    health.record_failure(classify("Request timed out.", account="deepseek", now=clock[0]))
    assert health.state("deepseek").state == "degraded" and not health.state("deepseek").blocking
    reset = clock[0] + 3 * 3600
    health.record_failure(classify(f"Claude AI usage limit reached|{int(reset)}", account="claude-code",
                                   now=clock[0]))
    clock[0] += 2 * 3600
    assert health.state("claude-code").state == "quota_exhausted"  # a known reset holds until the reset
    clock[0] += 3600 + 1
    assert health.state("claude-code").state == "healthy"
    health.record_failure(classify("HTTP 429: Too Many Requests. Retry-After: 30", account="openrouter",
                                   now=clock[0]))
    assert health.state("openrouter").blocking
    health.record_success("openrouter")
    assert health.state("openrouter").state == "healthy"


def test_a_missing_model_suppresses_that_model_only(tmp_path):
    health = ProviderHealth(Database(tmp_path / "h.db"), clock=lambda: NOW)
    health.record_failure(classify("HTTP 404: model_not_found", account="openai-api", model="gpt-9", now=NOW))
    assert health.state("openai-api", "gpt-9").blocking
    assert not health.state("openai-api", "gpt-5").blocking


def test_raw_diagnostics_are_kept_internally_and_redacted(tmp_path):
    health = ProviderHealth(Database(tmp_path / "h.db"), clock=lambda: NOW)
    f = classify(CODEX_INCIDENT["error"], account="openai-codex", auth_kind="subscription", now=NOW)
    ref = health.record_failure(f, project_id="prj_x", subject_id="ltn_x")
    row = health.diagnostics(ref)
    assert row["failure_class"] == F.PROVIDER_AUTH and row["status"] == 401
    assert "Incorrect API key" in row["raw"] and "sk-svcac" not in row["raw"]


# ── preferences in words ─────────────────────────────────────────────────────
@pytest.mark.parametrize("text, expected", [
    ("From now on, if Claude is unavailable, just use Codex.", {"rule": {"when": "claude", "use": "codex"}}),
    ("if codex is down use claude", {"rule": {"when": "codex", "use": "claude"}}),
    ("When Claude runs out, switch to Codex", {"rule": {"when": "claude", "use": "codex"}}),
    ("Never fall back to Grok automatically.", {"never": "grok"}),
    ("Ask me before switching to a more expensive model.", {"ask_costlier": True}),
    ("Always ask before switching providers.", {"mode": "ask"}),
    ("Never switch providers automatically", {"mode": "off"}),
    ("Just switch automatically", {"mode": "auto"}),
    ("use Claude to fix the parser", None),
    ("why is price() so simple?", None),
    ("if the test is down, use the cache", None),
])
def test_preferences_in_words(text, expected):
    assert read(text) == expected


def test_names_match_accounts_the_way_chris_means_them():
    assert names("claude", "claude-code") and names("claude", "anthropic")
    assert names("claude", "openrouter", "anthropic/claude-opus-4") and not names("claude", "openrouter", "x-ai/grok-4")
    assert names("grok", "xai") and not names("grok", "openai-codex")
    assert Preferences(never=["grok"]).refuses("openrouter", "x-ai/grok-4")
    assert Preferences(allow_openrouter=False).refuses("openrouter", "anthropic/claude-opus-4")


# ── the planner, directly ────────────────────────────────────────────────────
def _c(route, account, model, tier="standard", cost=2, **kw):
    return P.Candidate(route, account, model, tier=tier, cost=cost, **kw)


CLAUDE = _c("r1", "claude-code", "sonnet")
CODEX = _c("r2", "openai-codex", "gpt-5.6-sol")
LUNA = _c("r3", "openai-codex", "gpt-5.6-luna", tier="light", cost=1)


def _quota():
    return classify("You've reached your weekly limit.", account="claude-code", now=NOW)


def test_retry_cap_prevents_loops():
    timeout = classify("Request timed out.", account="claude-code", now=NOW)
    s = P.Situation(timeout, CLAUDE, (CODEX,), attempts=P.MAX_ATTEMPTS)
    assert P.decide(s).action == P.STOP
    assert P.decide(P.Situation(timeout, CLAUDE, (CODEX,), retries=1)).action == P.FALLBACK
    assert P.decide(P.Situation(timeout, CLAUDE, (CODEX,), retries=0)).action == P.RETRY
    assert P.decide(P.Situation(timeout, CLAUDE, (CODEX,), retries=1, fallbacks=P.MAX_FALLBACKS)).action == P.WAIT


def test_a_metered_fallback_asks_first_and_a_tier_up_does_not():
    metered = _c("r4", "anthropic", "claude-sonnet-4-6", cost=5)
    assert P.decide(P.Situation(_quota(), CLAUDE, (metered,))).why == "costlier"
    assert P.decide(P.Situation(_quota(), CLAUDE, (metered,), prefs=Preferences(ask_costlier=False))).action == P.FALLBACK
    deep = _c("r5", "openai-codex", "gpt-5.6-terra", tier="deep", cost=3)
    assert P.decide(P.Situation(_quota(), CLAUDE, (deep,))).action == P.FALLBACK


def test_modes():
    assert P.decide(P.Situation(_quota(), CLAUDE, (CODEX,), prefs=Preferences(mode="ask"))).action == P.ASK
    assert P.decide(P.Situation(_quota(), CLAUDE, (CODEX,), prefs=Preferences(mode="off"))).action == P.WAIT


def test_messages_are_short_in_attention_mode():
    outage = classify("HTTP 503: Service Unavailable", account="openai-codex", model="gpt-5.6-sol", now=NOW)
    ask = P.Decision(P.ASK, options=(CLAUDE,), why="named")
    assert P.message(ask, outage, CODEX, adhd=True) == "Codex is down. I can continue this with Claude. Continue?"
    moved = P.Decision(P.FALLBACK, CLAUDE)
    assert P.message(moved, outage, CODEX, adhd=True) == "Codex is down, so I continued with Claude."
    assert P.message(P.Decision(P.FALLBACK, LUNA), outage, CODEX, adhd=False, small=True) == \
        "Codex is having a service problem. I switched this small change to Luna."
    assert P.message(P.Decision(P.RETRY), outage, CODEX, adhd=False) == ""


def test_time_is_not_needed_for_the_rules():
    # The classifier is deterministic for the same inputs.
    a = classify(CODEX_INCIDENT["error"], account="openai-codex", auth_kind="subscription", now=NOW)
    b = classify(CODEX_INCIDENT["error"], account="openai-codex", auth_kind="subscription", now=NOW)
    assert a == b and time.time() > 0
