"""Small key-value settings for the product (orchestration, autonomy, presentation). Not secrets."""

from __future__ import annotations

import json
import time

from .storage import Database

_SCHEMA_VERSION = 1
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_kv (
          key TEXT PRIMARY KEY,
          value_json TEXT NOT NULL,
          updated_at REAL NOT NULL
        )
    """),
)

DEFAULT_ORCHESTRATION = {
    "planning_agent": "",
    "max_output_tokens": 8192,
    "executive_backend": "provider",
}
DEFAULT_AUTONOMY = {"profile": "balanced", "custom": {}}
DEFAULT_PRESENTATION = {"experience": "verdell", "appearance": "light", "expression": "follow"}


class SettingsStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("settings", _SCHEMA_VERSION, _MIGRATIONS)

    def get(self, key: str, default=None):
        row = self._db.read_one("SELECT value_json FROM app_kv WHERE key = ?", (key,))
        if row is None:
            return default
        return json.loads(row["value_json"])

    def put(self, key: str, value) -> None:
        blob = json.dumps(value)
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO app_kv VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET"
                " value_json = excluded.value_json, updated_at = excluded.updated_at",
                (key, blob, time.time()),
            )

    def orchestration(self) -> dict:
        stored = self.get("orchestration") or {}
        out = dict(DEFAULT_ORCHESTRATION)
        out.update({k: stored[k] for k in out if k in stored})
        return out

    def patch_orchestration(self, patch: dict) -> dict:
        current = self.orchestration()
        if "planning_agent" in patch:
            current["planning_agent"] = str(patch["planning_agent"] or "")
        if "max_output_tokens" in patch:
            current["max_output_tokens"] = int(patch["max_output_tokens"] or 8192)
        if "executive_backend" in patch:
            backend = str(patch["executive_backend"] or "provider")
            if backend not in ("provider", "claude-code", "codex"):
                raise ValueError(f"unknown executive backend {backend!r}")
            current["executive_backend"] = backend
        self.put("orchestration", current)
        return current

    def autonomy(self) -> dict:
        stored = self.get("autonomy") or {}
        out = dict(DEFAULT_AUTONOMY)
        if isinstance(stored, dict):
            if stored.get("profile"):
                out["profile"] = str(stored["profile"])
            custom = stored.get("custom") if isinstance(stored.get("custom"), dict) else {}
            out["custom"] = custom
        return out

    def put_autonomy(self, profile: str, custom: dict | None = None) -> dict:
        payload = {"profile": profile or "balanced", "custom": custom or {}}
        self.put("autonomy", payload)
        return payload

    def presentation(self) -> dict:
        stored = self.get("presentation") or {}
        out = dict(DEFAULT_PRESENTATION)
        out.update({k: stored[k] for k in out if k in stored})
        return out

    def put_presentation(self, patch: dict) -> dict:
        current = self.presentation()
        for key in ("experience", "appearance", "expression"):
            if key in patch and patch[key]:
                current[key] = str(patch[key])
        self.put("presentation", current)
        return current
