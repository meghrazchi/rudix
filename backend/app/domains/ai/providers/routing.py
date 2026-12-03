"""Providers that pick the organization's key on every call (1.1.0, R11-07).

``RoutedChatProvider`` and ``RoutedEmbeddingProvider`` stand in for one provider key. On each
call they find the organization (the bound ``ProviderContext``, else the tenant context),
resolve its credential (``CredentialResolver``), apply the organization's model policy
(``disabled_models`` and ``fallback_model``), and delegate to a client built from the
organization's key (``ProviderClientCache``) or to the platform provider.

One instance can serve every organization: nothing about an organization is stored on it
unless it was built for a ``ProviderContext``, and then a call made inside another
organization's tenant context is refused.

When a provider rejects an organization key (``credential_invalid`` on the error), the
clients are dropped, the credential is marked ``invalid`` (owners are alerted), and the
error propagates: the call is not retried on the platform key.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.llm_call_context import credential_source_scope
from app.core.logging import get_logger
from app.db.tenant_context import get_current_tenant_id
from app.domains.ai.providers.context import CredentialSource, PreparedCall, ProviderContext
from app.domains.ai.providers.credential_resolver import (
    OrgProviderResolutionState,
    ResolvedCredential,
)
from app.domains.ai.providers.errors import (
    ModelProfileNotAllowedError,
    ProviderContextMismatchError,
    ProviderNotConfiguredError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingRequest,
    EmbeddingResponse,
)

if TYPE_CHECKING:
    from app.domains.ai.providers.factory import ProviderFactory

logger = get_logger("ai.providers.routing")

_unscoped_warned: set[str] = set()


def apply_model_policy(
    state: OrgProviderResolutionState, request: ChatCompletionRequest, default_model: str
) -> ChatCompletionRequest:
    """``request`` with a disabled model replaced by the organization's fallback model;
    ``ModelProfileNotAllowedError`` when there is no usable fallback."""
    disabled = {model.strip() for model in state.disabled_models if model.strip()}
    model = request.model or default_model
    if model not in disabled:
        return request
    fallback = (state.fallback_model or "").strip()
    if fallback and fallback not in disabled:
        return dataclasses.replace(request, model=fallback)
    raise ModelProfileNotAllowedError("model_disabled")


def _warn_unscoped(kind: str, provider_key: str) -> None:
    marker = f"{kind}:{provider_key}"
    if marker in _unscoped_warned:
        return
    _unscoped_warned.add(marker)
    logger.warning(
        "provider.factory.unscoped_call",
        kind=kind,
        provider=provider_key,
        detail="no organization context; using the platform key (deprecated outside scripts)",
    )


class _RoutedBase:
    kind = "chat"

    def __init__(
        self, factory: ProviderFactory, provider_key: str, ctx: ProviderContext | None = None
    ) -> None:
        self._factory = factory
        self.provider_key = provider_key
        self.ctx = ctx

    def _context(self) -> ProviderContext | None:
        tenant = get_current_tenant_id()
        if self.ctx is not None:
            if tenant is not None and tenant != self.ctx.organization_id:
                raise ProviderContextMismatchError()
            return self.ctx
        if tenant is None:
            _warn_unscoped(self.kind, self.provider_key)
            return None
        return ProviderContext(organization_id=tenant)

    async def _resolve(
        self,
    ) -> tuple[ProviderContext | None, ResolvedCredential | None, Any]:
        """``(ctx, credential, state)``; ``credential`` is None for the platform path
        without organization policy (no organization, or organization keys switched off)."""
        if not settings.feature_enable_org_model_credentials:
            return None, None, None
        ctx = self._context()
        if ctx is None:
            return None, None, None
        try:
            route = await self._factory.resolver.resolve(ctx, self.provider_key)
        except ProviderNotConfiguredError:
            # Revoked or invalid: drop clients still holding the old key.
            self._factory.client_cache.drop(ctx.organization_id, self.provider_key)
            raise
        if route.credential.source is not CredentialSource.organization:
            self._factory.client_cache.drop(ctx.organization_id, self.provider_key)
        if route.state is None:
            return ctx, None, None
        return ctx, route.credential, route.state

    def _error_hook(self, ctx: ProviderContext, credential: ResolvedCredential) -> Any:
        async def on_error(exc: BaseException) -> None:
            if not getattr(exc, "credential_invalid", False):
                return
            self._factory.client_cache.drop(ctx.organization_id, credential.provider)
            await self._factory.resolver.mark_invalid(ctx, credential)

        return on_error


class RoutedChatProvider(_RoutedBase):
    kind = "chat"

    @property
    def _model_name(self) -> str:
        from app.domains.ai.providers.factory import default_chat_model_name

        return default_chat_model_name(self.provider_key)

    async def prepare_call(self, request: ChatCompletionRequest) -> PreparedCall:
        ctx, credential, state = await self._resolve()
        organization_id = ctx.organization_id if ctx is not None else None
        if ctx is None or credential is None:
            return PreparedCall(
                target=self._factory.platform_chat_provider(self.provider_key),
                request=request,
                organization_id=organization_id,
            )
        request = apply_model_policy(state, request, self._model_name)
        if credential.source is CredentialSource.platform:
            return PreparedCall(
                target=self._factory.platform_chat_provider(self.provider_key),
                request=request,
                organization_id=organization_id,
            )
        clients, used = await self._factory.org_clients(ctx, credential)
        await self._factory.resolver.touch_last_used(ctx, used)
        return PreparedCall(
            target=clients.chat,
            request=request,
            credential_source=CredentialSource.organization,
            breaker_scope=str(ctx.organization_id),
            on_error=self._error_hook(ctx, used),
            organization_id=organization_id,
        )

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        prepared = await self.prepare_call(request)
        try:
            response: ChatCompletionResponse = await prepared.target.complete(prepared.request)
        except Exception as exc:
            await prepared.notify_error(exc)
            raise
        return response

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        prepared = await self.prepare_call(request)
        stream_fn = getattr(prepared.target, "stream", None)
        try:
            if not callable(stream_fn):
                response = await prepared.target.complete(prepared.request)
                yield ChatCompletionChunk(
                    text_delta=response.content,
                    prompt_tokens=response.prompt_tokens,
                    completion_tokens=response.completion_tokens,
                    cached_prompt_tokens=response.cached_prompt_tokens,
                    cache_write_tokens=response.cache_write_tokens,
                    model=response.model,
                    finish_reason="stop",
                )
                return
            async with aclosing(stream_fn(prepared.request)) as chunks:
                async for chunk in chunks:
                    yield chunk
        except Exception as exc:
            await prepared.notify_error(exc)
            raise


class RoutedEmbeddingProvider(_RoutedBase):
    kind = "embedding"

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        ctx, credential, _ = await self._resolve()
        organization_id = ctx.organization_id if ctx is not None else None
        if ctx is None or credential is None or credential.source is CredentialSource.platform:
            platform = self._factory.platform_embedding_provider(self.provider_key)
            with credential_source_scope(CredentialSource.platform.value, organization_id):
                result: EmbeddingResponse = await platform.embed(request)
            return result
        clients, used = await self._factory.org_clients(ctx, credential)
        if clients.embedding is None:
            raise UnsupportedCapabilityError("embeddings_not_supported")
        await self._factory.resolver.touch_last_used(ctx, used)
        prepared = PreparedCall(
            target=clients.embedding,
            request=request,
            credential_source=CredentialSource.organization,
            on_error=self._error_hook(ctx, used),
        )
        try:
            with credential_source_scope(CredentialSource.organization.value, organization_id):
                response: EmbeddingResponse = await clients.embedding.embed(request)
        except Exception as exc:
            await prepared.notify_error(exc)
            raise
        return response
