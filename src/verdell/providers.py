"""Configured provider accounts. Secrets are referenced by env name; values live in SecretStore."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from urllib.error import URLError
from urllib.request import urlopen

from .storage import Database

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_providers (
          id TEXT PRIMARY KEY,
          family TEXT NOT NULL,
          label TEXT NOT NULL,
          enabled INTEGER NOT NULL,
          default_model TEXT NOT NULL,
          base_url TEXT NOT NULL,
          credential_env TEXT NOT NULL,
          base_url_env TEXT NOT NULL,
          api_mode TEXT NOT NULL,
          auth_kind TEXT NOT NULL,
          builtin INTEGER NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
)

# Curated product surface. Hermes supports more; those can be added as custom accounts.
CURATED: tuple[dict, ...] = (
    {"id": "deepseek", "family": "deepseek", "label": "DeepSeek", "auth_kind": "api_key",
     "credential_env": "DEEPSEEK_API_KEY", "api_mode": "chat_completions", "base_url": "https://api.deepseek.com/v1"},
    {"id": "openai-codex", "family": "openai-codex", "label": "Codex", "auth_kind": "subscription",
     "credential_env": "", "api_mode": "codex_responses", "base_url": "https://chatgpt.com/backend-api/codex"},
    {"id": "openai-api", "family": "openai-api", "label": "OpenAI", "auth_kind": "api_key",
     "credential_env": "OPENAI_API_KEY", "api_mode": "chat_completions", "base_url": "https://api.openai.com/v1"},
    {"id": "anthropic", "family": "anthropic", "label": "Anthropic", "auth_kind": "api_key",
     "credential_env": "ANTHROPIC_API_KEY", "api_mode": "anthropic_messages", "base_url": "https://api.anthropic.com"},
    {"id": "claude-code", "family": "claude-code", "label": "Claude Code", "auth_kind": "subscription",
     "credential_env": "", "api_mode": "anthropic_messages", "base_url": "https://api.anthropic.com"},
    {"id": "gemini", "family": "gemini", "label": "Gemini", "auth_kind": "api_key",
     "credential_env": "GEMINI_API_KEY", "api_mode": "chat_completions",
     "base_url": "https://generativelanguage.googleapis.com/v1beta"},
    {"id": "xai", "family": "xai", "label": "xAI", "auth_kind": "api_key",
     "credential_env": "XAI_API_KEY", "api_mode": "chat_completions", "base_url": "https://api.x.ai/v1"},
    {"id": "xai-oauth", "family": "xai-oauth", "label": "Grok", "auth_kind": "subscription",
     "credential_env": "", "api_mode": "codex_responses", "base_url": "https://api.x.ai/v1"},
    {"id": "openrouter", "family": "openrouter", "label": "OpenRouter", "auth_kind": "api_key",
     "credential_env": "OPENROUTER_API_KEY", "api_mode": "chat_completions",
     "base_url": "https://openrouter.ai/api/v1"},
    {"id": "ollama", "family": "ollama", "label": "Ollama", "auth_kind": "local",
     "credential_env": "", "api_mode": "chat_completions", "base_url": "http://127.0.0.1:11434/v1"},
)

FAMILY_DEFAULTS = {row["family"]: row for row in CURATED}
FAMILY_DEFAULTS["openai_compatible"] = {
    "id": "custom", "family": "openai_compatible", "label": "Custom", "auth_kind": "api_key",
    "credential_env": "VERDELL_CUSTOM_API_KEY", "api_mode": "chat_completions", "base_url": "",
}
FAMILY_DEFAULTS["custom"] = FAMILY_DEFAULTS["openai_compatible"]

HERMES_PROVIDER = {
    "deepseek": "deepseek",
    "openai-codex": "openai-codex",
    "codex": "openai-codex",
    "openai-api": "openai-api",
    "anthropic": "anthropic",
    "claude-code": "anthropic",
    "gemini": "gemini",
    "xai": "xai",
    "xai-oauth": "xai-oauth",
    "openrouter": "openrouter",
    "ollama": "custom",
    "local": "custom",
    "custom": "custom",
    "openai_compatible": "custom",
}

BACKEND_ACCOUNT = {"codex": "openai-codex", "claude-code": "claude-code", "provider": ""}


@dataclass(frozen=True, slots=True)
class ProviderAccount:
    id: str
    family: str
    label: str
    enabled: bool
    default_model: str
    base_url: str
    credential_env: str
    base_url_env: str
    api_mode: str
    auth_kind: str
    builtin: bool
    created_at: float
    updated_at: float

    @property
    def hermes_provider(self) -> str:
        return HERMES_PROVIDER.get(self.family, HERMES_PROVIDER.get(self.id, self.family or "custom"))

    @property
    def credential_required(self) -> bool:
        return self.auth_kind == "api_key"


class ProviderStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("providers", _SCHEMA_VERSION, _MIGRATIONS)
        self.ensure_curated()

    def ensure_curated(self) -> None:
        existing = {row["id"] for row in self._db.read("SELECT id FROM app_providers")}
        now = time.time()
        with self._db.transaction() as conn:
            for spec in CURATED:
                if spec["id"] in existing:
                    continue
                conn.execute(
                    "INSERT INTO app_providers VALUES (?, ?, ?, 1, '', ?, ?, '', ?, ?, 1, ?, ?)",
                    (spec["id"], spec["family"], spec["label"], spec["base_url"], spec["credential_env"],
                     spec["api_mode"], spec["auth_kind"], now, now),
                )

    def list(self) -> list[ProviderAccount]:
        return [_account(row) for row in self._db.read("SELECT * FROM app_providers ORDER BY builtin DESC, created_at")]

    def get(self, account_id: str) -> ProviderAccount | None:
        row = self._db.read_one("SELECT * FROM app_providers WHERE id = ?", (account_id,))
        return _account(row) if row else None

    def create(self, *, family: str, label: str = "", account_id: str = "", base_url: str = "",
               default_model: str = "", credential_env: str = "") -> ProviderAccount:
        spec = FAMILY_DEFAULTS.get(family.strip().lower()) or FAMILY_DEFAULTS["custom"]
        now = time.time()
        ident = (account_id or family.strip().lower() or "custom").strip()
        if self.get(ident) is not None:
            ident = f"{ident}-{int(now) % 100000}"
        account = ProviderAccount(
            id=ident, family=spec["family"], label=label.strip() or spec["label"],
            enabled=True, default_model=default_model.strip(),
            base_url=(base_url or spec["base_url"]).strip(),
            credential_env=credential_env.strip() or spec["credential_env"] or (
                "" if spec["auth_kind"] != "api_key" else f"VERDELL_{ident.upper().replace('-', '_')}_KEY"),
            base_url_env="", api_mode=spec["api_mode"], auth_kind=spec["auth_kind"],
            builtin=False, created_at=now, updated_at=now,
        )
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_providers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
                (account.id, account.family, account.label, int(account.enabled), account.default_model,
                 account.base_url, account.credential_env, account.base_url_env, account.api_mode,
                 account.auth_kind, account.created_at, account.updated_at),
            )
        return account

    def update(self, account_id: str, *, enabled: bool | None = None, default_model: str | None = None,
               label: str | None = None, base_url: str | None = None) -> ProviderAccount:
        current = self.get(account_id)
        if current is None:
            raise LookupError(account_id)
        enabled_v = current.enabled if enabled is None else bool(enabled)
        model_v = current.default_model if default_model is None else default_model.strip()
        label_v = current.label if label is None else (label.strip() or current.label)
        url_v = current.base_url if base_url is None else base_url.strip()
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE app_providers SET enabled = ?, default_model = ?, label = ?, base_url = ?, updated_at = ?"
                " WHERE id = ?",
                (int(enabled_v), model_v, label_v, url_v, time.time(), account_id),
            )
        found = self.get(account_id)
        assert found is not None
        return found

    def delete(self, account_id: str) -> None:
        rec = self.get(account_id)
        if rec is None:
            raise LookupError(account_id)
        if rec.builtin:
            raise ValueError("built-in providers cannot be removed; disable them instead")
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM app_providers WHERE id = ?", (account_id,))


def discover_ollama_models(base_url: str, *, timeout: float = 0.5, environ=None) -> list[str] | None:
    """Installed Ollama tags, or None if discovery is disabled / unreachable. Never starts Ollama."""
    import os
    env = environ if environ is not None else os.environ
    if str(env.get("VERDELL_DISABLE_DISCOVERY", "")).strip() in {"1", "true", "yes"}:
        return None
    root = (base_url or "http://127.0.0.1:11434/v1").rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    url = root + "/api/tags"
    try:
        with urlopen(url, timeout=timeout) as response:
            payload = json.loads(response.read().decode())
    except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return None
    names = []
    for item in payload.get("models") or []:
        name = str(item.get("name") or item.get("model") or "").strip()
        if name:
            names.append(name)
    return names


def ollama_reachable(base_url: str, *, timeout: float = 0.4, environ=None) -> bool:
    return discover_ollama_models(base_url, timeout=timeout, environ=environ) is not None


def _account(row) -> ProviderAccount:
    return ProviderAccount(
        id=row["id"], family=row["family"], label=row["label"], enabled=bool(row["enabled"]),
        default_model=row["default_model"], base_url=row["base_url"], credential_env=row["credential_env"],
        base_url_env=row["base_url_env"], api_mode=row["api_mode"], auth_kind=row["auth_kind"],
        builtin=bool(row["builtin"]), created_at=row["created_at"], updated_at=row["updated_at"],
    )
