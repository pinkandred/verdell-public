"""Verdell is a conversational identity, not a Collective member, and does not require a project."""

from __future__ import annotations

import pytest

from verdell.app import VerdellApp
from verdell.identity import VERDELL_ID, VERDELL_NAME, verdell_system_prompt
from verdell.projects import AestheticDirection
from verdell.routing import RouteUnavailable


def _app(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1")
    return VerdellApp(tmp_path / "verdell")


def test_verdell_is_not_a_collective_member(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    assert all(m.id != VERDELL_ID and m.name != VERDELL_NAME for m in app.members.list())
    with pytest.raises(LookupError):
        app.members.get(VERDELL_ID)


def test_verdell_prompt_is_not_iris_and_does_not_require_a_project():
    prompt = verdell_system_prompt()
    assert "You are Verdell" in prompt
    assert "You are Iris" not in prompt
    assert "never permission to speak" in prompt
    project_prompt = verdell_system_prompt(
        type("P", (), {"title": "Saltmarsh", "brief": "a tidal mystery",
                       "direction": AestheticDirection("strange", ("#24151c",), ("cute",))})()
    )
    assert "Saltmarsh" in project_prompt
    assert "a tidal mystery" in project_prompt
    assert "You are Verdell" in project_prompt
    assert "You are Iris" not in project_prompt
    assert "Current objective:" not in project_prompt


def test_conversation_role_resolves_without_a_member_or_project(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    app.product_settings.set_route("global", "", "conversation", {
        "account": "deepseek", "model": "deepseek-flash", "backend": "provider",
    })
    resolved = app.route_resolver.resolve(None, "", role="conversation")
    assert resolved.route.provider == "deepseek"
    assert resolved.route.model == "deepseek-flash"
    assert resolved.source == "global_role"
    effective = app.product_settings.effective_route("conversation")
    assert effective["resolved"]["account"] == "deepseek"
    assert effective["resolved"]["model"] == "deepseek-flash"
    assert effective["resolved"]["origin"] == "global_role"
    assert effective["refusal"] is None


def test_conversation_role_does_not_silently_use_a_member_route(world):
    world.app.secrets.put("DEEPSEEK_API_KEY", "sk-test-not-real")
    world.app.product_settings.set_route("global", "", "conversation", {
        "account": "deepseek", "model": "deepseek-flash", "backend": "provider",
    })
    # Iris still has her own default route (custom/m-a). Verdell conversation must not pick it up.
    effective = world.app.product_settings.effective_route("conversation", project_id=world.project.id)
    assert effective["resolved"]["model"] == "deepseek-flash"
    assert effective["resolved"]["origin"] == "global_role"
    considered = [layer["origin"] for layer in effective["considered"]]
    assert "agent" not in considered
    member_layers = world.app.route_resolver.inspect(world.iris, world.project.id, role="conversation")
    assert any(layer.origin == "member-default" for layer in member_layers)


def test_missing_conversation_route_is_a_named_refusal_not_a_fallback(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch)
    with pytest.raises(RouteUnavailable) as exc:
        app.route_resolver.resolve(None, "", role="conversation")
    assert exc.value.category == "no_route"
    effective = app.product_settings.effective_route("conversation")
    assert effective["resolved"] is None
    assert effective["refusal"]["category"] == "no_route"
    assert effective["refusal"]["needs_user"] is True
