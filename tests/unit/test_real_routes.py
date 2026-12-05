"""Named-provider route wiring: identity stays a member; provider/model is routing; no silent fallback."""

from __future__ import annotations

import pytest

from verdell.runtime.hermes_backend import HermesBackend
from verdell.runtime.spec import ExecutionSpec
from verdell.routing import ResolvedRoute, RouteResolver, RouteUnavailable


def _named(world, *, label="live-a", provider="deepseek", model="deepseek-chat", credential_env="DEEPSEEK_API_KEY"):
    return world.app.routes.create(label=label, provider=provider, model=model, credential_env=credential_env)


def test_named_provider_route_parses_without_base_url_env(world):
    route = _named(world)
    assert route.base_url_env == "" and route.credential_env == "DEEPSEEK_API_KEY"
    assert route.provider == "deepseek" and route.model == "deepseek-chat"


def test_named_route_resolution_preserves_member_identity(world):
    iris_route = _named(world, label="live-iris", model="deepseek-chat")
    milo_route = _named(world, label="live-milo", model="deepseek-reasoner")
    env = {"DEEPSEEK_API_KEY": "secret-key-value"}
    catalog = {"deepseek": "https://api.deepseek.com/v1"}
    resolver = RouteResolver(world.app.routes, runtime_base_url=lambda r: catalog[r.provider], environ=env)
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=iris_route.id)
    resolved = resolver.resolve(world.iris, world.project.id)
    assert world.iris.name == "Iris" and world.iris.role == "concept artist"
    assert resolved.route.model == "deepseek-chat" and resolved.route.provider == "deepseek"
    assert resolved.source == "project-assignment"
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=milo_route.id)
    switched = resolver.resolve(world.iris, world.project.id)
    assert switched.route.model == "deepseek-reasoner"
    assert world.app.members.get(world.iris.id).name == "Iris"
    assert "secret-key-value" not in str(switched.snapshot())


def test_claude_code_alias_is_resolved_for_the_adapter_without_rewriting_the_route(world):
    from verdell.models_catalog import resolve_model
    route = world.app.routes.create(
        label="live-claude", provider="anthropic", model="sonnet",
        api_mode="anthropic_messages", account="claude-code",
        base_url="https://api.anthropic.com",
    )
    resolved = ResolvedRoute(route=route, base_url="https://api.anthropic.com", api_key="oauth-token",
                             source="member-default", account="claude-code", backend="claude-code")
    spec = ExecutionSpec(execution_id="exe_x", session_id="vss_x", segment_seq=1, project_id=world.project.id,
                         member_id=world.iris.id, route=resolved, system_prompt="You are Iris", message="pong",
                         tool_policy=world.iris.tool_policy, workspace=world.project.workspace)
    kwargs = HermesBackend.agent_kwargs(spec)
    assert kwargs["provider"] == "anthropic"
    assert kwargs["model"] == resolve_model("claude-code", "sonnet") == "claude-sonnet-4-6"
    assert kwargs["api_mode"] == "anthropic_messages"
    assert kwargs["fallback_model"] is None
    assert route.model == "sonnet"
    assert world.iris.name == "Iris"


def test_codex_kwargs_do_not_require_or_use_the_openai_api_key(world):
    route = world.app.routes.create(
        label="live-codex", provider="openai-codex", model="gpt-5.6-luna",
        api_mode="codex_responses", account="openai-codex",
        base_url="https://chatgpt.com/backend-api/codex",
    )
    resolved = ResolvedRoute(route=route, base_url="https://chatgpt.com/backend-api/codex",
                             api_key="codex-oauth-token", source="member-default",
                             account="openai-codex", backend="codex")
    spec = ExecutionSpec(execution_id="exe_x", session_id="vss_x", segment_seq=1, project_id=world.project.id,
                         member_id=world.iris.id, route=resolved, system_prompt="You are Iris", message="pong",
                         tool_policy=world.iris.tool_policy, workspace=world.project.workspace)
    kwargs = HermesBackend.agent_kwargs(spec)
    assert kwargs["provider"] == "openai-codex"
    assert kwargs["model"] == "gpt-5.6-luna"
    assert kwargs["api_mode"] == "codex_responses"
    assert kwargs["base_url"] == "https://chatgpt.com/backend-api/codex"
    assert kwargs["api_key"] == "codex-oauth-token"
    assert kwargs["fallback_model"] is None
    assert route.model == "gpt-5.6-luna"
    assert world.iris.name == "Iris"


def test_anthropic_api_kwargs_do_not_use_claude_code_aliases(world):
    route = world.app.routes.create(
        label="live-anthropic", provider="anthropic", model="claude-sonnet-4-6",
        api_mode="anthropic_messages", account="anthropic", credential_env="ANTHROPIC_API_KEY",
        base_url="https://api.anthropic.com",
    )
    resolved = ResolvedRoute(route=route, base_url="https://api.anthropic.com", api_key="sk-ant-api-test",
                             source="member-default", account="anthropic")
    spec = ExecutionSpec(execution_id="exe_x", session_id="vss_x", segment_seq=1, project_id=world.project.id,
                         member_id=world.iris.id, route=resolved, system_prompt="You are Iris", message="pong",
                         tool_policy=world.iris.tool_policy, workspace=world.project.workspace)
    kwargs = HermesBackend.agent_kwargs(spec)
    assert kwargs["model"] == "claude-sonnet-4-6"
    assert kwargs["provider"] == "anthropic"


def test_requested_provider_and_model_are_passed_through_adapter_kwargs(world):
    route = _named(world)
    resolved = ResolvedRoute(route=route, base_url="https://api.deepseek.com/v1", api_key="secret-key-value",
                             source="member-default")
    spec = ExecutionSpec(execution_id="exe_x", session_id="vss_x", segment_seq=1, project_id=world.project.id,
                         member_id=world.iris.id, route=resolved, system_prompt="You are Iris", message="draw",
                         tool_policy=world.iris.tool_policy, workspace=world.project.workspace)
    kwargs = HermesBackend.agent_kwargs(spec)
    assert kwargs["provider"] == "deepseek" and kwargs["model"] == "deepseek-chat"
    assert kwargs["base_url"] == "https://api.deepseek.com/v1"
    assert kwargs["api_key"] == "secret-key-value"
    assert kwargs["fallback_model"] is None
    assert "secret-key-value" not in str(resolved.snapshot())


def test_missing_credential_fails_loudly_by_env_name(world):
    route = _named(world)
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=route.id)
    resolver = RouteResolver(world.app.routes, runtime_base_url=lambda r: "https://api.deepseek.com/v1", environ={})
    with pytest.raises(RouteUnavailable, match="DEEPSEEK_API_KEY") as exc:
        resolver.resolve(world.iris, world.project.id)
    assert exc.value.route_id == route.id


def test_unknown_provider_fails_loudly_by_name(world):
    route = _named(world, provider="not-a-real-provider")
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=route.id)
    resolver = RouteResolver(
        world.app.routes,
        runtime_supports=lambda r: f"unknown provider {r.provider!r}",
        runtime_base_url=lambda r: "https://example.invalid",
        environ={"DEEPSEEK_API_KEY": "k"},
    )
    with pytest.raises(RouteUnavailable, match="unknown provider 'not-a-real-provider'") as exc:
        resolver.resolve(world.iris, world.project.id)
    assert exc.value.route_id == route.id


def test_custom_route_without_base_url_env_is_refused(world):
    route = world.app.routes.create(label="broken-custom", provider="custom", model="whatever",
                                    credential_env="DEEPSEEK_API_KEY")
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=route.id)
    resolver = RouteResolver(world.app.routes, environ={"DEEPSEEK_API_KEY": "k"})
    with pytest.raises(RouteUnavailable, match="custom/local routes require base_url_env"):
        resolver.resolve(world.iris, world.project.id)


def test_no_silent_fallback_to_another_route(world):
    live = _named(world)
    world.app.routes.assign(project_id=world.project.id, member_id=world.iris.id, route_id=live.id)
    # live route has no credential; resolver must not fall back to r-a even though r-a is configured
    resolver = RouteResolver(world.app.routes, runtime_base_url=lambda r: "https://api.deepseek.com/v1",
                             environ={"U_A": "http://a", "K_A": "ka"})
    with pytest.raises(RouteUnavailable, match="DEEPSEEK_API_KEY"):
        resolver.resolve(world.iris, world.project.id)
    still = RouteResolver(world.app.routes, environ={"U_A": "http://a", "K_A": "ka"}).resolve(
        world.iris, world.project.id, override_route_id=world.route.id)
    assert still.route.id == world.route.id and still.route.model == "m-a"


def test_route_snapshot_is_secret_free_and_persisted_on_the_row(world):
    route = _named(world)
    env = {"DEEPSEEK_API_KEY": "secret-key-value"}
    resolved = RouteResolver(world.app.routes, runtime_base_url=lambda r: "https://api.deepseek.com/v1",
                             environ=env).resolve(world.iris, world.project.id, override_route_id=route.id)
    snap = resolved.snapshot()
    assert snap["provider"] == "deepseek" and snap["model"] == "deepseek-chat"
    assert snap["route_id"] == route.id and snap["base_url"] == "https://api.deepseek.com/v1"
    blob = str(snap) + str(world.app.db.read("SELECT * FROM route_routes WHERE id = ?", (route.id,)))
    assert "secret-key-value" not in blob
    row = world.app.db.read_one("SELECT * FROM route_routes WHERE id = ?", (route.id,))
    assert row["credential_env"] == "DEEPSEEK_API_KEY" and "secret" not in row["credential_env"]


def test_large_tool_args_stay_parseable_so_later_submit_can_run(world):
    world.app.executions.record_tool_event(world.iris_exec.id, 1, "start", "w1", "write_file",
                                           {"path": "lantern_moth_concept.svg", "content": "<svg>" + ("A" * 8000)})
    events = world.app.executions.tool_events(world.iris_exec.id)
    assert events[-1]["args"]["path"] == "lantern_moth_concept.svg"
    assert "chars>" in events[-1]["args"]["content"]
    world.app.db.transaction  # already committed
    with world.app.db.transaction() as conn:
        conn.execute("INSERT INTO exec_tool_events(execution_id, segment_seq, phase, tool_call_id, executed_tool,"
                     " args_json, at) VALUES (?, 1, 'start', 'bad', 'write_file', ?, 0)",
                     (world.iris_exec.id, '{"path": "x.svg", "content": "unterminated'))
    parsed = world.app.executions.tool_events(world.iris_exec.id)
    assert parsed[-1]["args"] == {}


def test_live_route_spec_defaults_and_env_overrides(tmp_path):
    from verdell.proof import lantern_moth as lm
    spec = lm.live_route_spec("iris", environ={})
    assert spec["provider"] == "deepseek" and spec["model"] == "deepseek-flash"
    assert spec["credential_env"] == "DEEPSEEK_API_KEY" and spec["base_url_env"] == ""
    overridden = lm.live_route_spec("milo", environ={"VERDELL_LIVE_MILO_MODEL": "deepseek-reasoner",
                                                     "VERDELL_LIVE_MILO_PROVIDER": "deepseek"})
    assert overridden["model"] == "deepseek-reasoner"
    secrets = tmp_path / "secrets.env"
    secrets.write_text("DEEPSEEK_API_KEY=from-file\n# comment\nexport OTHER_KEY=also\n")
    env = {"VERDELL_SECRETS_FILE": str(secrets), "OTHER_KEY": "already-set"}
    loaded = lm.load_live_credentials(env)
    assert loaded == ["DEEPSEEK_API_KEY"]  # OTHER_KEY already present, not overwritten
    assert env["DEEPSEEK_API_KEY"] == "from-file" and env["OTHER_KEY"] == "already-set"
