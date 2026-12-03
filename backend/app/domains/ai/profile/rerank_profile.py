"""The ``rerank`` model profile: which reranker an organization uses (1.2.0, R12-03).

``provider_type`` names the adapter (``llm_listwise``, ``api``, ``local``) and ``base_model``
the rerank model (empty: the adapter's configured model; ignored by ``llm_listwise``, whose
LLM is the ``utility`` profile). Without an organization profile, ``RERANK_DEFAULT_ADAPTER``
applies. A dedicated adapter the organization's provider policy blocks (local-only mode or
an allow list without it) resolves to ``llm_listwise``, so document text never reaches a
blocked endpoint. A dedicated adapter that has no endpoint in this deployment (no
``RERANK_LOCAL_URL`` for ``local``; no ``RERANK_API_URL`` and organization keys off for
``api``) is refused by validation and, for older rows or a changed deployment, also resolves
to ``llm_listwise`` instead of leaving chat on plain vector order. The admin
effective-profiles view applies the same fallbacks, so it shows the reranker chat really uses.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Final
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings
from app.core.settings.rerank import RERANK_ADAPTERS
from app.domains.admin.schemas.governance import ProviderSecurityPolicy
from app.domains.ai.profile.schemas import (
    ProfileSource,
    ProfileValidationIssue,
    ResolvedTaskProfile,
    TaskType,
)
from app.domains.ai.providers.errors import ProviderNotAllowedError
from app.domains.ai.providers.rerank.factory import (
    RERANK_API_PROVIDER_KEY,
    RERANK_LOCAL_PROVIDER_KEY,
)

LLM_LISTWISE = "llm_listwise"
_GOVERNANCE_KEYS = {"api": RERANK_API_PROVIDER_KEY, "local": RERANK_LOCAL_PROVIDER_KEY}
NAMESPACE_PROVIDER_POLICY: Final = "provider_policy"
_POLICY_ADAPTER: Final = TypeAdapter(ProviderSecurityPolicy)


def _default_model(adapter: str) -> str:
    if adapter == "api":
        return settings.rerank_api_model
    if adapter == "local":
        return settings.rerank_local_model
    return (settings.rerank_default_model_name or "").strip()


def _profile(adapter: str) -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=TaskType.rerank,
        provider_type=adapter,
        base_model=_default_model(adapter),
        json_mode=False,
        streaming=False,
        source=ProfileSource.env_default,
        version=0,
    )


def env_default_rerank_profile() -> ResolvedTaskProfile:
    """``RERANK_DEFAULT_ADAPTER`` with its configured model."""
    return _profile(settings.rerank_default_adapter)


def rerank_endpoint_missing(adapter: str) -> bool:
    """Whether a dedicated ``adapter`` has no endpoint it could reach in this deployment.

    With organization keys on, ``api`` may still reach the organization key's own URL, so it
    is not missing here; without such a key the call fails at runtime and keeps vector order.
    """
    if adapter == "local":
        return settings.rerank_local_url is None
    if adapter == "api":
        return settings.rerank_api_url is None and not settings.feature_enable_org_model_credentials
    return False


def rerank_profile_issues(provider_type: str) -> list[ProfileValidationIssue]:
    """Validation issues of a ``rerank`` profile's adapter."""
    if provider_type in RERANK_ADAPTERS:
        if rerank_endpoint_missing(provider_type):
            return [
                ProfileValidationIssue(
                    field="provider_type",
                    code="rerank_endpoint_not_configured",
                    message="This reranker has no endpoint configured in this deployment.",
                )
            ]
        return []
    return [
        ProfileValidationIssue(
            field="provider_type",
            code="rerank_adapter_invalid",
            message="Rerank profiles take provider_type llm_listwise, api, or local.",
        )
    ]


async def load_provider_policy_cached(
    db: AsyncSession, organization_id: UUID
) -> ProviderSecurityPolicy:
    """The organization's provider policy, cached under its scope (namespace
    ``provider_policy``, TTL ``CACHE_TTL_POLICIES_SECONDS``). Governance writes bump the
    organization's cache version, so a policy change applies on the next call."""
    from app.domains.ai.profile.service import _load_provider_policy

    async def load() -> ProviderSecurityPolicy:
        return await _load_provider_policy(db, organization_id)

    return await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_PROVIDER_POLICY,
        key_id="policy",
        ttl=settings.cache_ttl_policies_seconds,
        adapter=_POLICY_ADAPTER,
        loader=load,
    )


async def govern_rerank_profile(
    profile: ResolvedTaskProfile, policy_loader: Callable[[], Awaitable[ProviderSecurityPolicy]]
) -> ResolvedTaskProfile:
    """``profile`` after the provider policy (see the module docstring); the policy is
    read only for a dedicated adapter."""
    from app.domains.ai.profile.service import check_provider_key_governance

    adapter = profile.provider_type
    if adapter not in RERANK_ADAPTERS or rerank_endpoint_missing(adapter):
        return _profile(LLM_LISTWISE)
    governance_key = _GOVERNANCE_KEYS.get(adapter)
    if governance_key is None:
        return profile
    try:
        check_provider_key_governance(governance_key, await policy_loader())
    except ProviderNotAllowedError:
        return _profile(LLM_LISTWISE)
    return profile


async def resolve_rerank_profile_cached(
    db: AsyncSession, *, organization_id: UUID
) -> ResolvedTaskProfile:
    """The organization's reranker after its provider policy (both reads cached)."""
    from app.domains.ai.profile.service import resolve_task_profile_cached

    profile = await resolve_task_profile_cached(
        db, organization_id=organization_id, task_type=TaskType.rerank
    )
    return await govern_rerank_profile(
        profile, lambda: load_provider_policy_cached(db, organization_id)
    )
