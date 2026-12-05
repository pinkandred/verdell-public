"""Versioned model catalogs for providers that do not publish a cheap list API.

Ollama is discovered at runtime when reachable. Other families use this catalog as the
dropdown source, plus any id the user types.
"""

from __future__ import annotations

CATALOG_VERSION = "2026-09-14"

# Provenance: current DeepSeek/Claude product names, plus Codex slugs the Codex CLI
# itself lists (not the OpenAI API catalog). Not a promise of entitlement: Codex
# availability is read from the local Codex CLI account cache at runtime.
MODELS: dict[str, tuple[str, ...]] = {
    "deepseek": ("deepseek-flash", "deepseek-chat", "deepseek-reasoner"),
    "openai-codex": (
        "gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.5",
    ),
    "codex": (
        "gpt-6-astra", "gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6-terra", "gpt-5.5",
    ),
    "openai-api": ("gpt-5.4-mini", "gpt-4.1", "gpt-4o"),
    "anthropic": ("claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5"),
    # Claude Code CLI aliases (sonnet/opus/haiku) plus the native ids the Hermes
    # anthropic_messages adapter actually sends. Aliases are resolved at execution.
    "claude-code": ("sonnet", "opus", "haiku", "claude-sonnet-4-6", "claude-opus-4-6", "claude-haiku-4-5"),
    "gemini": ("gemini-2.5-pro", "gemini-2.5-flash"),
    "xai": ("grok-4", "grok-3"),
    "xai-oauth": ("grok-4.7", "grok-4.7-build-fast", "grok-4.6", "grok-4.5"),
    "openrouter": (),
    "ollama": (),
    "custom": (),
}


def models_for(family: str) -> list[str]:
    return list(MODELS.get(family.strip().lower(), ()))


# Claude Code CLI aliases → native Anthropic Messages ids the Hermes adapter sends.
# Provenance: Hermes 0.21.2 MODEL_ALIASES (sonnet/opus/haiku) paired with this catalog's
# current native ids. Not a live entitlement check.
CLAUDE_CODE_ALIASES = {
    "sonnet": "claude-sonnet-4-6",
    "opus": "claude-opus-4-6",
    "haiku": "claude-haiku-4-5",
}


def resolve_model(family: str, model: str) -> str:
    """Catalog alias → adapter model id. Unknown names pass through unchanged."""
    ident = (model or "").strip()
    if not ident:
        return ident
    if family.strip().lower() == "claude-code":
        return CLAUDE_CODE_ALIASES.get(ident.lower(), ident)
    return ident
