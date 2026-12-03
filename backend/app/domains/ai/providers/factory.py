from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any
from uuid import UUID

from app.domains.ai.providers.client_cache import OrgProviderClients, ProviderClientCache
from app.domains.ai.providers.context import ProviderContext
from app.domains.ai.providers.errors import (
    ProviderError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.gemini.embeddings import GeminiClientLike
from app.domains.ai.providers.protocols import ChatCompletionProvider, EmbeddingProvider
from app.domains.ai.providers.resilience import ResilientChatProvider, unwrap
from app.domains.ai.providers.routing import RoutedChatProvider, RoutedEmbeddingProvider

if TYPE_CHECKING:
    from app.domains.ai.providers.credential_resolver import (
        CredentialResolver,
        ResolvedCredential,
    )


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


def _gemini_client(api_key: str | None = None, base_url: str | None = None) -> GeminiClientLike:
    """A Gemini Developer API client on ``api_key`` (an organization key, R11-07) or the
    platform key: no SDK retries (the resilience layer retries), the configured timeout and
    base URL, and never Vertex AI or a base URL from the environment."""
    from google import genai
    from google.genai import types

    from app.core.config import settings

    if api_key is None:
        if settings.gemini_api_key is None:
            raise ProviderUnavailableError("Gemini API key is not configured (GEMINI_API_KEY)")
        api_key = settings.gemini_api_key.get_secret_value()
    return genai.Client(
        api_key=api_key,
        vertexai=False,
        http_options=types.HttpOptions(
            base_url=base_url or str(settings.gemini_base_url),
            timeout=int(settings.gemini_timeout_seconds * 1000),
        ),
    )


def _chat_key(provider_key: str | None) -> str:
    from app.core.config import settings

    return (provider_key or settings.llm_default_provider).strip().lower()


def _embedding_key(provider_key: str | None) -> str:
    from app.core.config import settings

    return (provider_key or settings.embedding_default_provider).strip().lower()


def _routing_enabled() -> bool:
    from app.core.config import settings

    return settings.feature_enable_org_model_credentials


def _openai_client(api_key: str | None = None, base_url: str | None = None) -> Any:
    """An OpenAI client on ``api_key`` (an organization key, R11-07) or the platform key."""
    from openai import AsyncOpenAI

    from app.core.config import settings

    if api_key is None:
        if settings.openai_api_key is None:
            raise ProviderUnavailableError("OpenAI API key is not configured (OPENAI_API_KEY)")
        api_key = settings.openai_api_key.get_secret_value()
    timeout = max(float(settings.request_timeout_seconds), settings.dependency_read_timeout_seconds)
    if base_url is not None:
        return AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    return AsyncOpenAI(api_key=api_key, timeout=timeout, max_retries=0)


def build_org_clients(
    factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
) -> OrgProviderClients:
    """Chat and embedding adapters on an organization key (R11-07). The key is held only by
    the SDK clients built here; the platform timeouts apply, and the platform base URLs
    unless the key has an allowlisted ``base_url`` (R11-09)."""
    if provider == "openai":
        return OrgProviderClients(
            chat=factory._build_openai_chat_provider(api_key, base_url),
            embedding=factory._build_openai_embedding_provider(api_key, base_url),
        )
    if provider == "anthropic":
        return OrgProviderClients(
            chat=factory._build_anthropic_chat_provider(api_key, base_url), embedding=None
        )
    if provider == "gemini":
        client = _gemini_client(api_key, base_url)
        return OrgProviderClients(
            chat=factory._build_gemini_chat_provider(client),
            embedding=factory._build_gemini_embedding_provider(client),
        )
    raise UnknownProviderError(f"No organization key support for provider '{provider}'")


class ProviderFactory:
    """Resolves and caches provider instances from settings.

    R11-07: with ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` on, ``get_chat_provider`` and
    ``get_embedding_provider`` return routed providers that use the organization's own key
    for each call (see ``routing``); ``get_*_for(ctx, key)`` bind one organization
    explicitly. With the flag off they return the platform providers exactly as before.
    """

    def __init__(self) -> None:
        self._chat_providers: dict[str, ChatCompletionProvider] = {}
        self._embedding_providers: dict[str, EmbeddingProvider] = {}
        # R05-06: the resilient wrapper of each cached chat provider, rebuilt when the
        # cached provider is replaced (tests put providers into ``_chat_providers``).
        self._resilient_chat_providers: dict[str, ResilientChatProvider] = {}
        self._routed_chat_providers: dict[str, ResilientChatProvider] = {}
        self._routed_embedding_providers: dict[str, EmbeddingProvider] = {}
        self.client_cache = ProviderClientCache()
        self._resolver: CredentialResolver | None = None

    @property
    def resolver(self) -> CredentialResolver:
        if self._resolver is None:
            from app.domains.ai.providers.credential_resolver import default_credential_resolver

            self._resolver = default_credential_resolver
        return self._resolver

    @resolver.setter
    def resolver(self, value: CredentialResolver) -> None:
        self._resolver = value

    def get_chat_provider(self, provider_key: str | None = None) -> ChatCompletionProvider:
        """The chat provider for ``provider_key`` behind its circuit breaker, organisation
        slot, and stream idle timeout (``ResilientChatProvider``, R05-06). With organization
        keys on, it resolves the organization from the tenant context on every call."""
        key = _chat_key(provider_key)
        if _routing_enabled():
            wrapper = self._routed_chat_providers.get(key)
            if wrapper is None:
                wrapper = ResilientChatProvider(RoutedChatProvider(self, key), key)
                self._routed_chat_providers[key] = wrapper
            return wrapper
        return self._platform_resilient_chat_provider(key)

    def get_chat_provider_for(
        self, ctx: ProviderContext, provider_key: str | None = None
    ) -> ChatCompletionProvider:
        """The chat provider for ``ctx``'s organization (R11-07)."""
        key = _chat_key(provider_key)
        return ResilientChatProvider(RoutedChatProvider(self, key, ctx=ctx), key)

    def platform_chat_provider(self, provider_key: str | None = None) -> ChatCompletionProvider:
        """The platform-key chat provider without its resilience wrapper."""
        return unwrap(self._platform_resilient_chat_provider(_chat_key(provider_key)))  # type: ignore[no-any-return]

    def _platform_resilient_chat_provider(self, key: str) -> ChatCompletionProvider:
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
        key = _embedding_key(provider_key)
        if _routing_enabled():
            routed = self._routed_embedding_providers.get(key)
            if routed is None:
                routed = RoutedEmbeddingProvider(self, key)
                self._routed_embedding_providers[key] = routed
            return routed
        return self.platform_embedding_provider(key)

    def get_embedding_provider_for(
        self, ctx: ProviderContext, provider_key: str | None = None
    ) -> EmbeddingProvider:
        """The embedding provider for ``ctx``'s organization (R11-07)."""
        return RoutedEmbeddingProvider(self, _embedding_key(provider_key), ctx=ctx)

    def platform_embedding_provider(self, provider_key: str | None = None) -> EmbeddingProvider:
        key = _embedding_key(provider_key)
        if key not in self._embedding_providers:
            self._embedding_providers[key] = self._build_embedding_provider(key)
        return self._embedding_providers[key]

    def drop_org_clients(self, organization_id: UUID, provider: str | None = None) -> int:
        """Drop this process's clients for an organization's keys (rotate, revoke); other
        processes drop theirs on their next resolution of the organization."""
        return self.client_cache.drop(organization_id, provider)

    async def org_clients(
        self, ctx: ProviderContext, credential: ResolvedCredential
    ) -> tuple[OrgProviderClients, ResolvedCredential]:
        """The clients built from the organization key ``credential`` names (cached), and the
        credential they were built from (without its secret).

        The cache key carries the credential id and version, so the returned credential always
        names the key the clients hold: an auth failure marks only that row invalid, never a
        credential created after it (a new credential starts again at version 1).
        """
        organization_id = ctx.organization_id
        if credential.credential_id is not None and credential.version is not None:
            cached = self.client_cache.get(
                (organization_id, credential.provider, credential.credential_id, credential.version)
            )
            if cached is not None:
                return cached, dataclasses.replace(credential, secret=None)
        loaded = await self.resolver.load_secret(ctx, credential)
        used = dataclasses.replace(loaded, secret=None)
        if loaded.credential_id is None:
            # No row id to key by: build for this call only, never cache.
            return self._build_from(loaded), used
        key = (organization_id, loaded.provider, loaded.credential_id, int(loaded.version or 0))
        clients = self.client_cache.get(key)
        if clients is None:
            clients = self._build_from(loaded)
            self.client_cache.put(key, clients)
        return clients, used

    def _build_from(self, loaded: ResolvedCredential) -> OrgProviderClients:
        secret = loaded.secret.get_secret_value() if loaded.secret is not None else ""
        return build_org_clients(self, loaded.provider, secret, loaded.base_url)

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

    def _build_openai_chat_provider(
        self, api_key: str | None = None, base_url: str | None = None
    ) -> ChatCompletionProvider:
        from app.core.config import settings
        from app.domains.ai.providers.openai.adapter import OpenAIChatProvider
        from app.domains.ai.providers.openai.wire import openai_features_for

        return OpenAIChatProvider(
            client=_openai_client(api_key, base_url),
            model_name=settings.openai_llm_model,
            features=openai_features_for(base_url),
        )

    def _build_anthropic_chat_provider(
        self, api_key: str | None = None, base_url: str | None = None
    ) -> ChatCompletionProvider:
        from anthropic import AsyncAnthropic

        from app.core.config import settings
        from app.domains.ai.providers.anthropic.adapter import AnthropicChatProvider

        if api_key is None:
            if settings.anthropic_api_key is None:
                raise ProviderUnavailableError(
                    "Anthropic API key is not configured (ANTHROPIC_API_KEY)"
                )
            api_key = settings.anthropic_api_key.get_secret_value()
        client = AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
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

    def _build_gemini_chat_provider(
        self, client: GeminiClientLike | None = None
    ) -> ChatCompletionProvider:
        from app.core.config import settings
        from app.domains.ai.providers.gemini.adapter import GeminiChatProvider

        return GeminiChatProvider(
            client=client if client is not None else _gemini_client(),
            model_name=settings.gemini_llm_model,
            send_sampling_params=settings.gemini_send_sampling_params,
        )

    def _build_gemini_embedding_provider(
        self, client: GeminiClientLike | None = None
    ) -> EmbeddingProvider:
        from app.core.config import settings
        from app.core.settings.gemini import gemini_embedding_dimensions
        from app.domains.ai.providers.gemini.adapter import GeminiEmbeddingProvider

        return GeminiEmbeddingProvider(
            client=client if client is not None else _gemini_client(),
            model_name=settings.gemini_embedding_model,
            dimensions=gemini_embedding_dimensions(settings.gemini_embedding_models),
            batch_size=settings.gemini_embedding_batch_size,
        )

    def _build_openai_embedding_provider(
        self, api_key: str | None = None, base_url: str | None = None
    ) -> EmbeddingProvider:
        from app.core.config import settings
        from app.domains.ai.providers.openai.adapter import OpenAIEmbeddingProvider

        return OpenAIEmbeddingProvider(
            client=_openai_client(api_key, base_url), model_name=settings.openai_embedding_model
        )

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
