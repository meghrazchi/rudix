"""Anthropic model catalogue and provider capabilities (R11-05).

The models come from ``ANTHROPIC_CHAT_MODELS`` (``model_name:context_window`` entries), not
from code constants, so a new Claude model needs a setting change only.
"""

from __future__ import annotations

from app.core.settings.ai_providers import parse_model_catalog
from app.domains.ai.providers.capability_registry import ModelCapabilityRegistry
from app.domains.ai.providers.schemas import CostBehavior, ModelCapability, ProviderCapabilities

PROVIDER_KEY = "anthropic"

# Native tools, explicit prompt caching (cache_control) with read and write token counts, and
# structured outputs. Context size depends on the model (catalogue entries). No embeddings.
ANTHROPIC_CAPABILITIES = ProviderCapabilities(
    provider=PROVIDER_KEY,
    native_tools=True,
    prompt_caching=True,
    json_schema_output=True,
    supports_embeddings=False,
)


def catalog_capabilities(raw: str) -> list[ModelCapability]:
    """The catalogue setting as chat-model capabilities."""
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


def register_anthropic(registry: ModelCapabilityRegistry, catalog: str) -> None:
    """Register the provider capabilities and every catalogue model."""
    registry.register_provider(ANTHROPIC_CAPABILITIES)
    for capability in catalog_capabilities(catalog):
        registry.register(capability)
