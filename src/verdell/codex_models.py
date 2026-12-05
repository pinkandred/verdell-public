"""Codex / ChatGPT subscription model availability.

Codex is not the OpenAI API. Availability is read from the local Codex CLI account
cache (``$CODEX_HOME/models_cache.json``), which Codex itself refreshes. Verdell
does not invent entitlement, does not copy the OpenAI API catalog, and does not
call the model just to populate a dropdown.

Refresh: the file is re-read on every lookup. Nothing is persisted as permanent
entitlement. A missing or unreadable cache is ``unknown``, never ``available``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .models_catalog import CATALOG_VERSION, models_for

AVAILABLE = "available"
UNAVAILABLE = "unavailable"
UNKNOWN = "unknown"

# Internal / non-picker slugs the CLI cache may include. Never offered as a choice.
_HIDDEN_VISIBILITY = {"hide", "hidden"}


@dataclass(frozen=True, slots=True)
class CodexDiscoveredModel:
    id: str
    name: str
    visibility: str
    priority: int


def discovery_disabled(environ=None) -> bool:
    env = environ if environ is not None else os.environ
    return str(env.get("VERDELL_DISABLE_DISCOVERY", "")).strip().lower() in {"1", "true", "yes"}


def codex_home(environ=None) -> Path:
    env = environ if environ is not None else os.environ
    override = str(env.get("CODEX_HOME") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".codex"


def discover_codex_cli_models(environ=None) -> list[CodexDiscoveredModel] | None:
    """Listed models from the local Codex CLI cache, or None if discovery did not run.

    None means the cache was not read (disabled, missing, or unreadable). An empty
    list means the cache existed and contained no selectable models.
    """
    if discovery_disabled(environ):
        return None
    path = codex_home(environ) / "models_cache.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None
    entries = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return None
    found: list[CodexDiscoveredModel] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict):
            continue
        slug = str(item.get("slug") or "").strip()
        if not slug or slug in seen:
            continue
        visibility = str(item.get("visibility") or "list").strip().lower() or "list"
        name = str(item.get("display_name") or slug).strip() or slug
        priority = item.get("priority")
        rank = int(priority) if isinstance(priority, (int, float)) else 10_000
        seen.add(slug)
        found.append(CodexDiscoveredModel(id=slug, name=name, visibility=visibility, priority=rank))
    found.sort(key=lambda row: (row.priority, row.id))
    return found


def listed_codex_models(environ=None) -> list[CodexDiscoveredModel] | None:
    discovered = discover_codex_cli_models(environ)
    if discovered is None:
        return None
    return [row for row in discovered if row.visibility not in _HIDDEN_VISIBILITY]


def availability_of(model: str, environ=None) -> tuple[str, str]:
    """``(availability, reason)`` for a Codex model id on this machine's account cache."""
    ident = (model or "").strip()
    if not ident:
        return UNKNOWN, "No model chosen."
    discovered = discover_codex_cli_models(environ)
    if discovered is None:
        return UNKNOWN, "Codex model list could not be read on this machine."
    listed = {row.id: row for row in discovered if row.visibility not in _HIDDEN_VISIBILITY}
    if ident in listed:
        return AVAILABLE, ""
    hidden = {row.id for row in discovered if row.visibility in _HIDDEN_VISIBILITY}
    if ident in hidden:
        return UNAVAILABLE, f"{ident} is not offered as a selectable Codex model."
    return UNAVAILABLE, f"{ident} is not available on this Codex account."


def list_codex_models(environ=None) -> list[dict]:
    """Settings DTO rows. Available models from the CLI cache; catalog names are unknown if unread.

    Stale catalog ids that the cache does not list are omitted rather than offered.
    Classify an arbitrary saved id with :func:`availability_of`.
    """
    version = CATALOG_VERSION
    listed = listed_codex_models(environ)
    if listed is None:
        return [
            {
                "id": ident,
                "name": ident,
                "catalog_version": version,
                "availability": UNKNOWN,
                "reason": "Codex model list could not be read on this machine.",
            }
            for ident in models_for("openai-codex")
        ]
    return [
        {
            "id": row.id,
            "name": row.name,
            "catalog_version": version,
            "availability": AVAILABLE,
            "reason": "",
        }
        for row in listed
    ]


def is_codex_account(account_id: str, family: str = "", provider: str = "") -> bool:
    ident = (account_id or "").strip().lower()
    fam = (family or "").strip().lower()
    prov = (provider or "").strip().lower()
    return ident in {"openai-codex", "codex"} or fam in {"openai-codex", "codex"} or prov in {
        "openai-codex", "codex",
    }
