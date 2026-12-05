"""The exact Hermes seams the Verdell adapter calls. A failure here names the seam that moved."""

from __future__ import annotations

import importlib.metadata
import inspect
import re
from pathlib import Path

import yaml

from verdell.runtime import hermes_backend

from .conftest import HERMES_HOME, VERDELL_SETTINGS

ROOT = Path(__file__).resolve().parents[2]


def _params(fn) -> set[str]:
    return set(inspect.signature(fn).parameters)


def test_installed_hermes_matches_the_verdell_pin():
    pin = re.search(r'"hermes-agent==([^"]+)"', (ROOT / "pyproject.toml").read_text()).group(1)
    assert importlib.metadata.version("hermes-agent") == pin


def test_installed_hermes_checkout_is_at_the_pinned_commit():
    """Upstream stamps its package version as 0.0.0, so the commit is the real pin. Source of truth: the
    "Upstream commit" row of docs/HERMES_COMPATIBILITY.md."""
    import subprocess
    expected = re.search(r"\| Upstream commit \| `([0-9a-f]{12,40})`", (ROOT / "docs/HERMES_COMPATIBILITY.md").read_text()).group(1)
    import importlib.util
    checkout = str(Path(importlib.util.find_spec("run_agent").origin).parent)
    found = subprocess.run(["git", "-C", checkout, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert found == expected, f"imported Hermes checkout {checkout} is at commit {found}, expected {expected} (docs/HERMES_COMPATIBILITY.md)"


def test_aiagent_constructor_and_control_surface():
    from run_agent import AIAgent
    used = {"base_url", "api_key", "provider", "api_mode", "model", "enabled_toolsets", "max_iterations", "quiet_mode",
            "ephemeral_system_prompt", "skip_context_files", "skip_memory", "skip_background_review",
            "save_trajectories", "session_db", "session_id", "tool_start_callback", "tool_complete_callback"}
    assert used <= _params(AIAgent.__init__)
    assert {"user_message", "conversation_history", "task_id"} <= _params(AIAgent.run_conversation)
    for method in ("steer", "hard_interrupt", "close"):
        assert callable(getattr(AIAgent, method))
    assert {"tool_reason"} <= _params(AIAgent.hard_interrupt)


def test_toolset_session_env_and_registry_seams():
    import toolsets
    from hermes_state import SessionDB
    from tools.registry import registry
    from tools.terminal_tool import clear_task_env_overrides, register_task_env_overrides
    assert {"name", "description", "tools"} <= _params(toolsets.create_custom_toolset)
    assert callable(toolsets.get_toolset)
    assert {"task_id", "overrides"} <= _params(register_task_env_overrides)
    assert {"task_id"} <= _params(clear_task_env_overrides)
    assert {"db_path"} <= _params(SessionDB.__init__)
    for method in ("get_messages", "get_messages_as_conversation", "get_session"):
        assert callable(getattr(SessionDB, method))
    assert callable(registry.get_entry)


def test_plugin_context_seams():
    from hermes_cli.plugins import PluginContext
    assert {"name", "toolset", "schema", "handler", "description", "emoji"} <= _params(PluginContext.register_tool)
    assert {"hook_name", "callback"} <= _params(PluginContext.register_hook)


def test_compat_config_carries_verdell_managed_settings():
    managed = yaml.safe_load(hermes_backend._CONFIG.format(plugin="x"))
    compat = yaml.safe_load(VERDELL_SETTINGS)
    assert managed["plugins"]["hook_callback_timeout"] == compat["plugins"]["hook_callback_timeout"] == 0
    assert managed["tools"] == compat["tools"]
    assert managed["security"] == compat["security"]


def test_probe_plugin_loaded_through_real_discovery():
    from tools.registry import registry
    assert registry.get_entry("compat_echo") is not None
    assert (HERMES_HOME / "plugins" / "compat_probe" / "plugin.yaml").exists()


def test_aiagent_exposes_post_alias_model_on_the_instance():
    """Hermes folds retired DeepSeek ids at init; Verdell records agent.model, not the request string."""
    from run_agent import AIAgent
    from verdell.runtime.hermes_backend import HermesBackend
    agent = AIAgent(base_url="https://api.deepseek.com/v1", api_key="dummy-key", provider="deepseek",
                    model="deepseek-chat", quiet_mode=True, skip_context_files=True, skip_memory=True,
                    skip_background_review=True, save_trajectories=False, fallback_model=None)
    try:
        assert agent.provider == "deepseek"
        assert agent.model == "deepseek-flash"
        assert HermesBackend.observed_runtime_identity(agent) == ("deepseek", "deepseek-flash")
    finally:
        agent.close()


def test_named_provider_catalog_seam_is_static_and_secret_free():
    from hermes_cli.auth import PROVIDER_REGISTRY, is_runtime_provider_routable
    from hermes_cli.providers import normalize_provider
    from hermes_constants import OPENROUTER_BASE_URL
    from verdell.routing import Route

    assert is_runtime_provider_routable("deepseek")
    assert is_runtime_provider_routable("openrouter")
    assert not is_runtime_provider_routable("not-a-real-provider")
    assert normalize_provider("DeepSeek") == "deepseek"
    deepseek = PROVIDER_REGISTRY["deepseek"]
    assert deepseek.inference_base_url.startswith("https://api.deepseek.com")
    assert "DEEPSEEK_API_KEY" in deepseek.api_key_env_vars
    assert OPENROUTER_BASE_URL.startswith("https://openrouter.ai")
    unknown = Route(id="rte_x", label="x", provider="not-a-real-provider", model="m", credential_env="X_KEY")
    assert hermes_backend.HermesBackend.supports_route(unknown) == "unknown provider 'not-a-real-provider'"
    live = Route(id="rte_d", label="d", provider="deepseek", model="deepseek-chat", credential_env="DEEPSEEK_API_KEY")
    assert hermes_backend.HermesBackend.supports_route(live) is None
    assert hermes_backend.HermesBackend.default_base_url(live) == deepseek.inference_base_url
    oauth = Route(id="rte_n", label="n", provider="nous", model="anything", credential_env="NOUS_KEY")
    nous_problem = hermes_backend.HermesBackend.supports_route(oauth)
    assert nous_problem and "auth" in nous_problem


def test_vision_and_multimodal_seams():
    """Seeing: the capability lookup, the tool-media veto, the embed sizing, multimodal user turns and the
    multimodal tool-result envelope the registry must pass through untouched."""
    from agent.image_routing import _lookup_supports_vision, _supports_vision_override, build_native_content_parts
    from tools.registry import ToolRegistry
    from tools.vision_tools import _EMBED_MAX_DIMENSION, _profile_rejects_tool_media, _resize_image_for_vision
    from tools.vision_tools_history_budget import resolve_embed_target_bytes
    assert {"provider", "model", "cfg"} <= _params(_lookup_supports_vision)
    assert {"max_base64_bytes", "max_dimension", "force_jpeg"} <= _params(_resize_image_for_vision)
    assert isinstance(resolve_embed_target_bytes(), int) and isinstance(_EMBED_MAX_DIMENSION, int)
    assert callable(_profile_rejects_tool_media)
    # A model Chris declares able to see is read from providers.<p>.models.<model>.supports_vision.
    assert _supports_vision_override({"providers": {"custom": {"models": {"m": {"supports_vision": True}}}}},
                                     "custom", "m") is True
    parts, skipped = build_native_content_parts("look", ["/nonexistent.png"])
    assert skipped == ["/nonexistent.png"]
    envelope = {"_multimodal": True, "content": [{"type": "text", "text": "x"}], "text_summary": "x"}
    assert ToolRegistry._normalize_handler_result("verdell_look", envelope) is envelope


def test_mcp_image_results_become_media_tags():
    """Godot screenshots arrive as MEDIA:<path> text, which verdell_look reads from the Hermes cache."""
    from tools import mcp_tool_content
    assert callable(mcp_tool_content._cache_mcp_image_block)


def test_mcp_shutdown_seam():
    from tools.mcp_tool_lifecycle import shutdown_mcp_servers
    assert "scope" in _params(shutdown_mcp_servers)
