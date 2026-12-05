"""OpenRouter's live model catalog and its operator-facing normalization.

OpenRouter is the only provider in Verdell that publishes the complete model
metadata needed by the picker.  This module keeps the wire fetch and the
normalization rules together, while provider accounts and routes remain owned
by Verdell's existing stores.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.request import Request, urlopen

FREE_SUFFIX = ":free"
ROUTER_PREFIX = "openrouter/"
CATALOG_VERSION = "openrouter-live-v1"
_NOT_A_PRICE = frozenset({"discount", "overrides"})


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _plain(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def price_kind(pricing: Any) -> tuple[str, Decimal | None, Decimal | None]:
    """Return ``(kind, prompt, completion)`` using conservative billing rules."""
    if not isinstance(pricing, dict):
        return "unknown", None, None
    prompt = _decimal(pricing.get("prompt"))
    completion = _decimal(pricing.get("completion"))
    if prompt is None or completion is None:
        return "unknown", prompt, completion

    prices = [prompt, completion]
    malformed = False
    for key, value in pricing.items():
        if key in ("prompt", "completion", *_NOT_A_PRICE) or value is None:
            continue
        # These are structured metadata rather than an additional scalar bill.
        if isinstance(value, (dict, list)):
            continue
        parsed = _decimal(value)
        if parsed is None:
            malformed = True
        else:
            prices.append(parsed)

    if any(value < 0 for value in prices):
        return "variable", prompt, completion
    if any(value > 0 for value in prices):
        return "paid", prompt, completion
    return ("unknown" if malformed else "free"), prompt, completion


def _strings(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _number(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def normalize_model(entry: dict[str, Any]) -> dict[str, Any]:
    """Normalize one OpenRouter entry without discarding future raw fields."""
    model_id = str(entry.get("id") or "").strip()
    architecture = entry.get("architecture") if isinstance(entry.get("architecture"), dict) else {}
    top_provider = entry.get("top_provider") if isinstance(entry.get("top_provider"), dict) else {}
    kind, prompt, completion = price_kind(entry.get("pricing"))
    is_free_variant = model_id.endswith(FREE_SUFFIX)
    moderated = top_provider.get("is_moderated")
    return {
        **entry,
        "id": model_id,
        "name": entry.get("name") or model_id,
        "description": entry.get("description") or "",
        "context_length": _number(entry.get("context_length")),
        "input_modalities": _strings(architecture.get("input_modalities")),
        "output_modalities": _strings(architecture.get("output_modalities")),
        "supported_parameters": _strings(entry.get("supported_parameters")),
        "pricing_prompt": _plain(prompt),
        "pricing_completion": _plain(completion),
        "free": kind == "free",
        "price_kind": kind,
        "variant": "free" if is_free_variant else None,
        "base_id": model_id[:-len(FREE_SUFFIX)] if is_free_variant else model_id,
        "router": model_id.startswith(ROUTER_PREFIX),
        "max_completion_tokens": _number(top_provider.get("max_completion_tokens")),
        "is_moderated": moderated if isinstance(moderated, bool) else None,
        "created": entry.get("created"),
        "expiration_date": entry.get("expiration_date"),
    }


def normalize_models(entries: Any) -> list[dict[str, Any]]:
    if not isinstance(entries, list):
        return []
    return [normalize_model(item) for item in entries if isinstance(item, dict) and item.get("id")]


def discovery_disabled(environ=None) -> bool:
    env = environ if environ is not None else os.environ
    return str(env.get("VERDELL_DISABLE_DISCOVERY", "")).strip().lower() in {"1", "true", "yes"}


def discover_models(base_url: str, *, api_key: str = "", timeout: float = 3.0, environ=None) -> list[dict[str, Any]] | None:
    """Fetch a live OpenRouter catalog, or ``None`` when discovery is unavailable."""
    if discovery_disabled(environ):
        return None
    root = (base_url or "https://openrouter.ai/api/v1").rstrip("/")
    request = Request(root + "/models", headers={
        "Accept": "application/json",
        "User-Agent": "Verdell model discovery",
        **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
    })
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (OSError, TimeoutError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return normalize_models(payload.get("data"))
