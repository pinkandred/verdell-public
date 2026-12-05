"""HTTP settings/routing surface. Secrets never appear in responses."""

from __future__ import annotations

from fastapi.testclient import TestClient

from verdell.app import VerdellApp
from verdell.application.http import build_app
from verdell.collective import Capability, IdentityKind, ToolPolicy
from verdell.projects import AestheticDirection


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1")
    app = VerdellApp(tmp_path / "verdell")
    route = app.routes.create(label="r-a", provider="custom", model="m-a",
                              base_url_env="U_A", credential_env="K_A")
    app.members.create(
        name="Iris Vale", role="concept artist", default_route_id=route.id,
        identity={IdentityKind.PHILOSOPHY: "Shape first."},
        tool_policy=ToolPolicy("iris", frozenset({Capability.ARTIFACT_SUBMIT})),
    )
    app.projects.create(title="Saltmarsh", brief="brief",
                        direction=AestheticDirection("d", ("#24151c",), ()))
    return TestClient(build_app(app.product)), app


def test_providers_and_models_and_secret_redaction(tmp_path, monkeypatch):
    client, _app = _client(tmp_path, monkeypatch)
    secret = "sk-must-never-appear"
    listed = client.get("/v1/providers").json()["providers"]
    ids = [p["id"] for p in listed]
    assert "deepseek" in ids and "openai-codex" in ids
    put = client.put("/v1/providers/deepseek/credential", json={"secret": secret})
    assert put.status_code == 200
    assert put.json()["credential_present"] is True
    assert secret not in put.text
    again = client.get("/v1/providers")
    assert secret not in again.text
    assert again.json()["providers"]
    deepseek = next(p for p in again.json()["providers"] if p["id"] == "deepseek")
    assert deepseek["credential_present"] is True
    models = client.get("/v1/providers/deepseek/models").json()["models"]
    assert any(m["id"] == "deepseek-flash" for m in models)
    assert secret not in client.get("/v1/providers/deepseek/models").text


def test_put_and_get_routing_configuration(tmp_path, monkeypatch):
    client, app = _client(tmp_path, monkeypatch)
    client.put("/v1/providers/deepseek/credential", json={"secret": "sk-test-not-real"})
    saved = client.put("/v1/providers/routes/global/-/-", json={
        "account": "deepseek", "model": "deepseek-flash",
        "fallback_account": "", "fallback_model": "", "backend": "provider",
    })
    assert saved.status_code == 200
    assert saved.json()["account"] == "deepseek"
    configured = client.get("/v1/providers/routes/configured").json()["routes"]
    assert any(r["account"] == "deepseek" and r["model"] == "deepseek-flash" for r in configured)
    member = app.members.list()[0]
    project = app.projects.list()[0]
    app.members.set_default_route(member.id, "")
    effective = client.get(
        f"/v1/providers/routes/effective/worker?agent_id={member.id}&project_id={project.id}"
    ).json()
    assert effective["resolved"]["account"] == "deepseek"
    assert effective["resolved"]["model"] == "deepseek-flash"
    assert effective["resolved"]["origin"] == "global_default"
    cleared = client.delete("/v1/providers/routes/global/-/-")
    assert cleared.status_code == 200
    after = client.get(
        f"/v1/providers/routes/effective/worker?agent_id={member.id}&project_id={project.id}"
    ).json()
    assert after["resolved"] is None
    assert after["refusal"]["category"] == "no_route"


def test_disabled_provider_conflict_is_named(tmp_path, monkeypatch):
    client, _app = _client(tmp_path, monkeypatch)
    client.put("/v1/providers/deepseek/credential", json={"secret": "sk-test-not-real"})
    client.patch("/v1/providers/deepseek", json={"enabled": False})
    response = client.put("/v1/providers/routes/global/-/-", json={
        "account": "deepseek", "model": "deepseek-flash",
        "fallback_account": "", "fallback_model": "", "backend": "provider",
    })
    assert response.status_code == 409
    assert "switched off" in response.text.lower() or "DeepSeek" in response.text


def test_autonomy_and_settings_persist(tmp_path, monkeypatch):
    client, _app = _client(tmp_path, monkeypatch)
    put = client.put("/v1/autonomy", json={"profile": "high", "custom": {"autoSwitchModels": False}})
    assert put.status_code == 200
    assert put.json()["autonomy"]["profile"] == "high"
    got = client.get("/v1/autonomy").json()["autonomy"]
    assert got["profile"] == "high"
    patched = client.patch("/v1/settings", json={"orchestration": {"executive_backend": "codex"}})
    assert patched.status_code == 200
    assert patched.json()["restart_required"] == []
    settings = client.get("/v1/settings").json()
    assert settings["orchestration"]["executive_backend"] == "codex"
    assert "readonly" in settings
    assert "codex" in settings["readonly"]


def test_claude_code_and_anthropic_stay_distinct_on_the_http_surface(tmp_path, monkeypatch):
    from verdell.runtime.hermes_backend import HermesBackend
    monkeypatch.setattr("verdell.application.settings.shutil.which",
                        lambda name, path=None: "/usr/bin/claude" if name == "claude" else None)
    monkeypatch.setattr(HermesBackend, "_claude_token", staticmethod(lambda: "oauth-token"))
    monkeypatch.setattr(HermesBackend, "anthropic_sdk_installed", staticmethod(lambda: True))
    client, app = _client(tmp_path, monkeypatch)
    providers = {p["id"]: p for p in client.get("/v1/providers").json()["providers"]}
    assert providers["claude-code"]["credential_required"] is False
    assert providers["claude-code"]["credential_present"] is True
    assert providers["claude-code"]["adapter_available"] is True
    assert providers["anthropic"]["credential_required"] is True
    assert providers["anthropic"]["credential_present"] is False
    assert providers["anthropic"]["adapter_available"] is True
    settings = client.get("/v1/settings").json()
    claude = settings["readonly"]["claude_code"]
    assert claude["ready"] is True and claude["authenticated"] is True
    models = [m["id"] for m in client.get("/v1/providers/claude-code/models").json()["models"]]
    assert "sonnet" in models and "deepseek-flash" not in models
    refused = client.put("/v1/providers/claude-code/credential", json={"secret": "sk-ant-api-nope"})
    assert refused.status_code in (400, 409, 422)
    member = app.members.list()[0]
    patched = client.patch(f"/v1/agents/{member.id}", json={"provider_account": "claude-code", "model": "sonnet"})
    assert patched.status_code == 200
    body = patched.json()["agent"]
    assert body["name"] == "Iris Vale"
    assert body["model"] == "sonnet"
    assert body["provider"]["id"] == "claude-code"
    after = app.members.get(member.id)
    assert after.name == "Iris Vale" and after.role == "concept artist"


def test_agent_patch_changes_route_not_identity(tmp_path, monkeypatch):
    client, app = _client(tmp_path, monkeypatch)
    client.put("/v1/providers/deepseek/credential", json={"secret": "sk-test-not-real"})
    member = app.members.list()[0]
    before = app.members.get(member.id)
    patched = client.patch(f"/v1/agents/{member.id}", json={"provider_account": "deepseek", "model": "deepseek-flash"})
    assert patched.status_code == 200
    body = patched.json()["agent"]
    assert body["name"] == "Iris Vale"
    assert body["model"] == "deepseek-flash"
    assert body["provider"]["id"] == "deepseek"
    after = app.members.get(member.id)
    assert after.name == before.name and after.role == before.role
    assert after.identity == before.identity
    inherited = client.patch(f"/v1/agents/{member.id}", json={"provider_account": "", "model": ""})
    assert inherited.json()["agent"]["provider"] is None


def _codex_http_env(monkeypatch, tmp_path):
    import json
    from verdell.runtime.hermes_backend import HermesBackend
    monkeypatch.setattr("verdell.application.settings.shutil.which",
                        lambda name, path=None: "/usr/bin/codex" if name == "codex" else None)
    monkeypatch.setattr(HermesBackend, "_codex_token", staticmethod(lambda: "oauth-token"))
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    (home / "models_cache.json").write_text(json.dumps({
        "fetched_at": "2026-09-14T00:00:00Z",
        "client_version": "0.154.0",
        "models": [
            {"slug": "gpt-5.6-luna", "display_name": "GPT-5.6-Luna", "visibility": "list", "priority": 8},
            {"slug": "gpt-5.6-sol", "display_name": "GPT-5.6-Sol", "visibility": "list", "priority": 1},
        ],
    }))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")


def test_codex_http_surface_does_not_offer_gpt_54_mini_as_available(tmp_path, monkeypatch):
    client, app = _client(tmp_path, monkeypatch)
    _codex_http_env(monkeypatch, tmp_path)
    providers = {p["id"]: p for p in client.get("/v1/providers").json()["providers"]}
    assert providers["openai-codex"]["credential_required"] is False
    assert providers["openai-codex"]["credential_present"] is True
    assert providers["openai-api"]["credential_required"] is True
    settings = client.get("/v1/settings").json()
    codex = settings["readonly"]["codex"]
    assert codex["authenticated"] is True
    assert "gpt-5.6-luna" in codex["models"]
    assert "gpt-5.4-mini" not in codex["models"]
    models = client.get("/v1/providers/openai-codex/models").json()["models"]
    by_id = {m["id"]: m for m in models}
    assert by_id["gpt-5.6-luna"]["availability"] == "available"
    assert "gpt-5.4-mini" not in by_id
    openai_api = [m["id"] for m in client.get("/v1/providers/openai-api/models").json()["models"]]
    assert "gpt-5.4-mini" in openai_api
    refused = client.put("/v1/providers/openai-codex/credential", json={"secret": "sk-openai-nope"})
    assert refused.status_code in (400, 409, 422)
    member = app.members.list()[0]
    blocked = client.patch(
        f"/v1/agents/{member.id}", json={"provider_account": "openai-codex", "model": "gpt-5.4-mini"})
    assert blocked.status_code == 409
    assert "gpt-5.4-mini" in blocked.text
    after_block = app.members.get(member.id)
    assert after_block.name == "Iris Vale"
    patched = client.patch(
        f"/v1/agents/{member.id}", json={"provider_account": "openai-codex", "model": "gpt-5.6-luna"})
    assert patched.status_code == 200
    body = patched.json()["agent"]
    assert body["name"] == "Iris Vale"
    assert body["model"] == "gpt-5.6-luna"
    assert body["provider"]["id"] == "openai-codex"
    after = app.members.get(member.id)
    assert after.name == "Iris Vale" and after.role == "concept artist"
