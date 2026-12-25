"""Model call cost from the price catalogue (1.1.0, R11-10).

Rates are USD per million tokens. For one call the rate comes from, in order:

1. the model profile's ``cost_metadata`` (``input_cost_per_million_tokens_usd``,
   ``output_cost_per_million_tokens_usd``, optional ``cached_input_cost_per_million_tokens_usd``)
   when it names both the input and output rates;
2. ``MODEL_PRICE_CATALOG`` for the provider and model, else the provider's ``"*"`` entry;
3. the deprecated environment rates (``OPENAI_LLM_*_COST_PER_MILLION_TOKENS_USD`` for chat,
   ``OPENAI_EMBEDDING_COST_PER_MILLION_TOKENS_USD`` for embeddings), as before 1.1.0, and
   ``RERANK_*_COST_PER_MILLION_TOKENS_USD`` for dedicated rerankers (R12-03).

Cached input tokens are part of the input tokens; they are billed at the cached rate when
one is known, else at the input rate.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Literal

from app.core.config import settings
from app.core.settings.llm_observability import parse_price_catalog

CallKind = Literal["chat", "embedding", "rerank"]
PriceSource = Literal["profile", "catalog", "legacy_env"]

_PROFILE_KEYS = {
    "input": "input_cost_per_million_tokens_usd",
    "output": "output_cost_per_million_tokens_usd",
    "cached_input": "cached_input_cost_per_million_tokens_usd",
}
_MILLION = Decimal(1_000_000)


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cached_input: Decimal | None
    source: PriceSource

    def cost(
        self, *, input_tokens: int, output_tokens: int = 0, cached_input_tokens: int = 0
    ) -> Decimal:
        input_tokens = max(0, input_tokens)
        cached = min(max(0, cached_input_tokens), input_tokens)
        cached_rate = self.cached_input if self.cached_input is not None else self.input
        total = (
            Decimal(input_tokens - cached) * self.input
            + Decimal(cached) * cached_rate
            + Decimal(max(0, output_tokens)) * self.output
        )
        return total / _MILLION


@lru_cache(maxsize=8)
def _catalog(raw: str) -> dict[str, dict[str, dict[str, float]]]:
    return parse_price_catalog(raw)


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0:
        return None
    return number


def _from_profile(cost_metadata: Mapping[str, Any] | None) -> ModelPrice | None:
    if not cost_metadata:
        return None
    rates = {name: _decimal(cost_metadata.get(key)) for name, key in _PROFILE_KEYS.items()}
    if rates["input"] is None or rates["output"] is None:
        return None
    return ModelPrice(
        input=rates["input"],
        output=rates["output"],
        cached_input=rates["cached_input"],
        source="profile",
    )


def _from_catalog(provider: str | None, model: str | None) -> ModelPrice | None:
    entries = _catalog(settings.model_price_catalog).get((provider or "").strip().lower())
    if not entries:
        return None
    entry = entries.get((model or "").strip().lower()) or entries.get("*")
    if entry is None:
        return None
    cached = entry.get("cached_input")
    return ModelPrice(
        input=Decimal(str(entry["input"])),
        output=Decimal(str(entry["output"])),
        cached_input=Decimal(str(cached)) if cached is not None else None,
        source="catalog",
    )


def _legacy(kind: CallKind) -> ModelPrice:
    if kind == "rerank":
        # R12-03: dedicated rerankers use the RERANK_*_COST_PER_MILLION_TOKENS_USD rates.
        return ModelPrice(
            input=Decimal(str(settings.rerank_input_cost_per_million_tokens_usd)),
            output=Decimal(str(settings.rerank_output_cost_per_million_tokens_usd)),
            cached_input=None,
            source="legacy_env",
        )
    if kind == "embedding":
        rate = Decimal(str(settings.openai_embedding_cost_per_million_tokens_usd))
        return ModelPrice(input=rate, output=Decimal(0), cached_input=None, source="legacy_env")
    return ModelPrice(
        input=Decimal(str(settings.openai_llm_input_cost_per_million_tokens_usd)),
        output=Decimal(str(settings.openai_llm_output_cost_per_million_tokens_usd)),
        cached_input=None,
        source="legacy_env",
    )


def price_for(
    provider: str | None,
    model: str | None,
    *,
    kind: CallKind = "chat",
    cost_metadata: Mapping[str, Any] | None = None,
) -> ModelPrice:
    """The rates one call is costed at (see the module docstring for the order)."""
    return _from_profile(cost_metadata) or _from_catalog(provider, model) or _legacy(kind)


def is_priced(provider: str | None, model: str | None) -> bool:
    """False when no rate is known for a chat model: its calls are booked at 0.0, which is
    not the same as free (an explicit 0 in the catalogue is)."""
    price = price_for(provider, model)
    return price.source != "legacy_env" or price.input > 0 or price.output > 0


def estimate_cost(
    provider: str | None,
    model: str | None,
    *,
    input_tokens: int,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    kind: CallKind = "chat",
    cost_metadata: Mapping[str, Any] | None = None,
) -> Decimal:
    """USD cost of one call."""
    price = price_for(provider, model, kind=kind, cost_metadata=cost_metadata)
    return price.cost(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_input_tokens=cached_input_tokens,
    )
