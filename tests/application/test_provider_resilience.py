"""Slice 12: provider resilience. Verdell keeps the work moving when a provider fails, without Chris routing it.

Everything runs on a scripted runtime: each launch takes the next scripted result (success, or a real error shape a
provider produced). No provider is called, no quota is spent and no credential is touched.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from verdell import attention as att
from verdell.access import VERDELL_DEFAULT
from verdell.collective import ToolPolicy
from verdell.executions import ExecutionState, WorkKind
from verdell.identity import VERDELL_ID
from verdell.orchestration import ExecutionOutcome
from verdell.resilience import planner as P

from .test_adaptive_verdell import Provider
from .test_lab_api import PROPOSAL, Runtime, _turns, lab  # noqa: F401

CODEX_401 = {"error": "HTTP 401: Incorrect API key provided: sk-svcac…. You can find your API key at "
                      "https://platform.openai.com/account/api-keys.",
             "failure": {"failure_reason": "auth", "failure_retryable": False}}
LABELS = {"claude-code": "Claude Code", "openai-codex": "Codex", "deepseek": "DeepSeek", "xai": "xAI",
          "anthropic": "Anthropic", "openrouter": "OpenRouter"}


def quota(hours: float = 2.0) -> dict:
    return {"error": f"Claude AI usage limit reached|{int(time.time() + hours * 3600)}",
            "failure": {"failure_reason": "rate_limit"}}


def fail(error: str, **extra) -> dict:
    return {"error": error, **extra}


class Scripted(Runtime):
    """Each launch takes the next scripted result: ``None`` succeeds (applying the next edit), a dict fails."""

    def __init__(self, app, folder):
        super().__init__(app, folder)
        self.results: list = []

    def launch(self, record, *, message, author, resume):
        result = self.results.pop(0) if self.results else None
        if result is None:
            return super().launch(record, message=message, author=author, resume=resume)
        record = self.app.executions.get(record.id)
        project = self.app.projects.get(record.project_id)
        launch = self.app.lab.shape_launch(record, project, policy=ToolPolicy("verdell", VERDELL_DEFAULT),
                                           workspace=Path(record.workspace), roots=(), where="WHERE")
        self.launches.append({"message": message, "prompt": launch.prompt, "route_id": launch.route_id,
                              "role": launch.role, "execution_id": record.id, "resume": resume,
                              "workspace": record.workspace, "failed": True})
        if result.get("edit"):
            result["edit"](Path(record.workspace))
        self.app.lab._finished(SimpleNamespace(execution_id=record.id), ExecutionOutcome(
            record.id, ExecutionState.FAILED, 1, result.get("text", ""), result["error"], {}, result.get("failure", {})))
        return SimpleNamespace(execution_id=record.id)


@pytest.fixture()
def res(lab, monkeypatch):  # noqa: F811
    runtime = Scripted(lab.app, lab.folder)
    lab.runtime = runtime
    resolver = lab.app.route_resolver
    # The route checks run as for any launch; only the machine's own sign-ins are stood in for.
    monkeypatch.setattr(resolver, "_runtime_secret", lambda route: "subscription-token")
    monkeypatch.setattr(resolver, "_runtime_supports", lambda route: None)
    monkeypatch.setattr(resolver, "_runtime_base_url", lambda route: "https://provider.example")
    monkeypatch.setattr(resolver, "_model_allowed", None)
    lab.sleeps = []
    lab.app.resilience.sleep = lab.sleeps.append
    return lab


def configure(project, monkeypatch, *, keys=(), **roles):
    """Global role routes (``conversation=("claude-code", "sonnet")``) and the connected accounts model choice sees."""
    for name in keys:
        project.app.secrets.put(name, "sk-test-not-real")
    models: dict[str, list[str]] = {}
    for role, spec in roles.items():
        account, model = spec[:2]
        body = {"account": account, "model": model}
        if len(spec) > 2:
            body.update({"fallback_account": spec[2][0], "fallback_model": spec[2][1]})
        project.app.product_settings.set_route("global", "", role, body)
        models.setdefault(account, []).append(model)
        if len(spec) > 2:
            models.setdefault(spec[2][0], []).append(spec[2][1])
    views = [{"id": a, "label": LABELS.get(a, a), "enabled": True, "credential_present": True} for a in models]
    monkeypatch.setattr(project.app.product_settings, "list_providers", lambda: views)
    monkeypatch.setattr(project.app.product_settings, "list_models",
                        lambda account: [{"id": m} for m in models.get(account, [])])


def send(project, text, **body):
    response = project.client.post(f"/v1/lab/projects/{project.id}/turns", json={"text": text, **body})
    assert response.status_code == 200, response.text
    return response.json()


def route_of(project, route_id):
    route = project.app.routes.get(route_id)
    return route.account, route.model


def said(project):
    messages = project.client.get(f"/v1/lab/projects/{project.id}/thread").json()["messages"]
    return [m["content"] for m in messages if m["role"] == "assistant"]


def needs_you(project):
    return [i for i in project.app.attention.open_items(project.id) if i.needs_user]


def outcome_row(project, turn_id):
    return project.app.route_outcomes.get(turn_id)


STANDARD = dict(conversation=("claude-code", "opus"), reviewer=("openai-codex", "gpt-5.6-sol"))


# ── 1, 9, C: rate limits get a bounded retry, then an equivalent fallback ────
def test_a_rate_limit_is_retried_once_then_an_equivalent_route_takes_over(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [fail("HTTP 429: Rate limit exceeded. Retry-After: 2"),
                            fail("HTTP 429: Rate limit exceeded. Retry-After: 2"), None]
    send(res, "why is price() so simple?")
    launches = res.runtime.launches
    assert [l["route_id"] for l in launches[:2]] == ["", ""]  # the automatic route, twice
    assert launches[1]["resume"] and res.sleeps == [5.0]
    assert route_of(res, launches[2]["route_id"]) == ("openai-codex", "gpt-5.6-sol")
    turn = _turns(res)[-1]
    assert turn["state"] == "answered"
    assert turn["context"]["fallback"]["by"] == "auto" and turn["context"]["fallback"]["label"] == "Sol"
    assert said(res)[-2] == "Claude is rate-limited right now. I switched this to Sol."
    assert needs_you(res) == []  # nothing for Chris to do
    row = outcome_row(res, turn["id"])
    assert (row["failure_class"], row["preferred_route"], row["fallback_route"], row["fallback_by"],
            row["fallback_ok"]) == ("rate_limited", "Claude", "Sol", "auto", 1)


def test_a_long_retry_after_moves_on_instead_of_waiting(res, monkeypatch):
    configure(res, monkeypatch, keys=("OPENROUTER_API_KEY",), conversation=("openrouter", "anthropic/claude-sonnet-4"),
              reviewer=("openrouter", "google/gemini-2.5-pro"), planning=("openai-codex", "gpt-5.6-sol"))
    res.runtime.results += [fail("HTTP 429: This model is temporarily rate-limited upstream. Retry after 120 seconds"),
                            None]
    send(res, "why is price() so simple?")
    assert res.sleeps == [] and len(res.runtime.launches) == 2
    assert route_of(res, res.runtime.launches[1]["route_id"])[0] != "openrouter"  # the whole account is limited


# ── 2, B: a quota wall is never retried, and the route is not called again until reset ────────────────────────
def test_a_weekly_limit_is_not_retried_and_later_turns_skip_the_dead_route(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota(hours=3), None]
    send(res, "why is price() so simple?")
    assert len(res.runtime.launches) == 2 and res.sleeps == []
    health = res.app.resilience.health.state("claude-code", "opus")
    assert health.state == "quota_exhausted" and health.until > time.time() + 2.9 * 3600
    # The next turn does not spend a call finding out again: it starts on the fallback.
    send(res, "and why is check.sh like that?")
    assert route_of(res, res.runtime.launches[-1]["route_id"]) == ("openai-codex", "gpt-5.6-sol")
    assert len(res.runtime.launches) == 3
    assert said(res)[-2].startswith("Claude is out of usage until ")


# ── 3, 4, A: the Codex 401 incident ──────────────────────────────────────────
def test_the_codex_incident_moves_to_claude_and_never_asks_for_an_api_key(res, monkeypatch):
    configure(res, monkeypatch, conversation=("openai-codex", "gpt-5.6-sol"), reviewer=("claude-code", "sonnet"))
    assert not res.app.secrets.present("OPENAI_API_KEY")
    res.runtime.results += [CODEX_401, None]
    send(res, "why is price() so simple?")
    launches = res.runtime.launches
    assert len(launches) == 2 and res.sleeps == []  # a 401 is not hammered
    assert route_of(res, launches[1]["route_id"]) == ("claude-code", "sonnet")
    turn = _turns(res)[-1]
    assert turn["context"]["provider_failure"]["failure_class"] == "provider_auth"
    assert res.app.resilience.health.state("openai-codex").state == "auth_failed"
    line = said(res)[-2]
    assert line == ("Codex's own sign-in is failing on the provider's side; nothing in your setup needs changing. "
                    "I switched this to Claude.")
    assert "key" not in line.lower()
    assert [i for i in needs_you(res) if i.kind == att.CREDENTIAL] == []  # not "configure an API key"


def test_a_rejected_key_chris_configured_is_not_retried_and_asks_him_to_fix_it(res, monkeypatch):
    configure(res, monkeypatch, keys=("DEEPSEEK_API_KEY",), conversation=("deepseek", "deepseek-chat"),
              reviewer=("claude-code", "sonnet"))
    res.runtime.results += [fail("HTTP 401: Authentication Fails, Your api key: ****abcd is invalid"), None]
    send(res, "why is price() so simple?")
    assert len(res.runtime.launches) == 2 and res.sleeps == []  # not treated like a rate limit
    assert route_of(res, res.runtime.launches[1]["route_id"])[0] == "claude-code"
    (item,) = needs_you(res)
    assert item.kind == att.CREDENTIAL and "Settings" in item.detail


# ── 5, 6: service errors and timeouts ────────────────────────────────────────
def test_a_service_error_gets_one_retry_then_fallback(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [fail("HTTP 503: Service Unavailable"), fail("HTTP 503: Service Unavailable"), None]
    send(res, "why is price() so simple?")
    assert res.sleeps == [3.0] and len(res.runtime.launches) == 3
    assert route_of(res, res.runtime.launches[2]["route_id"])[0] == "openai-codex"


def test_a_timeout_gets_one_short_retry_on_the_same_route(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [fail("Request timed out."), None]
    send(res, "why is price() so simple?")
    assert res.sleeps == [2.0] and [l["route_id"] for l in res.runtime.launches] == ["", ""]
    turn = _turns(res)[-1]
    assert turn["state"] == "answered" and "fallback" not in turn["context"]
    # A retry is not history and not news.
    assert [e for e in res.app.history.events.list(res.id) if e.kind.startswith("provider.")] == []
    assert not any("timed out" in line for line in said(res))


# ── 7, 8, 10, 25: explicit choices and standing rules ────────────────────────
def test_claude_only_is_never_substituted(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota()]
    send(res, "Claude only: why is price() so simple?")
    assert len(res.runtime.launches) == 1
    turn = _turns(res)[-1]
    assert turn["state"] == "waiting_provider" and turn["choice"]["only"] is True
    assert "You asked for Claude only, so this waits" in said(res)[-1]
    (item,) = needs_you(res)
    assert item.kind == att.DECISION


def test_a_named_model_asks_before_switching_and_continue_takes_the_offer(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota(), None]
    send(res, "use Claude: why is price() so simple?")
    turn = _turns(res)[-1]
    assert turn["state"] == "waiting_fallback" and len(res.runtime.launches) == 1
    assert said(res)[-1].endswith("Continue with Sol? Say “continue” or “wait”.")
    assert len(needs_you(res)) == 1
    send(res, "continue")
    assert route_of(res, res.runtime.launches[-1]["route_id"]) == ("openai-codex", "gpt-5.6-sol")
    turn = _turns(res)[-1]
    assert turn["state"] == "answered" and turn["context"]["fallback"]["by"] == "you"
    assert needs_you(res) == []
    assert outcome_row(res, turn["id"])["approval"] == "yes"


def test_wait_holds_the_turn_and_try_again_retries_the_named_model(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota(), None]
    send(res, "use Claude: why is price() so simple?")
    send(res, "wait")
    turn = _turns(res)[-1]
    assert turn["state"] == "waiting_provider" and outcome_row(res, turn["id"])["approval"] == "no"
    send(res, "try again")
    assert res.runtime.launches[-1]["route_id"] and route_of(res, res.runtime.launches[-1]["route_id"])[0] == \
        "claude-code"
    assert _turns(res)[-1]["state"] == "answered"


def test_a_standing_rule_said_in_words_answers_for_a_named_model(res, monkeypatch):
    configure(res, monkeypatch, conversation=("claude-code", "sonnet"), worker=("openai-codex", "gpt-5.6-luna"))
    reply = send(res, "From now on, if Claude is unavailable, just use Codex.")
    assert reply["said"] == "Noted: if Claude is unavailable, I'll continue with Codex."
    assert res.app.resilience.preferences.get().rules == [{"when": "claude", "use": "codex"}]
    assert res.runtime.launches == []  # a preference, not work
    res.runtime.results += [quota(), None]
    send(res, "use Claude: why is price() so simple?")
    turn = _turns(res)[-1]
    assert turn["state"] == "answered" and turn["context"]["fallback"]["by"] == "rule"
    assert route_of(res, res.runtime.launches[-1]["route_id"])[0] == "openai-codex"
    assert needs_you(res) == []


def test_never_fall_back_to_grok_is_respected(res, monkeypatch):
    configure(res, monkeypatch, keys=("XAI_API_KEY",), conversation=("claude-code", "sonnet"),
              reviewer=("xai", "grok-4"))
    send(res, "Never fall back to Grok automatically.")
    res.runtime.results += [quota()]
    send(res, "why is price() so simple?")
    assert len(res.runtime.launches) == 1
    turn = _turns(res)[-1]
    assert turn["state"] == "waiting_provider"
    assert "Grok" not in (turn["context"].get("fallback") or {}).get("label", "")


def test_ask_mode_and_off_mode(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.client.put("/v1/fallback", json={"text": "Always ask before switching providers."})
    res.runtime.results += [quota()]
    send(res, "why is price() so simple?")
    assert _turns(res)[-1]["state"] == "waiting_fallback"
    res.client.put("/v1/fallback", json={"mode": "off"})
    res.app.resilience.health.clear("claude-code")
    res.runtime.results += [quota()]
    send(res, "and check.sh?")
    assert _turns(res)[-1]["state"] == "waiting_provider"
    assert "Automatic fallback is off" in said(res)[-1]


# ── 12, 13, 14, D, E: capability and quality ─────────────────────────────────
def test_a_fallback_without_a_required_capability_is_rejected(res, monkeypatch):
    configure(res, monkeypatch, keys=("DEEPSEEK_API_KEY",), conversation=("claude-code", "sonnet"),
              reviewer=("deepseek", "deepseek-reasoner"))
    res.runtime.results += [quota()]
    send(res, "why is price() so simple?")
    turn = _turns(res)[-1]
    assert len(res.runtime.launches) == 1 and turn["state"] == "waiting_provider"
    assert turn["context"]["fallback_offer"]["why"] == "capability"
    assert "No other connected model can do what this work needs" in said(res)[-1]


def test_an_architecture_task_is_never_silently_downgraded(res, monkeypatch):
    configure(res, monkeypatch, reasoning=("claude-code", "opus"), conversation=("claude-code", "sonnet"),
              worker=("openai-codex", "gpt-5.6-luna"))
    res.runtime.results += [quota()]
    send(res, "how should we restructure the pricing architecture? what are the trade-offs?")
    turn = _turns(res)[-1]
    assert turn["context"]["route_plan"]["tier"] == "deep"
    assert turn["state"] == "waiting_fallback" and len(res.runtime.launches) == 1
    assert turn["context"]["fallback_offer"]["why"] == "weaker"
    assert "needs a stronger model" in said(res)[-1]


def test_an_architecture_task_moves_to_another_strong_route(res, monkeypatch):
    configure(res, monkeypatch, reasoning=("claude-code", "opus", ("openai-codex", "gpt-6-astra")),
              conversation=("claude-code", "sonnet"), worker=("openai-codex", "gpt-5.6-luna"))
    res.runtime.results += [quota(), None]
    send(res, "how should we restructure the pricing architecture? what are the trade-offs?")
    assert route_of(res, res.runtime.launches[-1]["route_id"]) == ("openai-codex", "gpt-6-astra")
    assert _turns(res)[-1]["context"]["fallback"]["reason"] == "is the configured fallback for this route"


def test_a_small_change_uses_the_cheaper_configured_fallback_without_interrupting(res, monkeypatch):
    configure(res, monkeypatch, conversation=("openai-codex", "gpt-5.6-terra"),
              worker=("claude-code", "haiku", ("openai-codex", "gpt-5.6-luna")))
    res.app.resilience.health.clear("openai-codex")
    res.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # label\n"))
    res.runtime.results += [fail("HTTP 529: Overloaded"), fail("HTTP 529: Overloaded"), None]
    send(res, "add a comment to price()")
    turn = _turns(res)[-1]
    assert turn["context"]["route_plan"]["tier"] == "light"
    assert route_of(res, res.runtime.launches[-1]["route_id"]) == ("openai-codex", "gpt-5.6-luna")
    assert turn["state"] == "proven" and needs_you(res) == []
    assert said(res)[-2] == "Claude is having a service problem. I switched this small change to Luna."


# ── 15, 16: the task and the partial work survive ────────────────────────────
def test_fallback_carries_the_task_brain_and_partial_work(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.app.brain.store.add_memory(project_id=res.id, kind="decision", text="Prices are integers in cents")
    checkpoint_files = (res.folder / "price.py").read_text()

    def partial(folder):
        (folder / "price.py").write_text("def price(cents):\n    return cents\n")

    res.runtime.results += [dict(fail("HTTP 503: Service Unavailable"), edit=partial),
                            fail("HTTP 503: Service Unavailable"), None]
    res.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(cents):\n    return cents  # x\n"))
    send(res, "rename x to cents in price()")
    first, taken = res.runtime.launches[0], res.runtime.launches[2]
    assert checkpoint_files != (res.folder / "price.py").read_text()
    # The fallback gets the same request, told what is already done, in a fresh session, with the project's Brain.
    assert "rename x to cents in price()" in taken["message"] and "Do not start again from scratch" in taken["message"]
    assert "price.py (+" in taken["message"]
    assert "Prices are integers in cents" in taken["prompt"]
    assert taken["execution_id"] != first["execution_id"] and not taken["resume"]
    assert taken["workspace"] == first["workspace"] == str(res.folder)
    turn = _turns(res)[-1]
    assert turn["checkpoint"]  # the checkpoint from before any change still stands for undo


def test_an_experiment_copy_is_handed_to_the_fallback(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [dict(fail("HTTP 503: Service Unavailable"),
                                 edit=lambda f: (f / "price.py").write_text("half\n")),
                            fail("HTTP 503: Service Unavailable"), None]
    send(res, "try it in a copy: make price() round")
    first, taken = res.runtime.launches[0], res.runtime.launches[2]
    assert taken["workspace"] == first["workspace"] != str(res.folder)
    assert (Path(taken["workspace"]) / "price.py").read_text() == "half\n"  # the partial work is still there


# ── 17: caps ─────────────────────────────────────────────────────────────────
def test_the_attempt_cap_stops_a_loop(res, monkeypatch):
    configure(res, monkeypatch, conversation=("claude-code", "sonnet"), reviewer=("openai-codex", "gpt-5.6-sol"),
              planning=("claude-code", "opus"), worker=("openai-codex", "gpt-5.6-luna"))
    res.runtime.results += [fail("Request timed out.")] * 10
    send(res, "why is price() so simple?")
    assert len(res.runtime.launches) <= P.MAX_ATTEMPTS
    assert _turns(res)[-1]["state"] in ("failed", "waiting_provider")


# ── 18, 19: health expires; recovery is for the next task ────────────────────
def test_recovery_is_used_by_the_next_turn_not_mid_task(res, monkeypatch):
    configure(res, monkeypatch, conversation=("claude-code", "sonnet"), worker=("claude-code", "haiku"),
              reviewer=("openai-codex", "gpt-5.6-sol"))
    clock = [time.time()]
    res.app.resilience.health.clock = lambda: clock[0]

    def broken(folder):
        (folder / "price.py").write_text("broken\n")

    res.runtime.results += [fail("HTTP 503: Service Unavailable"), fail("HTTP 503: Service Unavailable"), None, None]
    res.runtime.edits += [broken, lambda f: (f / "price.py").write_text("def price(x):\n    return x  # ok\n")]
    # Claude recovers while the fallback is still working: the repair stays on the fallback.
    original = res.runtime.launch

    def recovering(record, **kw):
        if len(res.runtime.launches) == 3:
            res.app.resilience.health.record_success("claude-code")
        return original(record, **kw)

    res.app.work._launch = recovering
    send(res, "rename x to amount in price()")
    launches = res.runtime.launches
    assert len(launches) == 4 and "did not pass" in launches[3]["message"]
    assert launches[2]["route_id"] == launches[3]["route_id"] != ""
    assert _turns(res)[-1]["state"] == "proven"
    # The next task goes back to the preferred route by itself; nothing was made sticky.
    send(res, "why is price() so simple?")
    assert res.runtime.launches[-1]["route_id"] == ""
    # And evidence expires on its own.
    res.app.resilience.health.record_failure(res.app.resilience.classify("HTTP 503", route={"account": "claude-code"}))
    assert res.app.resilience.health.state("claude-code").blocking
    clock[0] += 11 * 60
    assert not res.app.resilience.health.state("claude-code").blocking


# ── 21: attention mode ───────────────────────────────────────────────────────
def test_attention_mode_keeps_it_to_one_line(res, monkeypatch):
    configure(res, monkeypatch, conversation=("openai-codex", "gpt-5.6-sol"), reviewer=("claude-code", "sonnet"))
    res.client.put("/v1/interaction", json={"adhd_mode": True})
    res.runtime.results += [CODEX_401, None]
    send(res, "why is price() so simple?")
    assert said(res)[-2] == "Codex is down, so I continued with Claude."
    res.app.resilience.health.clear("openai-codex")
    res.runtime.results += [fail("HTTP 503: Service Unavailable")] * 2
    send(res, "use Codex: why is check.sh simple?")
    assert said(res)[-1] == "Codex is down. I can continue this with Claude. Continue?"


# ── 22, 23: telemetry and history ────────────────────────────────────────────
def test_a_meaningful_fallback_is_project_history(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota(), None]
    send(res, "why is price() so simple?")
    (event,) = [e for e in res.app.history.events.list(res.id) if e.kind.startswith("provider.")]
    assert event.kind == "provider.fallback" and event.refs["to"] == "Sol" and event.refs["from"] == "Claude"
    assert event.summary.startswith("Claude is out of usage until ") and "continued with Sol" in event.summary
    found = res.client.get(f"/v1/projects/{res.id}/history", params={"q": "out of usage"})
    assert found.status_code in (200, 404)


# ── 24: decision provider ──────────────────────────────────────────────────────────────────
def test_a_decision_provider_is_asked_in_shadow_and_its_failure_changes_nothing(res, monkeypatch):
    configure(res, monkeypatch, conversation=("claude-code", "sonnet"), reviewer=("openai-codex", "gpt-5.6-sol"),
              planning=("openai-codex", "gpt-5.6-terra"))
    shadow = Provider({"fallback_choice": {"close_enough_1": "yes", "close_enough_2": "no"}}, acting=False)
    res.app.decisions = shadow
    res.runtime.results += [quota(), None]
    send(res, "why is price() so simple?")
    assert [name for name, _ in shadow.asked if name == "fallback_choice"] == ["fallback_choice"]
    assert _turns(res)[-1]["state"] == "answered"
    assert [label[0] for label in shadow.labels] == ["fallback_choice"]  # labelled by what actually happened
    res.app.decisions = Provider(fail=True)
    res.app.resilience.health.clear("claude-code")
    res.runtime.results += [quota(), None]
    send(res, "and check.sh?")
    assert _turns(res)[-1]["state"] == "answered" and _turns(res)[-1]["context"]["fallback"]["by"] == "auto"


# ── 26: nothing secret reaches a client ──────────────────────────────────────
def test_no_raw_key_reaches_any_client_response(res, monkeypatch):
    configure(res, monkeypatch, conversation=("openai-codex", "gpt-5.6-sol"))
    res.runtime.results += [CODEX_401]
    send(res, "why is price() so simple?")
    turn = _turns(res)[-1]
    bodies = [res.client.get(f"/v1/lab/projects/{res.id}/thread").text,
              res.client.get(f"/v1/lab/turns/{turn['id']}").text, res.client.get("/v1/fallback").text,
              str([i.as_product() for i in res.app.attention.open_items(res.id)])]
    for body in bodies:
        assert "sk-svcac" not in body and "Incorrect API key" not in body
    assert turn["state"] == "waiting_provider"  # nothing else is connected


# ── Needs You answered from the Needs You list ───────────────────────────────
def test_the_offer_can_be_answered_in_needs_you(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.results += [quota(), None]
    send(res, "use Claude: why is price() so simple?")
    (item,) = needs_you(res)
    response = res.app.work.respond(item.id, "approve")
    assert response["reply"] == "continuing"
    assert _turns(res)[-1]["state"] == "answered"
    assert route_of(res, res.runtime.launches[-1]["route_id"])[0] == "openai-codex"


# ── the work service: background work and conversations outside LAB ──────────
def _task(app, project_id=""):
    return app.executions.create(project_id=project_id, member_id=VERDELL_ID, objective_id="", handoff_id="",
                                 tool_policy={}, workspace=str(app.data_dir / "ws"), kind=WorkKind.TASK.value,
                                 title="tidy the notes")


def test_background_work_continues_on_the_fallback_through_the_same_launch_path(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    app = res.app
    record = _task(app)
    snapshot = app.route_resolver.resolve(None, "", role="conversation").snapshot()
    app.executions.open_segment(record.id, snapshot)
    resumed = []
    monkeypatch.setattr(app.work, "_defer", lambda fn, delay=0.0: fn())
    monkeypatch.setattr(app.work, "resume", lambda execution_id, message, author, raw=False: resumed.append(message))
    app.work._failed_work(app.executions.get(record.id), ExecutionOutcome(
        record.id, ExecutionState.FAILED, 1, "", quota()["error"], {}, {}))
    assert resumed and "do not start again from scratch" in resumed[0]
    override = app.settings.get(f"fallback:exec:{record.id}")
    assert override["account"] == "openai-codex" and override["by"] == "auto"
    plan = app.work.plan_for(app.executions.get(record.id), message="continue", author="system:verdell")
    assert (plan.route.route.account, plan.route.route.model) == ("openai-codex", "gpt-5.6-sol")
    # A new task that asks for the dead route is moved before it spends a call.
    fresh = _task(app)
    plan = app.work.plan_for(fresh, message="another", author="human:chris")
    assert plan.route.route.account == "openai-codex"


def test_a_conversation_outside_lab_says_one_line_instead_of_the_raw_error(res, monkeypatch):
    configure(res, monkeypatch, conversation=("openai-codex", "gpt-5.6-sol"))
    app = res.app
    conversation = app.conversations.open(project_id="", member_id=VERDELL_ID)
    record = app.executions.create(project_id="", member_id=VERDELL_ID, objective_id="", handoff_id="",
                                   tool_policy={}, workspace=str(app.data_dir / "ws"),
                                   kind=WorkKind.CONVERSATION.value, title="chat", conversation_id=conversation.id)
    app.executions.open_segment(record.id, app.route_resolver.resolve(None, "", role="conversation").snapshot())
    app.work._finish_chat(app.executions.get(record.id), ExecutionOutcome(
        record.id, ExecutionState.FAILED, 1, "", CODEX_401["error"], {}, CODEX_401["failure"]))
    (reply,) = [m.content for m in app.conversations.messages(conversation.id) if m.role == "assistant"]
    assert "sk-svcac" not in reply and "API key" not in reply
    assert reply.startswith("Codex's own sign-in is failing on the provider's side")


# ── Settings ─────────────────────────────────────────────────────────────────
def test_settings_api_reads_and_writes_preferences(res):
    view = res.client.get("/v1/fallback").json()
    assert view["preferences"]["mode"] == "auto" and view["health"] == []
    put = res.client.put("/v1/fallback", json={"text": "if Codex is down use Claude"}).json()
    assert put["said"] == "Noted: if Codex is unavailable, I'll continue with Claude."
    assert put["preferences"]["rules"] == [{"when": "codex", "use": "claude"}]
    put = res.client.put("/v1/fallback", json={"ask_costlier": False, "rules": []}).json()
    assert put["preferences"]["ask_costlier"] is False and put["preferences"]["rules"] == []
    assert res.client.put("/v1/fallback", json={"mode": "sometimes"}).status_code == 422
    assert res.client.put("/v1/fallback", json={"text": "make it blue"}).status_code == 422


def test_the_proposal_flow_keeps_its_plan_through_a_fallback(res, monkeypatch):
    configure(res, monkeypatch, **STANDARD)
    res.runtime.plan_replies.append(PROPOSAL)
    send(res, "add currency formatting across the shop, plan it first")
    res.runtime.results += [dict(fail("HTTP 503: Service Unavailable")), fail("HTTP 503: Service Unavailable"), None]
    res.runtime.edits.append(lambda f: (f / "price.py").write_text("def price(x):\n    return x  # fmt\n"))
    send(res, "go")
    taken = res.runtime.launches[-1]
    assert "Add format_price()" in taken["message"]  # the approved plan, not just the words that asked for it
