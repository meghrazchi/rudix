"""Build the dedicated rerank provider for one call (1.2.0, R12-03).

- ``api``: the hosted endpoint. With ``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` on, the
  organization's own ``rerank`` key (and its allowlisted ``base_url``, the full rerank URL)
  is used when it has one; else the platform ``RERANK_API_*`` settings, under the same
  resolution order and governance as the chat providers (R11-07).
- ``local``: the deployment's self-hosted endpoint (``RERANK_LOCAL_*``); no organization key.

Keys live only inside the built provider; nothing here logs or returns them.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.ai.providers.context import CredentialSource, ProviderContext
from app.domains.ai.providers.credential_resolver import ResolvedCredential
from app.domains.ai.providers.errors import (
    ProviderNotConfiguredError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.protocols import RerankProvider
from app.domains.ai.providers.rerank.http_adapter import HttpRerankProvider

logger = get_logger("ai.providers.rerank")

# Provider key of hosted-rerank organization keys and governance checks.
RERANK_API_PROVIDER_KEY = "rerank"
# Provider key of the self-hosted reranker in governance checks.
RERANK_LOCAL_PROVIDER_KEY = "local"


@dataclass(frozen=True)
class RerankRoute:
    """The provider one rerank call uses and where its key came from."""

    provider: RerankProvider
    adapter: str
    provider_key: str
    model_name: str
    credential_source: CredentialSource = CredentialSource.platform
    credential_id: UUID | None = None
    credential_version: int | None = None
    # The URL the call goes to; part of the score cache key, so scores from one endpoint
    # are never reused for another with the same model name.
    endpoint: str = ""


def _secret(value: object | None) -> str | None:
    getter = getattr(value, "get_secret_value", None)
    return str(getter()) if callable(getter) else None


def build_platform_provider(adapter: str, model_name: str = "") -> RerankRoute:
    """The adapter on the deployment's endpoint and key; raises when it is not set up."""
    if adapter == "api":
        if settings.rerank_api_url is None:
            raise ProviderNotConfiguredError("no_endpoint")
        model = model_name or settings.rerank_api_model
        provider = HttpRerankProvider(
            url=str(settings.rerank_api_url),
            model_name=model,
            api_key=_secret(settings.rerank_api_key),
            timeout_seconds=settings.rerank_api_timeout_seconds,
            style="cohere",
        )
        return RerankRoute(
            provider, adapter, RERANK_API_PROVIDER_KEY, model, endpoint=str(settings.rerank_api_url)
        )
    if adapter == "local":
        if settings.rerank_local_url is None:
            raise ProviderNotConfiguredError("no_endpoint")
        model = model_name or settings.rerank_local_model
        provider = HttpRerankProvider(
            url=str(settings.rerank_local_url),
            model_name=model,
            api_key=_secret(settings.rerank_local_api_key),
            timeout_seconds=settings.rerank_local_timeout_seconds,
            style=settings.rerank_local_api_style,
        )
        return RerankRoute(
            provider,
            adapter,
            RERANK_LOCAL_PROVIDER_KEY,
            model,
            endpoint=str(settings.rerank_local_url),
        )
    raise UnsupportedCapabilityError("unknown rerank adapter")


async def build_rerank_route(
    adapter: str, *, organization_id: UUID, model_name: str = ""
) -> RerankRoute:
    """The route of one call for ``organization_id`` (organization key when it has one)."""
    if adapter != "api" or not settings.feature_enable_org_model_credentials:
        return build_platform_provider(adapter, model_name)
    from app.domains.ai.providers.factory import default_provider_factory

    resolver = default_provider_factory.resolver
    ctx = ProviderContext(organization_id=organization_id, task_type="rerank")
    route = await resolver.resolve(ctx, RERANK_API_PROVIDER_KEY)
    if route.credential.source is not CredentialSource.organization:
        return build_platform_provider(adapter, model_name)
    loaded = await resolver.load_secret(ctx, route.credential)
    url = loaded.base_url or (str(settings.rerank_api_url) if settings.rerank_api_url else None)
    if url is None:
        raise ProviderNotConfiguredError("no_endpoint")
    model = model_name or settings.rerank_api_model
    provider = HttpRerankProvider(
        url=url,
        model_name=model,
        api_key=_secret(loaded.secret),
        timeout_seconds=settings.rerank_api_timeout_seconds,
        style="cohere",
    )
    return RerankRoute(
        provider,
        adapter,
        RERANK_API_PROVIDER_KEY,
        model,
        credential_source=CredentialSource.organization,
        credential_id=loaded.credential_id,
        credential_version=loaded.version,
        endpoint=url,
    )


def _route_credential(route: RerankRoute) -> ResolvedCredential:
    return ResolvedCredential(
        provider=route.provider_key,
        source=route.credential_source,
        credential_id=route.credential_id,
        version=route.credential_version,
    )


async def report_success(organization_id: UUID, route: RerankRoute) -> None:
    """Record use of the organization key a successful call used (``last_used_at``).

    The resolver throttles the write to once per hour per key and never raises.
    """
    if route.credential_source is not CredentialSource.organization:
        return
    from app.domains.ai.providers.factory import default_provider_factory

    ctx = ProviderContext(organization_id=organization_id, task_type="rerank")
    await default_provider_factory.resolver.touch_last_used(ctx, _route_credential(route))


async def report_auth_failure(organization_id: UUID, route: RerankRoute) -> None:
    """Mark the organization key that the endpoint rejected ``invalid`` (never raises)."""
    if route.credential_source is not CredentialSource.organization:
        return
    from app.domains.ai.providers.factory import default_provider_factory

    ctx = ProviderContext(organization_id=organization_id, task_type="rerank")
    try:
        await default_provider_factory.resolver.mark_invalid(ctx, _route_credential(route))
    except Exception as exc:
        logger.warning("rerank.mark_invalid_failed", error_type=type(exc).__name__)
