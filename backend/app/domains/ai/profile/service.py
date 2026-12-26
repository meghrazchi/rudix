"""Profile resolution and policy validation service (F220).

Precedence (lowest → highest):
  1. env_default  — derived from app_settings
  2. org_profile  — row in org_model_profiles for the org + task_type
  3. request_override — caller-supplied, only when feature flag allows

Secrets (API keys) never flow through this layer.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings as app_settings
from app.core.logging import get_logger
from app.domains.admin.schemas.governance import ProviderSecurityPolicy
from app.domains.ai.profile.schemas import (
    ALL_TASK_TYPES,
    EMBEDDING_TASKS,
    JSON_MODE_REQUIRED_TASKS,
    EffectiveModelPolicyResponse,
    ModelProfileResponse,
    ProfileSource,
    ProfileValidationIssue,
    ResolvedTaskProfile,
    TaskType,
    ValidateProfileRequest,
    ValidateProfileResponse,
)
from app.domains.ai.providers.errors import (
    CloudFallbackDisabledError,
    ProviderNotAllowedError,
)
from app.models.governance import OrganizationGovernancePolicy
from app.models.model_profile import OrgModelProfile, OrgModelProfileChangeLog

_logger = get_logger("ai.profile")

# R11-07: every hosted provider is a cloud provider for F225 governance.
# R12-03: ``rerank`` is the hosted rerank API (its key and governance checks).
_CLOUD_PROVIDER_KEYS = frozenset({"openai", "anthropic", "gemini", "rerank"})

# ---------------------------------------------------------------------------
# Env-level defaults per task type
# ---------------------------------------------------------------------------

_CHAT_TASKS = {
    TaskType.chat,
    TaskType.summarization,
    TaskType.comparison,
    TaskType.evaluations,
    TaskType.agentic,
    TaskType.utility,
    TaskType.evaluation_judge,
}


def _default_model_for_provider(provider: str) -> str:
    model = getattr(app_settings, "openai_llm_model", "gpt-4o")
    if provider == "local":
        model = getattr(app_settings, "local_llm_model", "") or model
    elif provider == "anthropic":
        model = getattr(app_settings, "anthropic_llm_model", model)
    elif provider == "gemini":
        model = getattr(app_settings, "gemini_llm_model", model)
    return str(model)


def _utility_deployment_set() -> bool:
    return bool(
        (getattr(app_settings, "utility_llm_model", "") or "").strip()
        or (getattr(app_settings, "utility_llm_provider", "") or "").strip()
    )


def _env_default_for_task(task_type: TaskType) -> ResolvedTaskProfile:
    if task_type == TaskType.rerank:
        from app.domains.ai.profile.rerank_profile import env_default_rerank_profile

        return env_default_rerank_profile()
    if task_type in _CHAT_TASKS:
        provider = getattr(app_settings, "llm_default_provider", "openai")
        model = _default_model_for_provider(provider)
        if task_type == TaskType.utility:
            # R12-02: a deployment may name a cheaper helper model; unset keeps the chat model.
            # A provider without a model uses that provider's own default model.
            utility_provider = (getattr(app_settings, "utility_llm_provider", "") or "").strip()
            if utility_provider:
                provider = utility_provider
                model = _default_model_for_provider(provider)
            model = (getattr(app_settings, "utility_llm_model", "") or "").strip() or model
        json_mode = task_type in JSON_MODE_REQUIRED_TASKS
        return ResolvedTaskProfile(
            task_type=task_type,
            provider_type=provider,
            base_model=model,
            max_tokens=None,
            temperature=None,
            json_mode=json_mode,
            streaming=True,
            fallback_provider_key=None,
            source=ProfileSource.env_default,
            version=0,
        )
    # embeddings
    provider = getattr(app_settings, "embedding_default_provider", "openai")
    model = getattr(app_settings, "openai_embedding_model", "text-embedding-3-small")
    if provider == "local":
        model = getattr(app_settings, "local_embedding_model", "") or model
    elif provider == "gemini":
        model = getattr(app_settings, "gemini_embedding_model", model)
    return ResolvedTaskProfile(
        task_type=task_type,
        provider_type=provider,
        base_model=model,
        max_tokens=None,
        temperature=None,
        json_mode=False,
        streaming=False,
        fallback_provider_key=None,
        source=ProfileSource.env_default,
        version=0,
    )


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------


async def get_profile(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_type: TaskType,
) -> OrgModelProfile | None:
    result = await db.execute(
        select(OrgModelProfile).where(
            OrgModelProfile.organization_id == organization_id,
            OrgModelProfile.task_type == task_type.value,
        )
    )
    return result.scalar_one_or_none()


async def get_profile_by_id(
    db: AsyncSession,
    *,
    profile_id: UUID,
    organization_id: UUID,
) -> OrgModelProfile | None:
    """Look up a profile by its UUID, enforcing org isolation."""
    result = await db.execute(
        select(OrgModelProfile).where(
            OrgModelProfile.id == profile_id,
            OrgModelProfile.organization_id == organization_id,
        )
    )
    return result.scalar_one_or_none()


async def list_profiles(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> list[OrgModelProfile]:
    result = await db.execute(
        select(OrgModelProfile)
        .where(OrgModelProfile.organization_id == organization_id)
        .order_by(OrgModelProfile.task_type)
    )
    return list(result.scalars().all())


async def upsert_profile(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_type: TaskType,
    profile_name: str,
    provider_type: str,
    base_model: str,
    context_window: int | None,
    max_tokens: int | None,
    temperature: float | None,
    json_mode: bool,
    streaming: bool,
    fallback_provider_key: str | None,
    is_experimental: bool,
    cost_metadata: dict,
    updated_by_id: UUID | None,
    change_note: str | None,
) -> OrgModelProfile:
    existing = await get_profile(db, organization_id=organization_id, task_type=task_type)
    if existing is None:
        profile = OrgModelProfile(
            organization_id=organization_id,
            task_type=task_type.value,
            profile_name=profile_name,
            provider_type=provider_type,
            base_model=base_model,
            context_window=context_window,
            max_tokens=max_tokens,
            temperature=Decimal(str(temperature)) if temperature is not None else None,
            json_mode=json_mode,
            streaming=streaming,
            fallback_provider_key=fallback_provider_key,
            is_experimental=is_experimental,
            cost_metadata=cost_metadata,
            version=1,
            updated_by_id=updated_by_id,
        )
        db.add(profile)
        await db.flush()
    else:
        existing.profile_name = profile_name
        existing.provider_type = provider_type
        existing.base_model = base_model
        existing.context_window = context_window
        existing.max_tokens = max_tokens
        existing.temperature = Decimal(str(temperature)) if temperature is not None else None
        existing.json_mode = json_mode
        existing.streaming = streaming
        existing.fallback_provider_key = fallback_provider_key
        existing.is_experimental = is_experimental
        existing.cost_metadata = cost_metadata
        existing.version = existing.version + 1
        existing.updated_by_id = updated_by_id
        profile = existing

    log_entry = OrgModelProfileChangeLog(
        organization_id=organization_id,
        org_model_profile_id=profile.id,
        task_type=task_type.value,
        version_number=profile.version,
        profile_snapshot=_profile_snapshot(profile),
        change_note=change_note,
        changed_by_id=updated_by_id,
    )
    db.add(log_entry)
    return profile


async def delete_profile(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_type: TaskType,
    deleted_by_id: UUID | None,
    change_note: str | None,
) -> bool:
    profile = await get_profile(db, organization_id=organization_id, task_type=task_type)
    if profile is None:
        return False

    log_entry = OrgModelProfileChangeLog(
        organization_id=organization_id,
        org_model_profile_id=profile.id,
        task_type=task_type.value,
        version_number=profile.version + 1,
        profile_snapshot={**_profile_snapshot(profile), "_action": "deleted"},
        change_note=change_note or "Profile removed — reverted to env default",
        changed_by_id=deleted_by_id,
    )
    db.add(log_entry)
    await db.flush()
    await db.delete(profile)
    return True


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _profile_to_resolved(profile: OrgModelProfile) -> ResolvedTaskProfile:
    temp = float(profile.temperature) if profile.temperature is not None else None
    return ResolvedTaskProfile(
        task_type=TaskType(profile.task_type),
        provider_type=profile.provider_type,
        base_model=profile.base_model,
        context_window=profile.context_window,
        max_tokens=profile.max_tokens,
        temperature=temp,
        json_mode=profile.json_mode,
        streaming=profile.streaming,
        fallback_provider_key=profile.fallback_provider_key,
        source=ProfileSource.org_profile,
        version=profile.version,
        cost_metadata=dict(profile.cost_metadata or {}),
    )


def check_provider_key_governance(provider: str, policy: ProviderSecurityPolicy) -> None:
    """Raise ``ProviderNotAllowedError`` when the org policy blocks ``provider``: a cloud
    provider under ``local_only_mode``, or a provider outside a non-empty allow list. The
    provider resolver (R11-07) runs it before every resolution."""
    if policy.local_only_mode and provider in _CLOUD_PROVIDER_KEYS:
        _log_provider_not_allowed(provider, "local_only_mode", policy)
        raise ProviderNotAllowedError("provider_not_allowed: local_only_mode")

    if policy.allowed_provider_profiles and provider not in policy.allowed_provider_profiles:
        _log_provider_not_allowed(provider, "not_in_allow_list", policy)
        raise ProviderNotAllowedError("provider_not_allowed: not_in_allow_list")


def _log_provider_not_allowed(provider: str, reason: str, policy: ProviderSecurityPolicy) -> None:
    """Keep the provider and allow-list detail in structured logs, never in the message."""
    _logger.info(
        "provider.governance.not_allowed",
        provider=provider,
        reason=reason,
        allowed_providers=sorted(policy.allowed_provider_profiles),
    )


def check_provider_governance(
    profile: ResolvedTaskProfile,
    policy: ProviderSecurityPolicy,
) -> None:
    """Raise a governance error if the resolved profile violates the org policy.

    Call this immediately after resolve_task_profile() and before constructing
    any provider request so that document content never reaches a blocked provider.

    Raises:
        ProviderNotAllowedError: provider_type is cloud but local_only_mode=True,
            or provider_type is not in the non-empty allowed_provider_profiles list.
        CloudFallbackDisabledError: profile has a cloud fallback key but
            cloud_fallback_allowed=False.
    """
    check_provider_key_governance(profile.provider_type, policy)

    fallback = profile.fallback_provider_key
    if fallback and not policy.cloud_fallback_allowed:
        fallback_is_cloud = fallback in _CLOUD_PROVIDER_KEYS
        if fallback_is_cloud:
            raise CloudFallbackDisabledError(
                f"cloud_fallback_disabled: fallback provider '{fallback}' is a cloud provider "
                "but cloud_fallback_allowed is disabled for this organisation."
            )


async def resolve_task_profile(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_type: TaskType,
) -> ResolvedTaskProfile:
    """Return the effective profile for a single task type.

    Falls back to env default when no org-level override is configured.
    """
    profile = await get_profile(db, organization_id=organization_id, task_type=task_type)
    if profile is not None:
        return _profile_to_resolved(profile)
    return _env_default_for_task(task_type)


NAMESPACE_MODEL_PROFILE = "model_profile"
_ORG_PROFILE_ADAPTER: TypeAdapter[ResolvedTaskProfile | None] = TypeAdapter(
    ResolvedTaskProfile | None  # type: ignore[arg-type]
)


async def resolve_task_profile_cached(
    db: AsyncSession,
    *,
    organization_id: UUID,
    task_type: TaskType,
) -> ResolvedTaskProfile:
    """``resolve_task_profile`` with the organisation's row cached (R05-05).

    Only the organisation's own profile row is cached (namespace ``model_profile``, TTL
    ``CACHE_TTL_PROFILES_SECONDS``); the environment default is computed on every call, so a
    settings change never serves a stale default. Profile writes bump the organisation's
    cache version on commit.
    """

    async def load() -> ResolvedTaskProfile | None:
        profile = await get_profile(db, organization_id=organization_id, task_type=task_type)
        return _profile_to_resolved(profile) if profile is not None else None

    resolved = await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_MODEL_PROFILE,
        key_id=f"task:{task_type.value}",
        ttl=app_settings.cache_ttl_profiles_seconds,
        adapter=_ORG_PROFILE_ADAPTER,
        loader=load,
    )
    return resolved if resolved is not None else _env_default_for_task(task_type)


async def resolve_utility_profile_cached(
    db: AsyncSession,
    *,
    organization_id: UUID,
    chat_profile: ResolvedTaskProfile,
) -> ResolvedTaskProfile:
    """Profile for the auxiliary stages (R12-02).

    The organisation's ``utility`` profile when it has one; otherwise the deployment's
    ``UTILITY_LLM_*`` default when set; otherwise the already-resolved ``chat`` profile, so
    nothing changes until a cheaper helper model is configured. The deployment default
    yields to the chat profile when the organisation's provider policy would block it.
    """
    utility = await resolve_task_profile_cached(
        db, organization_id=organization_id, task_type=TaskType.utility
    )
    fallback = chat_profile.model_copy(update={"task_type": TaskType.utility})
    if utility.source != ProfileSource.env_default:
        return utility
    if not _utility_deployment_set():
        return fallback
    # The deployment default must not route document text past the organisation's
    # provider policy (local-only mode / allow list); keep the chat profile then.
    policy = await _load_provider_policy(db, organization_id)
    try:
        check_provider_key_governance(utility.provider_type, policy)
    except ProviderNotAllowedError:
        return fallback
    return utility


async def _load_provider_policy(db: AsyncSession, organization_id: UUID) -> ProviderSecurityPolicy:
    row = (
        await db.execute(
            select(
                OrganizationGovernancePolicy.local_only_mode,
                OrganizationGovernancePolicy.allowed_provider_profiles_json,
            ).where(OrganizationGovernancePolicy.organization_id == organization_id)
        )
    ).one_or_none()
    if row is None:
        return ProviderSecurityPolicy()
    return ProviderSecurityPolicy(
        local_only_mode=bool(row[0]),
        allowed_provider_profiles=list(row[1] or []),
    )


async def load_provider_policy(db: AsyncSession, organization_id: UUID) -> ProviderSecurityPolicy:
    """The organization's provider policy, for callers outside this module."""
    return await _load_provider_policy(db, organization_id)


def default_model_for_provider(provider: str) -> str:
    return _default_model_for_provider(provider)


async def resolve_effective_policy(
    db: AsyncSession,
    *,
    organization_id: UUID,
) -> EffectiveModelPolicyResponse:
    org_profiles = await list_profiles(db, organization_id=organization_id)
    profile_map: dict[str, OrgModelProfile] = {p.task_type: p for p in org_profiles}

    resolved: list[ResolvedTaskProfile] = []
    for task_type in ALL_TASK_TYPES:
        if task_type.value in profile_map:
            resolved.append(_profile_to_resolved(profile_map[task_type.value]))
        elif (
            task_type == TaskType.utility
            and TaskType.chat.value in profile_map
            and not _utility_deployment_set()
        ):
            # R12-02: mirror resolve_utility_profile_cached, which follows the chat profile.
            chat = _profile_to_resolved(profile_map[TaskType.chat.value])
            resolved.append(chat.model_copy(update={"task_type": TaskType.utility}))
        else:
            resolved.append(_env_default_for_task(task_type))
        if task_type == TaskType.rerank:
            # R12-03: show the reranker chat really uses after the provider policy.
            from app.domains.ai.profile.rerank_profile import govern_rerank_profile

            resolved[-1] = await govern_rerank_profile(
                resolved[-1], lambda: _load_provider_policy(db, organization_id)
            )

    return EffectiveModelPolicyResponse(
        organization_id=str(organization_id),
        profiles=resolved,
        feature_local_llm_enabled=app_settings.feature_enable_local_llm_profiles,
        feature_local_embeddings_enabled=app_settings.feature_enable_local_embedding_profiles,
        feature_fallback_enabled=app_settings.feature_enable_provider_fallback,
        feature_request_override_enabled=app_settings.feature_allow_request_model_override,
    )


# ---------------------------------------------------------------------------
# Policy validation
# ---------------------------------------------------------------------------


def validate_profile(request: ValidateProfileRequest) -> ValidateProfileResponse:
    issues: list[ProfileValidationIssue] = []

    if request.task_type == TaskType.rerank:
        # R12-03: a rerank profile names an adapter, not an LLM provider.
        from app.domains.ai.profile.rerank_profile import rerank_profile_issues

        issues.extend(rerank_profile_issues(request.provider_type))
    # Feature flag guard: local provider types
    elif request.provider_type == "local":
        if request.task_type in EMBEDDING_TASKS:
            if not app_settings.feature_enable_local_embedding_profiles:
                issues.append(
                    ProfileValidationIssue(
                        field="provider_type",
                        code="local_embeddings_disabled",
                        message=(
                            "Local embedding profiles are disabled. "
                            "Enable FEATURE_ENABLE_LOCAL_EMBEDDING_PROFILES."
                        ),
                    )
                )
        else:
            if not app_settings.feature_enable_local_llm_profiles:
                issues.append(
                    ProfileValidationIssue(
                        field="provider_type",
                        code="local_llm_disabled",
                        message=(
                            "Local LLM profiles are disabled. "
                            "Enable FEATURE_ENABLE_LOCAL_LLM_PROFILES."
                        ),
                    )
                )

    # JSON mode guard
    if request.task_type in JSON_MODE_REQUIRED_TASKS and not request.json_mode:
        issues.append(
            ProfileValidationIssue(
                field="json_mode",
                code="json_mode_required",
                message=(
                    f"Task type '{request.task_type.value}' requires json_mode=true "
                    "to produce structured outputs."
                ),
            )
        )

    # Embedding task guards
    if request.task_type in EMBEDDING_TASKS and request.json_mode:
        issues.append(
            ProfileValidationIssue(
                field="json_mode",
                code="json_mode_invalid_for_embeddings",
                message="json_mode is not applicable to embedding task types.",
            )
        )

    # Experimental profile guard
    if request.is_experimental:
        if request.task_type not in {TaskType.evaluations}:
            issues.append(
                ProfileValidationIssue(
                    field="is_experimental",
                    code="experimental_task_type_restricted",
                    message=(
                        "Experimental profiles are only permitted for the 'evaluations' task type."
                    ),
                )
            )
        if not app_settings.feature_enable_experimental_profiles:
            issues.append(
                ProfileValidationIssue(
                    field="is_experimental",
                    code="experimental_profiles_disabled",
                    message=(
                        "Experimental profiles are disabled. "
                        "Enable FEATURE_ENABLE_EXPERIMENTAL_PROFILES."
                    ),
                )
            )

    # Fallback guard
    if (
        request.fallback_provider_key is not None
        and not app_settings.feature_enable_provider_fallback
    ):
        issues.append(
            ProfileValidationIssue(
                field="fallback_provider_key",
                code="fallback_disabled",
                message=("Provider fallback is disabled. Enable FEATURE_ENABLE_PROVIDER_FALLBACK."),
            )
        )

    return ValidateProfileResponse(valid=len(issues) == 0, issues=issues)


# ---------------------------------------------------------------------------
# Model → response serialization
# ---------------------------------------------------------------------------


def profile_to_response(profile: OrgModelProfile) -> ModelProfileResponse:
    temp = float(profile.temperature) if profile.temperature is not None else None
    return ModelProfileResponse(
        profile_id=str(profile.id),
        organization_id=str(profile.organization_id),
        profile_name=profile.profile_name,
        task_type=TaskType(profile.task_type),
        provider_type=profile.provider_type,
        base_model=profile.base_model,
        context_window=profile.context_window,
        max_tokens=profile.max_tokens,
        temperature=temp,
        json_mode=profile.json_mode,
        streaming=profile.streaming,
        fallback_provider_key=profile.fallback_provider_key,
        is_active=profile.is_active,
        is_experimental=profile.is_experimental,
        cost_metadata=dict(profile.cost_metadata or {}),
        version=profile.version,
        updated_by_id=str(profile.updated_by_id) if profile.updated_by_id else None,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _profile_snapshot(profile: OrgModelProfile) -> dict:
    return {
        "profile_name": profile.profile_name,
        "task_type": profile.task_type,
        "provider_type": profile.provider_type,
        "base_model": profile.base_model,
        "context_window": profile.context_window,
        "max_tokens": profile.max_tokens,
        "temperature": str(profile.temperature) if profile.temperature is not None else None,
        "json_mode": profile.json_mode,
        "streaming": profile.streaming,
        "fallback_provider_key": profile.fallback_provider_key,
        "is_experimental": profile.is_experimental,
    }
