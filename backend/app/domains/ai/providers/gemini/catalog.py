"""Gemini model catalogue and provider capabilities (R11-06).

Chat models come from ``GEMINI_CHAT_MODELS`` (``model_name:context_window``) and embedding
models from ``GEMINI_EMBEDDING_MODELS`` (``model_name:dimension``), not from code constants.
The embedding dimension is the one the adapter asks for and checks, and the one stored with
the index (R11-08).
"""

from __future__ import annotations

from app.core.settings.ai_providers import parse_model_catalog
from app.core.settings.gemini import gemini_embedding_dimensions
from app.domains.ai.providers.capability_registry import ModelCapabilityRegistry
from app.domains.ai.providers.schemas import CostBehavior, ModelCapability, ProviderCapabilities

PROVIDER_KEY = "gemini"

# Native function calling, implicit prompt caching (cached tokens reported; cache hints are
# not needed), JSON schema output, and embeddings. Context size depends on the model.
GEMINI_CAPABILITIES = ProviderCapabilities(
    provider=PROVIDER_KEY,
    native_tools=True,
    prompt_caching=True,
    json_schema_output=True,
    supports_embeddings=True,
)


def chat_capabilities(raw: str) -> list[ModelCapability]:
    """The chat catalogue setting as chat-model capabilities."""
    return [
        ModelCapability(
            provider=PROVIDER_KEY,
            model_name=name,
            context_window=context_window,
            max_input_tokens=context_window,
            is_chat_model=True,
            is_embedding_model=False,
            supports_json_mode=True,
            supports_streaming=True,
            supports_tool_calling=True,
            cost_behavior=CostBehavior.per_token,
        )
        for name, context_window in parse_model_catalog(raw)
    ]


def embedding_capabilities(raw: str, *, max_input_tokens: int) -> list[ModelCapability]:
    """The embedding catalogue setting as embedding-model capabilities with dimensions."""
    return [
        ModelCapability(
            provider=PROVIDER_KEY,
            model_name=name,
            context_window=max_input_tokens,
            max_input_tokens=max_input_tokens,
            is_chat_model=False,
            is_embedding_model=True,
            embedding_dimension=dimension,
            supports_json_mode=False,
            supports_streaming=False,
            supports_tool_calling=False,
            cost_behavior=CostBehavior.per_token,
        )
        for name, dimension in gemini_embedding_dimensions(raw).items()
    ]


def register_gemini(
    registry: ModelCapabilityRegistry,
    *,
    chat_catalog: str,
    embedding_catalog: str,
    embedding_max_input_tokens: int,
) -> None:
    """Register the provider capabilities and every catalogue model."""
    registry.register_provider(GEMINI_CAPABILITIES)
    for capability in chat_capabilities(chat_catalog):
        registry.register(capability)
    for capability in embedding_capabilities(
        embedding_catalog, max_input_tokens=embedding_max_input_tokens
    ):
        registry.register(capability)
