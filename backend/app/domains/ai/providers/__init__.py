"""AI provider package.

Importing this package registers known OpenAI models and the Anthropic and Gemini model
catalogues (``ANTHROPIC_CHAT_MODELS``, ``GEMINI_CHAT_MODELS``, ``GEMINI_EMBEDDING_MODELS``)
with the default capability registry so capability checks work at startup.
"""

from app.core.config import settings
from app.domains.ai.providers.anthropic.catalog import register_anthropic
from app.domains.ai.providers.capability_registry import default_capability_registry
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderError,
    ProviderInternalError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.factory import UnknownProviderError, default_provider_factory
from app.domains.ai.providers.gemini.catalog import register_gemini
from app.domains.ai.providers.local.adapter import OpenAICompatibleChatProvider
from app.domains.ai.providers.protocols import (
    ChatCompletionProvider,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingProvider,
    EmbeddingRequest,
    EmbeddingResponse,
)
from app.domains.ai.providers.schemas import CostBehavior, ModelCapability, ProviderCapabilities

# Provider-level capabilities (R11-04). OpenAI caches prompts automatically and reports cached
# tokens; local OpenAI-compatible servers get plain text and JSON object mode only. Context size
# depends on the model, so it is left to the per-model ``ModelCapability`` entries.
default_capability_registry.register_provider(
    ProviderCapabilities(
        provider="openai",
        native_tools=True,
        prompt_caching=True,
        json_schema_output=True,
        supports_embeddings=True,
        supports_seed=True,
    )
)
default_capability_registry.register_provider(
    ProviderCapabilities(provider="local", supports_embeddings=True)
)

# Anthropic (R11-05): native tools, cache_control prompt caching, structured outputs, no
# embeddings; models from settings.
register_anthropic(default_capability_registry, settings.anthropic_chat_models)

# Gemini (R11-06): native function calling, implicit prompt caching, JSON schema output, and
# embeddings with catalogue dimensions; models from settings.
register_gemini(
    default_capability_registry,
    chat_catalog=settings.gemini_chat_models,
    embedding_catalog=settings.gemini_embedding_models,
    embedding_max_input_tokens=settings.gemini_embedding_max_input_tokens,
)

# Register known OpenAI chat models
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="gpt-5.4-mini",
        context_window=128000,
        max_input_tokens=128000,
        supports_json_mode=True,
        supports_streaming=True,
        supports_tool_calling=True,
        is_chat_model=True,
        is_embedding_model=False,
        cost_behavior=CostBehavior.per_token,
    )
)
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="gpt-4o",
        context_window=128000,
        max_input_tokens=128000,
        supports_json_mode=True,
        supports_streaming=True,
        supports_tool_calling=True,
        is_chat_model=True,
        is_embedding_model=False,
        cost_behavior=CostBehavior.per_token,
    )
)
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="gpt-4o-mini",
        context_window=128000,
        max_input_tokens=128000,
        supports_json_mode=True,
        supports_streaming=True,
        supports_tool_calling=True,
        is_chat_model=True,
        is_embedding_model=False,
        cost_behavior=CostBehavior.per_token,
    )
)

# Register known OpenAI embedding models
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="text-embedding-3-small",
        context_window=8191,
        max_input_tokens=8191,
        embedding_dimension=1536,
        supports_json_mode=False,
        supports_streaming=False,
        supports_tool_calling=False,
        is_chat_model=False,
        is_embedding_model=True,
        cost_behavior=CostBehavior.per_token,
    )
)
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="text-embedding-3-large",
        context_window=8191,
        max_input_tokens=8191,
        embedding_dimension=3072,
        supports_json_mode=False,
        supports_streaming=False,
        supports_tool_calling=False,
        is_chat_model=False,
        is_embedding_model=True,
        cost_behavior=CostBehavior.per_token,
    )
)
default_capability_registry.register(
    ModelCapability(
        provider="openai",
        model_name="text-embedding-ada-002",
        context_window=8191,
        max_input_tokens=8191,
        embedding_dimension=1536,
        supports_json_mode=False,
        supports_streaming=False,
        supports_tool_calling=False,
        is_chat_model=False,
        is_embedding_model=True,
        cost_behavior=CostBehavior.per_token,
    )
)

__all__ = [
    "ChatCompletionProvider",
    "ChatCompletionRequest",
    "ChatCompletionResponse",
    "CostBehavior",
    "EmbeddingProvider",
    "EmbeddingRequest",
    "EmbeddingResponse",
    "InvalidProviderResponseError",
    "ModelCapability",
    "OpenAICompatibleChatProvider",
    "ProviderCapabilities",
    "ProviderError",
    "ProviderInternalError",
    "ProviderPolicyBlockedError",
    "ProviderQuotaExceededError",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "UnknownProviderError",
    "UnsupportedCapabilityError",
    "default_capability_registry",
    "default_provider_factory",
]
