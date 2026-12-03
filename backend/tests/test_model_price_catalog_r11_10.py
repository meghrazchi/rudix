"""Model price catalogue (1.1.0, R11-10): setting validation and cost per call."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from app.core.config import Settings, settings
from app.core.settings.llm_observability import LlmObservabilitySettings, parse_price_catalog
from app.domains.ai import pricing

CATALOG = json.dumps(
    {
        "OpenAI": {"gpt-x": {"input": 2.0, "output": 8.0, "cached_input": 0.5}},
        "anthropic": {"*": {"input": 3, "output": 15}},
        "gemini": {"text-embedding-g": {"input": 0.1, "output": 0}},
    }
)


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "model_price_catalog", CATALOG)
    monkeypatch.setattr(settings, "openai_llm_input_cost_per_million_tokens_usd", 1.0)
    monkeypatch.setattr(settings, "openai_llm_output_cost_per_million_tokens_usd", 4.0)
    monkeypatch.setattr(settings, "openai_embedding_cost_per_million_tokens_usd", 0.02)


def test_parse_accepts_nested_catalogue_and_normalises_names() -> None:
    parsed = parse_price_catalog(CATALOG)
    assert parsed["openai"]["gpt-x"] == {"input": 2.0, "output": 8.0, "cached_input": 0.5}
    assert parsed["anthropic"]["*"] == {"input": 3.0, "output": 15.0}
    assert parse_price_catalog("") == {}
    assert parse_price_catalog("   ") == {}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("not json", "JSON object"),
        ("[]", "JSON object"),
        ('{"openai": []}', "map model names"),
        ('{"openai": {"m": 1}}', "must be an object"),
        ('{"openai": {"m": {"input": 1}}}', "optional cached_input"),
        ('{"openai": {"m": {"input": 1, "output": 1, "extra": 1}}}', "optional cached_input"),
        ('{"openai": {"m": {"input": "1", "output": 1}}}', "must be a number"),
        ('{"openai": {"m": {"input": true, "output": 1}}}', "must be a number"),
        ('{"openai": {"m": {"input": -1, "output": 1}}}', "between 0"),
        ('{"openai": {"m": {"input": 1e9, "output": 1}}}', "between 0"),
    ],
)
def test_parse_rejects_bad_catalogues(raw: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_price_catalog(raw)


def test_settings_validate_catalogue_and_langfuse_hosts() -> None:
    assert LlmObservabilitySettings(model_price_catalog=CATALOG).model_price_catalog == CATALOG
    with pytest.raises(ValueError, match="MODEL_PRICE_CATALOG"):
        LlmObservabilitySettings(model_price_catalog="{bad")
    ok = LlmObservabilitySettings(langfuse_org_allowed_hosts="langfuse.example.com, eu.x.io")
    assert ok.langfuse_org_allowed_hosts
    with pytest.raises(ValueError, match="host names only"):
        LlmObservabilitySettings(langfuse_org_allowed_hosts="https://langfuse.example.com")
    defaults = Settings.model_fields
    assert defaults["langfuse_org_projects_enabled"].default is False
    assert defaults["langfuse_trace_model_calls"].default is True


@pytest.mark.usefixtures("catalog")
def test_catalogue_entry_exact_model_and_cached_rate() -> None:
    price = pricing.price_for("openai", "GPT-X")
    assert price.source == "catalog"
    # 1M input of which 400k cached, 500k output.
    cost = pricing.estimate_cost(
        "openai",
        "gpt-x",
        input_tokens=1_000_000,
        output_tokens=500_000,
        cached_input_tokens=400_000,
    )
    assert cost == Decimal("1.2") + Decimal("0.2") + Decimal("4")


@pytest.mark.usefixtures("catalog")
def test_provider_wildcard_and_cached_tokens_at_input_rate_without_cached_price() -> None:
    price = pricing.price_for("anthropic", "claude-any")
    assert (price.input, price.output, price.cached_input) == (
        Decimal("3.0"),
        Decimal("15.0"),
        None,
    )
    assert pricing.estimate_cost(
        "anthropic", "claude-any", input_tokens=1_000_000, cached_input_tokens=2_000_000
    ) == Decimal("3")


@pytest.mark.usefixtures("catalog")
def test_unknown_model_without_wildcard_and_unknown_provider_use_legacy_rates() -> None:
    gemini_chat = pricing.price_for("gemini", "gemini-unknown")
    assert gemini_chat.source == "legacy_env"
    assert (gemini_chat.input, gemini_chat.output) == (Decimal("1.0"), Decimal("4.0"))
    embedding = pricing.price_for("local", None, kind="embedding")
    assert (embedding.input, embedding.output, embedding.source) == (
        Decimal("0.02"),
        Decimal(0),
        "legacy_env",
    )
    assert pricing.price_for("gemini", "text-embedding-g", kind="embedding").source == "catalog"


@pytest.mark.usefixtures("catalog")
def test_profile_cost_metadata_wins_when_complete() -> None:
    metadata = {
        "input_cost_per_million_tokens_usd": "10",
        "output_cost_per_million_tokens_usd": 20,
        "cached_input_cost_per_million_tokens_usd": 1,
    }
    price = pricing.price_for("openai", "gpt-x", cost_metadata=metadata)
    assert price.source == "profile"
    assert price.cached_input == Decimal("1")
    for incomplete in (
        {},
        {"input_cost_per_million_tokens_usd": 1},
        {"input_cost_per_million_tokens_usd": True, "output_cost_per_million_tokens_usd": 1},
        {"input_cost_per_million_tokens_usd": "x", "output_cost_per_million_tokens_usd": 1},
        {"input_cost_per_million_tokens_usd": -1, "output_cost_per_million_tokens_usd": 1},
        {"input_cost_per_million_tokens_usd": "NaN", "output_cost_per_million_tokens_usd": 1},
        {"input_cost_per_million_tokens_usd": [1], "output_cost_per_million_tokens_usd": 1},
    ):
        assert pricing.price_for("openai", "gpt-x", cost_metadata=incomplete).source == "catalog"


def test_empty_catalogue_keeps_the_pre_1_1_0_env_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "openai_llm_input_cost_per_million_tokens_usd", 2.0)
    monkeypatch.setattr(settings, "openai_llm_output_cost_per_million_tokens_usd", 8.0)
    cost = pricing.estimate_cost(
        "anthropic", "claude", input_tokens=1_000_000, output_tokens=500_000
    )
    assert cost == Decimal("6")


def test_negative_token_counts_cost_nothing(catalog: None) -> None:
    assert pricing.estimate_cost("openai", "gpt-x", input_tokens=-5, output_tokens=-1) == 0
