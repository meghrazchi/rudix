"""Model routing and usage accounting for auxiliary chat LLM calls (R05-07, R05-08).

Query rewriting, conflict detection, grounded verification, and the answer refiner (and
the reranker when no rerank model is configured) run on the profile the pipeline passes:
the organisation's ``utility`` profile or ``UTILITY_LLM_*`` default, else its ``chat``
profile, per stage (see ``aux_profile`` and ``profile_for_stage``, R12-02). Without a
profile (callers outside the chat pipeline, such as evaluations) they keep the environment default provider and its
platform-default model (``default_chat_model_name``: ``ANTHROPIC_LLM_MODEL`` when
``LLM_DEFAULT_PROVIDER=anthropic``, otherwise ``OPENAI_LLM_MODEL`` as before).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.config import settings
from app.domains.ai.pricing import estimate_cost
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.ai.providers.errors import InvalidProviderResponseError
from app.domains.ai.providers.factory import default_chat_model_name
from app.domains.ai.providers.protocols import ChatCompletionResponse
from app.domains.ai.providers.request_parts import StopReason


@dataclass(frozen=True)
class AuxRoute:
    """Provider and model for one auxiliary call; ``provider_key`` is ``None`` without a
    profile, meaning the factory's default provider."""

    provider_key: str | None
    model_name: str

    @property
    def reported_provider_key(self) -> str:
        return self.provider_key or settings.llm_default_provider


@dataclass(frozen=True)
class AuxCallUsage:
    """Token usage of one completed provider call (ledger input, no text)."""

    provider_key: str
    model_name: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: Decimal | None = None
    # R12-04: prompt tokens written to the provider cache (Anthropic; 0 elsewhere).
    cache_write_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def output_was_cut(response: ChatCompletionResponse) -> bool:
    """Whether the provider stopped the output at its token limit."""
    return response.stop_reason == StopReason.max_tokens.value


def complete_output(response: ChatCompletionResponse) -> str:
    """The output text; a cut one raises, even if what is left of it parses."""
    if output_was_cut(response):
        raise InvalidProviderResponseError("helper output was cut at its token limit")
    return response.content or ""


def resolve_aux_route(resolved_profile: ResolvedTaskProfile | None) -> AuxRoute:
    if resolved_profile is not None:
        return AuxRoute(
            provider_key=resolved_profile.provider_type,
            model_name=resolved_profile.base_model,
        )
    return AuxRoute(provider_key=None, model_name=default_chat_model_name())


def estimate_llm_cost(
    prompt_tokens: int,
    completion_tokens: int,
    *,
    provider_key: str | None = None,
    model_name: str | None = None,
    cached_tokens: int = 0,
) -> Decimal:
    """Approximate cost from the price catalogue (R11-10). A profile's ``cost_metadata``
    applies to the answer task only; auxiliary stages keep catalogue rates, as before."""
    return estimate_cost(
        provider_key or settings.llm_default_provider,
        model_name,
        input_tokens=prompt_tokens,
        output_tokens=completion_tokens,
        cached_input_tokens=cached_tokens,
    )


def cached_prompt_tokens(response: object) -> int:
    """Cached prompt tokens when the provider reports them (0 otherwise)."""
    value = getattr(response, "cached_prompt_tokens", 0) or 0
    return int(value) if isinstance(value, int) else 0


def cache_write_tokens(response: object) -> int:
    """Prompt tokens written to the provider cache when reported (0 otherwise)."""
    value = getattr(response, "cache_write_tokens", 0) or 0
    return max(0, value) if isinstance(value, int) else 0


def usage_from_response(route: AuxRoute, response: ChatCompletionResponse) -> AuxCallUsage:
    # Providers that report no usage (some local servers) count as 0 tokens.
    prompt_tokens = max(0, int(getattr(response, "prompt_tokens", 0) or 0))
    completion_tokens = max(0, int(getattr(response, "completion_tokens", 0) or 0))
    cached = cached_prompt_tokens(response)
    return AuxCallUsage(
        provider_key=route.reported_provider_key,
        model_name=route.model_name,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached,
        cache_write_tokens=cache_write_tokens(response),
        cost_usd=estimate_llm_cost(
            prompt_tokens,
            completion_tokens,
            provider_key=route.reported_provider_key,
            model_name=route.model_name,
            cached_tokens=cached,
        ),
    )
