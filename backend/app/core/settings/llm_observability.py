"""Per-call model tracing, cost catalogue, and per-organization Langfuse (1.1.0, R11-10).

- ``MODEL_PRICE_CATALOG``: USD per million tokens per provider and model (JSON). Empty keeps
  the deprecated ``OPENAI_LLM_*_COST_PER_MILLION_TOKENS_USD`` and
  ``OPENAI_EMBEDDING_COST_PER_MILLION_TOKENS_USD`` rates for every call, as before.
- ``LANGFUSE_TRACE_MODEL_CALLS``: one Langfuse trace per model call (only while Langfuse is on).
- ``LANGFUSE_ORG_PROJECTS_ENABLED``: owners may send their organization's traces to their own
  Langfuse project too (hosts on ``LANGFUSE_ORG_ALLOWED_HOSTS`` only).
"""

from __future__ import annotations

import json
import math
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.core.settings.model_credentials import allowed_host_set

PRICE_FIELDS = ("input", "output", "cached_input")
_MAX_PRICE = 100_000.0


class LlmObservabilitySettings(BaseModel):
    model_price_catalog: str = Field(default="", max_length=50_000)
    langfuse_trace_model_calls: bool = True
    langfuse_org_projects_enabled: bool = False
    langfuse_org_allowed_hosts: str = Field(default="", max_length=4000)
    langfuse_org_client_pool_size: int = Field(default=32, ge=1, le=10_000)
    langfuse_org_settings_cache_seconds: int = Field(default=300, ge=1, le=86_400)

    @field_validator("model_price_catalog")
    @classmethod
    def _validate_price_catalog(cls, value: str) -> str:
        parse_price_catalog(value)
        return value

    @field_validator("langfuse_org_allowed_hosts")
    @classmethod
    def _validate_langfuse_hosts(cls, value: str) -> str:
        for host in allowed_host_set(value):
            if "/" in host or ":" in host or "@" in host or " " in host:
                raise ValueError("LANGFUSE_ORG_ALLOWED_HOSTS takes host names only")
        return value


def _price(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"MODEL_PRICE_CATALOG {where} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or number > _MAX_PRICE:
        raise ValueError(f"MODEL_PRICE_CATALOG {where} must be between 0 and {_MAX_PRICE:g}")
    return number


def parse_price_catalog(raw: str) -> dict[str, dict[str, dict[str, float]]]:
    """``MODEL_PRICE_CATALOG`` as ``{provider: {model: {field: usd_per_million}}}``.

    Providers and models are matched case-insensitively; ``"*"`` as a model is the provider's
    default. Fields are ``input``, ``output`` (required) and ``cached_input`` (optional)."""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("MODEL_PRICE_CATALOG must be a JSON object") from None
    if not isinstance(data, dict):
        raise ValueError("MODEL_PRICE_CATALOG must be a JSON object")
    catalog: dict[str, dict[str, dict[str, float]]] = {}
    for provider, models in data.items():
        if not isinstance(models, dict):
            raise ValueError("MODEL_PRICE_CATALOG providers map model names to prices")
        entries: dict[str, dict[str, float]] = {}
        for model, prices in models.items():
            where = f"{provider}/{model}"
            if not isinstance(prices, dict):
                raise ValueError(f"MODEL_PRICE_CATALOG {where} must be an object")
            unknown = set(prices) - set(PRICE_FIELDS)
            if unknown or "input" not in prices or "output" not in prices:
                raise ValueError(
                    f"MODEL_PRICE_CATALOG {where} takes input, output and optional cached_input"
                )
            entries[str(model).strip().lower()] = {
                name: _price(prices[name], f"{where}.{name}") for name in prices
            }
        catalog[str(provider).strip().lower()] = entries
    return catalog
