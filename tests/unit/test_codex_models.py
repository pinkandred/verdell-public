"""Codex CLI cache discovery is account-local and is not the OpenAI API catalog."""

from __future__ import annotations

import json

from verdell.codex_models import (
    AVAILABLE,
    UNAVAILABLE,
    UNKNOWN,
    availability_of,
    discover_codex_cli_models,
    is_codex_account,
    list_codex_models,
    listed_codex_models,
)
from verdell.models_catalog import models_for


CACHE_MODELS = [
    {"slug": "gpt-5.6-sol", "display_name": "GPT-5.6-Sol", "visibility": "list", "priority": 1},
    {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list", "priority": 1},
    {"slug": "gpt-5.6-luna", "display_name": "GPT-5.6-Luna", "visibility": "list", "priority": 8},
    {"slug": "gpt-5.5", "display_name": "GPT-5.5", "visibility": "list", "priority": 12},
    {"slug": "gpt-reserve", "display_name": "GPT-Reserve", "visibility": "hide", "priority": 3},
    {"slug": "codex-auto-review", "display_name": "Codex Auto Review", "visibility": "hide", "priority": 43},
]


def _cache(tmp_path, monkeypatch, models=CACHE_MODELS, *, disable=False):
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "models_cache.json").write_text(json.dumps({
        "fetched_at": "2026-09-14T00:00:00Z",
        "client_version": "0.154.0",
        "models": models,
    }))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "1" if disable else "0")
    return home


def test_listed_models_come_from_the_cli_cache(tmp_path, monkeypatch):
    _cache(tmp_path, monkeypatch)
    listed = listed_codex_models()
    ids = [row.id for row in listed]
    assert ids == ["gpt-5.6-sol", "gpt-6-astra", "gpt-5.6-luna", "gpt-5.5"]
    assert "gpt-5.4-mini" not in ids
    assert "gpt-reserve" not in ids
    assert "gpt-4o" not in ids


def test_hidden_and_unknown_slugs_are_not_available(tmp_path, monkeypatch):
    _cache(tmp_path, monkeypatch)
    assert availability_of("gpt-5.6-luna") == (AVAILABLE, "")
    state, reason = availability_of("gpt-5.4-mini")
    assert state == UNAVAILABLE
    assert "gpt-5.4-mini" in reason
    hidden, hidden_reason = availability_of("gpt-reserve")
    assert hidden == UNAVAILABLE
    assert "not offered" in hidden_reason


def test_missing_cache_is_unknown_not_available(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "missing-codex"))
    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")
    assert discover_codex_cli_models() is None
    assert availability_of("gpt-5.6-luna")[0] == UNKNOWN
    assert availability_of("gpt-5.4-mini")[0] == UNKNOWN
    rows = list_codex_models()
    assert rows
    assert all(row["availability"] == UNKNOWN for row in rows)
    assert "gpt-5.4-mini" not in [row["id"] for row in rows]


def test_discovery_flag_does_not_read_the_cache(tmp_path, monkeypatch):
    _cache(tmp_path, monkeypatch, disable=True)
    assert discover_codex_cli_models() is None
    assert availability_of("gpt-5.6-luna")[0] == UNKNOWN


def test_codex_catalog_is_not_the_openai_api_catalog():
    assert "gpt-5.4-mini" in models_for("openai-api")
    assert "gpt-5.4-mini" not in models_for("openai-codex")
    assert "gpt-5.4-mini" not in models_for("codex")
    assert "deepseek-flash" not in models_for("openai-codex")
    assert is_codex_account("openai-codex")
    assert is_codex_account("codex")
    assert not is_codex_account("openai-api", family="openai-api")
