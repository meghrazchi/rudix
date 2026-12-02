from __future__ import annotations

from app.domains.ai.providers.errors import (
    ProviderError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.gemini.embeddings import GeminiClientLike
from app.domains.ai.providers.protocols import ChatCompletionProvider, EmbeddingProvider
from app.domains.ai.providers.resilience import ResilientChatProvider


class UnknownProviderError(ProviderError):
    """No provider adapter is registered for the requested provider key."""


def default_chat_model_name(provider_key: str | None = None) -> str:
    """The platform-default chat model for ``provider_key`` (default
    ``LLM_DEFAULT_PROVIDER``): ``ANTHROPIC_LLM_MODEL`` for Anthropic, ``GEMINI_LLM_MODEL`` for
    Gemini, ``LOCAL_LLM_MODEL``
    (when set) for local, else ``OPENAI_LLM_MODEL``. Keeps a provider from being sent another
    provider's model name when no model profile applies."""
    from app.core.config import settings

    key = (provider_key or settings.llm_default_provider).strip().lower()
    if key == "anthropic":
        return settings.anthropic_llm_model
    if key == "gemini":
        return settings.gemini_llm_model
    if key == "local" and settings.local_llm_model:
        return settings.local_llm_model
    return settings.openai_llm_model


def _gemini_client() -> GeminiClientLike:
    """A Gemini Developer API client on the platform key: no SDK retries (the resilience
    layer retries), the configured timeout and base URL, and never Vertex AI or a base URL
    from the environment."""
    from google import genai
    from google.genai import types

    from app.core.config import settings

    if settings.gemini_api_key is None:
        raise ProviderUnavailableError("Gemini API key is not configured (GEMINI_API_KEY)")
    return genai.Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        vertexai=False,
        http_options=types.HttpOptions(
            base_url=str(settings.gemini_base_url),
            timeout=int(settings.gemini_timeout_seconds * 1000),
        ),
    )


class ProviderFactory:
    """Resolves and caches provider instances from settings."""

    def __init__(self) -> None:
        self._chat_providers: dict[str, ChatCompletionProvider] = {}
        self._embedding_providers: dict[str, EmbeddingProvider] = {}
        # R05-06: the resilient wrapper of each cached chat provider, rebuilt when the
        # cached provider is replaced (tests put providers into ``_chat_providers``).
        self._resilient_chat_providers: dict[str, ResilientChatProvider] = {}

    def get_chat_provider(self, provider_key: str | None = None) -> ChatCompletionProvider:
        """The chat provider for ``provider_key`` behind its circuit breaker, organisation
        slot, and stream idle timeout (``ResilientChatProvider``, R05-06)."""
        from app.core.config import settings

        key = (provider_key or settings.llm_default_provider).strip().lower()
        if key not in self._chat_providers:
            self._chat_providers[key] = self._build_chat_provider(key)
        inner = self._chat_providers[key]
        if isinstance(inner, ResilientChatProvider):
            return inner
        wrapper = self._resilient_chat_providers.get(key)
        if wrapper is None or wrapper.inner is not inner:
            wrapper = ResilientChatProvider(inner, key)
            self._resilient_chat_providers[key] = wrapper
        return wrapper

    def get_embedding_provider(self, provider_key: str | None = None) -> EmbeddingProvider:
        from app.core.config import settings

        key = (provider_key or settings.embedding_default_provider).strip().lower()
        if key not in self._embedding_providers:
            self._embedding_providers[key] = self._build_embedding_provider(key)
        return self._embedding_providers[key]

    def _build_chat_provider(self, key: str) -> ChatCompletionProvider:
        if key == "openai":
            return self._build_openai_chat_provider()
        if key == "local":
            return self._build_local_chat_provider()
        if key == "anthropic":
            return self._build_anthropic_chat_provider()
        if key == "gemini":
            return self._build_gemini_chat_provider()
        raise UnknownProviderError(f"No chat provider registered for key '{key}'")

    def _build_embedding_provider(self, key: str) -> EmbeddingProvider:
        if key == "openai":
            return self._build_openai_embedding_provider()
        if key == "local":
            return self._build_local_embedding_provider()
        if key == "anthropic":
            raise UnsupportedCapabilityError("Anthropic does not provide embeddings")
        if key == "gemini":
            return self._build_gemini_embedding_provider()
        raise UnknownProviderError(f"No embedding provider registered for key '{key}'")

    def _build_openai_chat_provider(self) -> ChatCompletionProvider:
        from openai import AsyncOpenAI

        from app.core.config import settings
        from app.domains.ai.providers.openai.adapter import OpenAIChatProvider

        if settings.openai_api_key is None:
            raise ProviderUnavailableError("OpenAI API key is not configured (OPENAI_API_KEY)")
        timeout = max(
            float(settings.request_timeout_seconds), settings.dependency_read_timeout_seconds
        )
        client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            timeout=timeout,
            max_retries=0,
        )
        return OpenAIChatProvider(client=client, model_name=settings.openai_llm_model)

    def _build_anthropic_chat_provider(self) -> ChatCompletionProvider:
        from anthropic import AsyncAnthropic

        from app.core.config import settings
        from app.domains.ai.providers.anthropic.adapter import AnthropicChatProvider

        if settings.anthropic_api_key is None:
            raise ProviderUnavailableError(
                "Anthropic API key is not configured (ANTHROPIC_API_KEY)"
            )
        client = AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=settings.anthropic_timeout_seconds,
            max_retries=0,
        )
        return AnthropicChatProvider(
            client=client,
            model_name=settings.anthropic_llm_model,
            max_output_tokens=settings.anthropic_max_output_tokens,
            send_sampling_params=settings.anthropic_send_sampling_params,
            forced_tool_choice=settings.anthropic_forced_tool_choice_enabled,
        )

    def _build_gemini_chat_provider(self) -> ChatCompletionProvider:
        from app.core.config import settings
        from app.domains.ai.providers.gemini.adapter import GeminiChatProvider

        return GeminiChatProvider(
            client=_gemini_client(),
            model_name=settings.gemini_llm_model,
            send_sampling_params=settings.gemini_send_sampling_params,
        )

    def _build_gemini_embedding_provider(self) -> EmbeddingProvider:
        from app.core.config import settings
        from app.core.settings.gemini import gemini_embedding_dimensions
        from app.domains.ai.providers.gemini.adapter import GeminiEmbeddingProvider

        return GeminiEmbeddingProvider(
            client=_gemini_client(),
            model_name=settings.gemini_embedding_model,
            dimensions=gemini_embedding_dimensions(settings.gemini_embedding_models),
            batch_size=settings.gemini_embedding_batch_size,
        )

    def _build_openai_embedding_provider(self) -> EmbeddingProvider:
        from openai import AsyncOpenAI

        from app.core.config import settings
        from app.domains.ai.providers.openai.adapter import OpenAIEmbeddingProvider

        if settings.openai_api_key is None:
            raise ProviderUnavailableError("OpenAI API key is not configured (OPENAI_API_KEY)")
        timeout = max(
            float(settings.request_timeout_seconds), settings.dependency_read_timeout_seconds
        )
        client = AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            timeout=timeout,
            max_retries=0,
        )
        return OpenAIEmbeddingProvider(client=client, model_name=settings.openai_embedding_model)

    def _build_local_embedding_provider(self) -> EmbeddingProvider:
        from openai import AsyncOpenAI

        from app.core.config import settings
        from app.domains.ai.providers.local.embedding_adapter import (
            OpenAICompatibleEmbeddingProvider,
        )

        if settings.local_embedding_base_url is None:
            raise ProviderUnavailableError(
                "Local embedding base URL is not configured (LOCAL_EMBEDDING_BASE_URL)"
            )
        api_key = (
            settings.local_embedding_api_key.get_secret_value()
            if settings.local_embedding_api_key is not None
            else "not-required"
        )
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=str(settings.local_embedding_base_url),
            timeout=settings.local_embedding_timeout_seconds,
            max_retries=0,
        )
        return OpenAICompatibleEmbeddingProvider(
            client=client,
            model_name=settings.local_embedding_model,
        )

    def _build_local_chat_provider(self) -> ChatCompletionProvider:
        from openai import AsyncOpenAI

        from app.core.config import settings
        from app.domains.ai.providers.local.adapter import OpenAICompatibleChatProvider

        if settings.local_llm_base_url is None:
            raise ProviderUnavailableError(
                "Local LLM base URL is not configured (LOCAL_LLM_BASE_URL)"
            )
        api_key = (
            settings.local_llm_api_key.get_secret_value()
            if settings.local_llm_api_key is not None
            else "not-required"
        )
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=str(settings.local_llm_base_url),
            timeout=settings.local_llm_timeout_seconds,
            max_retries=0,
        )
        return OpenAICompatibleChatProvider(
            client=client,
            model_name=settings.local_llm_model,
            json_mode_enabled=settings.local_llm_json_mode_enabled,
        )


default_provider_factory = ProviderFactory()
