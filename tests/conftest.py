"""Isolate Settings secrets and model discovery from the developer machine."""

from __future__ import annotations

import os

import pytest

_CREDENTIAL_ENV = (
    "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_TOKEN",
    "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY", "OPENROUTER_API_KEY",
    "CLAUDE_CODE_OAUTH_TOKEN", "PINTEREST_ACCESS_TOKEN",
)


@pytest.fixture(autouse=True)
def isolate_settings_io(tmp_path, monkeypatch):
    monkeypatch.setenv("VERDELL_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1")
    for name in _CREDENTIAL_ENV:
        monkeypatch.delenv(name, raising=False)
    # A previous test's SecretStore.put writes into os.environ; drop leftover Verdell keys too.
    for name in list(os.environ):
        if name.startswith("VERDELL_") and name.endswith("_KEY"):
            monkeypatch.delenv(name, raising=False)
