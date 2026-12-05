"""Settings routing: catalog, inheritance, persistence, secrets, no silent fallback."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.models_catalog import models_for
from verdell.projects import AestheticDirection
from verdell.providers import discover_ollama_models
from verdell.routing import RouteResolver, RouteUnavailable
from verdell.secrets import SecretStore


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1")
    return VerdellApp(tmp_path / "verdell")


def _member(app, route_id=""):
    if not route_id:
        route_id = ""
    return app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route_id,
        identity={IdentityKind.PHILOSOPHY: "Shape first."},
        tool_policy=ToolPolicy("iris", frozenset({Capability.ARTIFACT_SUBMIT})),
    )


def test_provider_catalog_lists_curated_accounts(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    ids = [p["id"] for p in app.product_settings.list_providers()]
    assert "deepseek" in ids and "openai-codex" in ids and "claude-code" in ids
    assert "ollama" in ids and "anthropic" in ids
    labels = {p["id"]: p["label"] for p in app.product_settings.list_providers()}
    assert labels["openai-codex"] == "Codex"
    assert labels["claude-code"] == "Claude Code"
    assert labels["deepseek"] == "DeepSeek"
    assert labels["ollama"] == "Ollama"


def test_provider_status_distinguishes_missing_key_from_subscription(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    assert by_id["deepseek"]["credential_required"] is True
    assert by_id["deepseek"]["credential_present"] is False
    assert by_id["deepseek"]["auth_kind"] == "api_key"
    assert by_id["openai-codex"]["credential_required"] is False
    assert by_id["openai-codex"]["auth_kind"] == "subscription"
    assert by_id["ollama"]["auth_kind"] == "local"
    assert by_id["ollama"]["credential_required"] is False


def test_model_list_is_filtered_by_provider(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    deepseek = [m["id"] for m in app.product_settings.list_models("deepseek")]
    codex = [m["id"] for m in app.product_settings.list_models("openai-codex")]
    assert "deepseek-flash" in deepseek and "deepseek-chat" in deepseek
    assert "gpt-5.6-sol" in codex
    assert "gpt-5.4-mini" not in codex
    assert "deepseek-flash" not in codex
    assert models_for("deepseek") == ["deepseek-flash", "deepseek-chat", "deepseek-reasoner"]
    openai_api = [m["id"] for m in app.product_settings.list_models("openai-api")]
    assert "gpt-5.4-mini" in openai_api
    assert all(m.get("availability") == "unknown" for m in app.product_settings.list_models("openai-codex"))


def test_set_global_default_and_effective_route(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    saved = app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    assert saved["account"] == "deepseek" and saved["model"] == "deepseek-flash"
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    member = _member(app, route_id="")
    effective = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert effective["resolved"]["account"] == "deepseek"
    assert effective["resolved"]["model"] == "deepseek-flash"
    assert effective["resolved"]["origin"] == "global_default"
    resolved = app.route_resolver.resolve(member, project.id)
    assert resolved.route.provider == "deepseek" and resolved.route.model == "deepseek-flash"
    assert resolved.source == "global_default"
    assert "sk-test-not-real" not in str(resolved.snapshot())


def test_inheritance_and_override_removal(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-chat", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    member = _member(app, route_id="")
    app.product_settings.set_route("project", project.id, "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    project_eff = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert project_eff["resolved"]["origin"] == "project_default"
    assert project_eff["resolved"]["model"] == "deepseek-flash"
    app.product_settings.set_member_route(member.id, "deepseek", "deepseek-reasoner")
    member_eff = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert member_eff["resolved"]["origin"] == "agent"
    assert member_eff["resolved"]["model"] == "deepseek-reasoner"
    assert app.members.get(member.id).name == "Iris Vale"
    app.product_settings.set_member_route(member.id, "", "")
    inherited = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert inherited["resolved"]["origin"] == "project_default"
    assert inherited["resolved"]["model"] == "deepseek-flash"
    app.product_settings.clear_route("project", project.id, "")
    global_eff = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert global_eff["resolved"]["origin"] == "global_default"
    assert global_eff["resolved"]["model"] == "deepseek-chat"


def test_persistence_across_reopen(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "conversation", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    app.providers.update("deepseek", enabled=True, default_model="deepseek-flash")
    data_dir = app.data_dir
    reopened = VerdellApp(data_dir)
    routes = reopened.product_settings.list_routes()
    conv = next(r for r in routes if r["role"] == "conversation")
    assert conv["account"] == "deepseek" and conv["model"] == "deepseek-flash"
    assert reopened.providers.get("deepseek").default_model == "deepseek-flash"


def test_missing_credential_fails_loudly_without_fallback(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "ollama",
        "fallback_model": "qwen3.8:27b", "backend": "provider",
    })
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    member = _member(app, route_id="")
    with pytest.raises(RouteUnavailable) as exc:
        app.route_resolver.resolve(member, project.id)
    assert exc.value.category == "credential_missing"
    effective = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert effective["resolved"] is None
    assert effective["refusal"]["category"] == "credential_missing"
    assert effective["refusal"]["account"] == "deepseek"
    blob = str(effective)
    assert "sk-" not in blob
    # stored fallback is visible as configuration, never as the resolved route
    considered = effective["considered"]
    assert any(c.get("fallback") == "ollama" for c in considered)
    assert effective["resolved"] is None


def test_disabled_provider_is_not_silently_replaced(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    app.providers.update("deepseek", enabled=False)
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    member = _member(app, route_id="")
    with pytest.raises(RouteUnavailable, match="switched off"):
        app.route_resolver.resolve(member, project.id)
    view = {p["id"]: p for p in app.product_settings.list_providers()}["deepseek"]
    assert view["enabled"] is False


def test_secret_put_never_returns_or_stores_in_sqlite(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    secret = "sk-must-never-leak"
    result = app.product_settings.put_credential("deepseek", secret)
    assert result == {"id": "deepseek", "credential_present": True}
    assert secret not in str(result)
    listed = app.product_settings.list_providers()
    assert secret not in str(listed)
    db_blob = str(app.db.read("SELECT * FROM app_providers"))
    assert secret not in db_blob
    rows = app.db.read("SELECT * FROM route_routes")
    assert secret not in str(rows)
    store = SecretStore(path=tmp_path / "secrets.env")
    assert store.present("DEEPSEEK_API_KEY")
    app.product_settings.delete_credential("deepseek")
    assert {p["id"]: p for p in app.product_settings.list_providers()}["deepseek"]["credential_present"] is False


def test_local_discovery_is_skipped_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1")
    assert discover_ollama_models("http://127.0.0.1:11434/v1") is None
    app = _app(tmp_path, monkeypatch)
    models = app.product_settings.list_models("ollama")
    assert models == []  # catalog for ollama is empty; discovery disabled


def test_requested_vs_actual_on_effective_route(tmp_path, monkeypatch, world):
    world.app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    world.app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-chat", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    world.app.members.set_default_route(world.iris.id, "")
    seq = world.app.executions.open_segment(world.iris_exec.id, {"model": "deepseek-chat", "provider": "deepseek"})
    world.app.executions.set_segment_actual(world.iris_exec.id, seq, provider="deepseek", model="deepseek-flash")
    effective = world.app.product_settings.effective_route(
        "worker", agent_id=world.iris.id, project_id=world.project.id)
    assert effective["resolved"]["model"] == "deepseek-chat"
    assert effective["resolved"]["actual_model"] == "deepseek-flash"
    assert effective["resolved"]["requested_model"] == "deepseek-chat"
    world.app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-reasoner", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    switched = world.app.product_settings.effective_route(
        "worker", agent_id=world.iris.id, project_id=world.project.id)
    assert switched["resolved"]["model"] == "deepseek-reasoner"
    assert "actual_model" not in switched["resolved"]


def test_resolver_does_not_skip_an_unusable_written_layer(world):
    env = {"U_A": "http://a"}  # K_A missing
    resolver = RouteResolver(world.app.routes, environ=env)
    with pytest.raises(RouteUnavailable, match="K_A"):
        resolver.resolve(world.iris, world.project.id)
    world.app.routes.set_policy(scope="global", scope_id="", role="", account="deepseek",
                                model="deepseek-flash", route_id=world.route_b.id)
    # still must not fall through to a later policy; the member default is written and broken
    with pytest.raises(RouteUnavailable, match="K_A"):
        resolver.resolve(world.iris, world.project.id)


def _claude_env(monkeypatch, *, installed=True, token="oauth-token", sdk=True):
    import shutil
    from verdell.runtime.hermes_backend import HermesBackend
    real_which = shutil.which

    def fake_which(name, path=None):
        if name == "claude":
            return "/usr/bin/claude" if installed else None
        return real_which(name, path=path)

    monkeypatch.setattr("verdell.application.settings.shutil.which", fake_which)
    monkeypatch.setattr(HermesBackend, "_claude_token", staticmethod(lambda: token if token else ""))
    monkeypatch.setattr(HermesBackend, "anthropic_sdk_installed", staticmethod(lambda: sdk))


def test_claude_code_ready_when_cli_auth_and_sdk_are_present(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="oauth-token", sdk=True)
    app = _app(tmp_path, monkeypatch)
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    claude = by_id["claude-code"]
    anthropic = by_id["anthropic"]
    assert claude["auth_kind"] == "subscription"
    assert claude["credential_required"] is False
    assert claude["credential_present"] is True
    assert claude["adapter_available"] is True
    assert anthropic["auth_kind"] == "api_key"
    assert anthropic["credential_required"] is True
    assert anthropic["credential_present"] is False
    assert anthropic["adapter_available"] is True
    status = app.product_settings.get_settings()["readonly"]["claude_code"]
    assert status == {
        "installed": True, "authenticated": True, "subscription": "Claude",
        "ready": True, "reason": "",
    }


def test_claude_code_unavailable_when_sdk_missing(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="oauth-token", sdk=False)
    app = _app(tmp_path, monkeypatch)
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    assert by_id["claude-code"]["credential_present"] is True
    assert by_id["claude-code"]["adapter_available"] is False
    assert by_id["anthropic"]["credential_present"] is False
    assert by_id["anthropic"]["adapter_available"] is False
    status = app.product_settings.get_settings()["readonly"]["claude_code"]
    assert status["installed"] is True and status["authenticated"] is True
    assert status["ready"] is False
    assert "anthropic SDK" in status["reason"]


def test_claude_code_auth_missing(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="", sdk=True)
    app = _app(tmp_path, monkeypatch)
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    assert by_id["claude-code"]["credential_present"] is False
    assert by_id["claude-code"]["adapter_available"] is True
    status = app.product_settings.get_settings()["readonly"]["claude_code"]
    assert status["ready"] is False
    assert status["reason"] == "Sign-in required"


def test_claude_code_does_not_use_or_require_an_api_key(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="oauth-token", sdk=True)
    app = _app(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="does not use an API key"):
        app.product_settings.put_credential("claude-code", "sk-ant-api-should-be-refused")
    anthropic = {p["id"]: p for p in app.product_settings.list_providers()}["anthropic"]
    assert anthropic["credential_present"] is False
    assert not app.secrets.present("ANTHROPIC_API_KEY")


def test_claude_code_model_list_is_not_the_anthropic_api_list(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    claude = [m["id"] for m in app.product_settings.list_models("claude-code")]
    anthropic = [m["id"] for m in app.product_settings.list_models("anthropic")]
    assert claude == models_for("claude-code")
    assert "sonnet" in claude and "opus" in claude and "haiku" in claude
    assert "sonnet" not in anthropic
    assert "deepseek-flash" not in claude
    assert anthropic == ["claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5"]


def test_claude_code_route_resolves_without_anthropic_api_key(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="oauth-token", sdk=True)
    app = _app(tmp_path, monkeypatch)
    member = _member(app)
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    app.product_settings.set_member_route(member.id, "claude-code", "sonnet")
    member = app.members.get(member.id)
    assert member.name == "Iris Vale"
    resolved = app.route_resolver.resolve(member, project.id)
    assert resolved.account == "claude-code"
    assert resolved.route.model == "sonnet"
    assert resolved.route.provider == "anthropic"
    assert resolved.api_key == "oauth-token"
    assert "oauth-token" not in str(resolved.snapshot())
    assert not app.secrets.present("ANTHROPIC_API_KEY")


def test_claude_code_requested_vs_actual_on_effective_route(tmp_path, monkeypatch, world):
    _claude_env(monkeypatch, installed=True, token="oauth-token", sdk=True)
    world.app.product_settings.set_member_route(world.iris.id, "claude-code", "sonnet")
    assert world.app.members.get(world.iris.id).name == "Iris"
    seq = world.app.executions.open_segment(
        world.iris_exec.id, {"model": "sonnet", "provider": "anthropic", "account": "claude-code"})
    world.app.executions.set_segment_actual(
        world.iris_exec.id, seq, provider="anthropic", model="claude-sonnet-4-6")
    effective = world.app.product_settings.effective_route(
        "worker", agent_id=world.iris.id, project_id=world.project.id)
    assert effective["resolved"]["account"] == "claude-code"
    assert effective["resolved"]["model"] == "sonnet"
    assert effective["resolved"]["requested_model"] == "sonnet"
    assert effective["resolved"]["actual_model"] == "claude-sonnet-4-6"
    assert effective["resolved"]["actual_provider"] == "anthropic"


def test_claude_code_unusable_route_does_not_fall_through(tmp_path, monkeypatch):
    _claude_env(monkeypatch, installed=True, token="", sdk=True)
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    member = _member(app)
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    app.product_settings.set_member_route(member.id, "claude-code", "sonnet")
    member = app.members.get(member.id)
    with pytest.raises(RouteUnavailable) as exc:
        app.route_resolver.resolve(member, project.id)
    assert exc.value.category == "credential_missing"
    assert exc.value.account == "claude-code"
    effective = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert effective["resolved"] is None
    assert effective["refusal"]["account"] == "claude-code"
    assert "deepseek" not in (effective["refusal"].get("detail") or "").lower()


CODEX_CACHE = [
    {"slug": "gpt-5.6-sol", "display_name": "GPT-5.6-Sol", "visibility": "list", "priority": 1},
    {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list", "priority": 1},
    {"slug": "gpt-5.6-luna", "display_name": "GPT-5.6-Luna", "visibility": "list", "priority": 8},
    {"slug": "gpt-5.5", "display_name": "GPT-5.5", "visibility": "list", "priority": 12},
    {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide", "priority": 3},
]


def _codex_env(monkeypatch, tmp_path, *, installed=True, token="oauth-token", models=CODEX_CACHE):
    import json
    import shutil
    from verdell.runtime.hermes_backend import HermesBackend
    real_which = shutil.which

    def fake_which(name, path=None):
        if name == "codex":
            return "/usr/bin/codex" if installed else None
        return real_which(name, path=path)

    monkeypatch.setattr("verdell.application.settings.shutil.which", fake_which)
    monkeypatch.setattr(HermesBackend, "_codex_token", staticmethod(lambda: token if token else ""))
    home = tmp_path / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "models_cache.json").write_text(json.dumps({
        "fetched_at": "2026-09-14T00:00:00Z", "client_version": "0.154.0", "models": models,
    }))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")


def test_codex_is_distinct_from_openai_api(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _codex_env(monkeypatch, tmp_path)
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    codex = by_id["openai-codex"]
    openai = by_id["openai-api"]
    assert codex["label"] == "Codex"
    assert codex["auth_kind"] == "subscription"
    assert codex["credential_required"] is False
    assert openai["auth_kind"] == "api_key"
    assert openai["credential_required"] is True
    assert openai["credential_present"] is False
    with pytest.raises(ValueError, match="does not use an API key"):
        app.product_settings.put_credential("openai-codex", "sk-openai-should-be-refused")
    assert not app.secrets.present("OPENAI_API_KEY")


def test_codex_authenticated_status_and_available_models(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _codex_env(monkeypatch, tmp_path, token="oauth-token")
    by_id = {p["id"]: p for p in app.product_settings.list_providers()}
    assert by_id["openai-codex"]["credential_present"] is True
    status = app.product_settings.get_settings()["readonly"]["codex"]
    assert status["installed"] is True
    assert status["authenticated"] is True
    assert status["subscription"] == "ChatGPT"
    assert status["ready"] is True
    assert status["discovery"] == "codex_cli_cache"
    assert "gpt-5.6-luna" in status["models"]
    assert "gpt-5.4-mini" not in status["models"]
    listed = app.product_settings.list_models("openai-codex")
    by_model = {row["id"]: row for row in listed}
    assert by_model["gpt-5.6-luna"]["availability"] == "available"
    assert "gpt-5.4-mini" not in by_model
    assert "gpt-4o" not in by_model
    openai_api = [m["id"] for m in app.product_settings.list_models("openai-api")]
    assert "gpt-5.4-mini" in openai_api


def test_codex_unknown_availability_when_cache_is_absent(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _codex_env(monkeypatch, tmp_path)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "no-codex-cache"))
    listed = app.product_settings.list_models("openai-codex")
    assert listed
    assert all(row["availability"] == "unknown" for row in listed)
    assert "gpt-5.4-mini" not in [row["id"] for row in listed]
    status = app.product_settings.get_settings()["readonly"]["codex"]
    assert status["models"] == []
    assert status["discovery"] == "none"


def test_unavailable_codex_model_cannot_be_saved_and_is_not_substituted(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _codex_env(monkeypatch, tmp_path)
    member = _member(app)
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    with pytest.raises(RouteUnavailable) as exc:
        app.product_settings.set_member_route(member.id, "openai-codex", "gpt-5.4-mini")
    assert exc.value.category == "model_unavailable"
    assert "gpt-5.4-mini" in str(exc.value)
    after = app.members.get(member.id)
    assert after.name == "Iris Vale"
    assert after.default_route_id == ""
    saved = app.product_settings.set_member_route(member.id, "openai-codex", "gpt-5.6-luna")
    assert saved["name"] == "Iris Vale"
    assert saved["model"] == "gpt-5.6-luna"
    assert saved["provider"]["id"] == "openai-codex"
    member = app.members.get(member.id)
    resolved = app.route_resolver.resolve(member, project.id)
    assert resolved.account == "openai-codex"
    assert resolved.route.model == "gpt-5.6-luna"
    assert resolved.route.provider == "openai-codex"
    assert resolved.route.api_mode == "codex_responses"
    assert not app.secrets.present("OPENAI_API_KEY")
    with pytest.raises(RouteUnavailable) as stale:
        app.product_settings.set_route("global", "", "", {
            "account": "openai-codex", "model": "gpt-5.4-mini",
            "fallback_account": "deepseek", "fallback_model": "deepseek-flash", "backend": "provider",
        })
    assert stale.value.category == "model_unavailable"
    assert app.product_settings.list_routes() == []


def test_stale_unavailable_codex_route_fails_by_name_without_fallback(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    _codex_env(monkeypatch, tmp_path)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "", {
        "account": "deepseek", "model": "deepseek-flash", "fallback_account": "",
        "fallback_model": "", "backend": "provider",
    })
    member = _member(app)
    project = app.projects.create(title="P", brief="b", direction=AestheticDirection("d", ("#000",), ()))
    # Bypass Settings so a previously saved unavailable id can exist on the row.
    rec = app.providers.get("openai-codex")
    route = app.routes.upsert_labeled(
        label=f"set:member:{member.id}", provider=rec.hermes_provider, model="gpt-5.4-mini",
        api_mode=rec.api_mode, credential_env=rec.credential_env, account=rec.id,
        base_url=rec.base_url, base_url_env=rec.base_url_env,
    )
    app.members.set_default_route(member.id, route.id)
    member = app.members.get(member.id)
    assert member.name == "Iris Vale"
    with pytest.raises(RouteUnavailable) as exc:
        app.route_resolver.resolve(member, project.id)
    assert exc.value.category == "model_unavailable"
    assert "gpt-5.4-mini" in exc.value.reason
    effective = app.product_settings.effective_route("worker", agent_id=member.id, project_id=project.id)
    assert effective["resolved"] is None
    assert effective["refusal"]["category"] == "model_unavailable"
    assert effective["refusal"]["account"] == "openai-codex"
    assert "deepseek" not in (effective["refusal"].get("detail") or "").lower()
    assert "gpt-5.6-luna" not in (effective["refusal"].get("detail") or "")


def test_codex_requested_vs_actual_and_identity_are_unchanged(tmp_path, monkeypatch, world):
    _codex_env(monkeypatch, world.app.data_dir.parent, token="oauth-token")
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")
    before = world.app.members.get(world.iris.id)
    world.app.product_settings.set_member_route(world.iris.id, "openai-codex", "gpt-5.6-luna")
    after = world.app.members.get(world.iris.id)
    assert after.name == before.name == "Iris"
    assert after.role == before.role
    assert after.identity == before.identity
    seq = world.app.executions.open_segment(
        world.iris_exec.id, {"model": "gpt-5.6-luna", "provider": "openai-codex", "account": "openai-codex"})
    world.app.executions.set_segment_actual(
        world.iris_exec.id, seq, provider="openai-codex", model="gpt-5.6-luna")
    effective = world.app.product_settings.effective_route(
        "worker", agent_id=world.iris.id, project_id=world.project.id)
    assert effective["resolved"]["account"] == "openai-codex"
    assert effective["resolved"]["model"] == "gpt-5.6-luna"
    assert effective["resolved"]["requested_model"] == "gpt-5.6-luna"
    assert effective["resolved"]["actual_model"] == "gpt-5.6-luna"
    assert effective["resolved"]["actual_provider"] == "openai-codex"
