from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CostBehavior(StrEnum):
    per_token = "per_token"
    fixed = "fixed"
    free = "free"


@dataclass(frozen=True)
class ModelCapability:
    provider: str
    model_name: str
    context_window: int
    max_input_tokens: int
    is_chat_model: bool = True
    is_embedding_model: bool = False
    embedding_dimension: int | None = None
    supports_json_mode: bool = True
    supports_streaming: bool = True
    supports_tool_calling: bool = False
    cost_behavior: CostBehavior = CostBehavior.per_token


@dataclass(frozen=True)
class ProviderCapabilities:
    """What a provider adapter supports natively (R11-04).

    Adapters accept every ``ChatCompletionRequest`` field and drop what is not supported, so
    callers never branch on the provider; these flags say what is actually sent.
    ``max_context_tokens`` ``None`` means it depends on the served model (local servers).
    """

    provider: str
    native_tools: bool = False
    prompt_caching: bool = False
    json_schema_output: bool = False
    max_context_tokens: int | None = None
    supports_embeddings: bool = False
    # R18-03: descriptive only. The adapter's wire features decide whether
    # ``ChatCompletionRequest.seed`` is sent (the OpenAI platform host; not local servers or
    # custom base URLs).
    supports_seed: bool = False
