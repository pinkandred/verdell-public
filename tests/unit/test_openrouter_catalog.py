"""OpenRouter catalog normalization and account-local lazy discovery."""

from __future__ import annotations

from verdell.openrouter_catalog import discover_models, normalize_model


def entry(model_id: str = "acme/model", **overrides):
    raw = {
        "id": model_id,
        "name": "Acme Model",
        "context_length": 131_072,
        "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
        "top_provider": {"max_completion_tokens": 32_768, "is_moderated": False},
        "supported_parameters": ["tools", "temperature"],
    }
    return {**raw, **overrides}


def test_normalization_exposes_metadata_and_keeps_free_variants_separate():
    free = normalize_model(entry("acme/model:free", pricing={"prompt": "0", "completion": "0"}))
    paid = normalize_model(entry())
    assert free["id"] == "acme/model:free"
    assert free["base_id"] == "acme/model"
    assert free["variant"] == "free"
    assert free["price_kind"] == "free"
    assert paid["price_kind"] == "paid"
    assert paid["context_length"] == 131_072
    assert paid["input_modalities"] == ["text", "image"]
    assert paid["supported_parameters"] == ["tools", "temperature"]


def test_classification_uses_all_billing_fields_not_the_suffix():
    assert normalize_model(entry("acme/model:free", pricing={"prompt": "0.0", "completion": "0", "web_search": "0.01"}))["price_kind"] == "paid"
    assert normalize_model(entry(pricing={"prompt": "-1", "completion": "-1"}))["price_kind"] == "variable"
    assert normalize_model(entry(pricing={"prompt": "0", "completion": "0", "web_search": "per-search"}))["price_kind"] == "unknown"
    assert normalize_model(entry("openrouter/free", pricing={"prompt": "0", "completion": "0"}))["router"] is True


def test_discovery_reads_the_live_data_payload(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            import json
            return json.dumps({"data": [entry("vendor/live")]}).encode()

    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, request.headers.get("Authorization"), timeout))
        return Response()

    monkeypatch.setattr("verdell.openrouter_catalog.urlopen", fake_urlopen)
    models = discover_models("https://openrouter.ai/api/v1", api_key="secret", environ={})
    assert [model["id"] for model in models] == ["vendor/live"]
    assert calls == [("https://openrouter.ai/api/v1/models", "Bearer secret", 3.0)]


def test_settings_fetches_openrouter_lazily_and_caches_per_account(tmp_path, monkeypatch):
    from verdell.app import VerdellApp

    monkeypatch.setenv("VERDELL_DISABLE_DISCOVERY", "0")
    monkeypatch.setenv("VERDELL_SECRETS_FILE", str(tmp_path / "secrets.env"))
    app = VerdellApp(tmp_path / "verdell")
    app.providers.create(family="openrouter", account_id="or", default_model="saved/model")
    calls = []

    def fake_discover(base_url, **kwargs):
        calls.append(base_url)
        return [normalize_model(entry("live/model"))]

    monkeypatch.setattr("verdell.application.settings.discover_models", fake_discover)
    assert calls == []
    first = app.product_settings.list_models("or")
    second = app.product_settings.list_models("or")
    assert len(calls) == 1
    assert {row["id"] for row in first} == {"live/model", "saved/model"}
    assert next(row for row in second if row["id"] == "saved/model")["catalog_missing"] is True
