from __future__ import annotations

from typing import cast
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import NAMESPACE_FEATURE_FLAGS, OrgScope, get_or_load
from app.core.config import settings
from app.domains.admin.repositories.feature_flags import FeatureFlagRepository
from app.domains.admin.schemas.feature_flags import (
    ALL_FLAG_NAMES,
    FeatureFlagDeleteResponse,
    FeatureFlagDetail,
    FeatureFlagName,
    FeatureFlagSetResponse,
    FeatureFlagsResponse,
    PublicFeatureFlagsResponse,
)
from app.models.feature_flags import OrgFeatureFlagOverride

# Maps canonical flag name → settings attribute name.
_SETTINGS_ATTR: dict[str, str] = {
    "agents": "feature_enable_agents",
    "authorization_enforcement": "feature_enable_authorization_enforcement",
    "mcp": "feature_enable_mcp",
    "connectors": "feature_enable_connectors",
    "evaluations": "feature_enable_evaluations",
    "chunking_profiles": "feature_enable_chunking_profiles",
    "adaptive_chunking": "feature_enable_adaptive_chunking",
    "graph_rag": "feature_enable_graph_rag",
    "graph_extraction": "feature_enable_graph_extraction",
    "graph_explorer": "feature_enable_graph_explorer",
    "advanced_pdf_extraction": "feature_enable_advanced_pdf_extraction",
    "language_aware_rag": "feature_enable_language_aware_rag",
    "pipeline_explorer": "feature_enable_pipeline_explorer",
    "local_llm_profiles": "feature_enable_local_llm_profiles",
    "experimental_profiles": "feature_enable_experimental_profiles",
    "provider_fallback": "feature_enable_provider_fallback",
    "external_mcp_connectors": "feature_enable_external_mcp_connectors",
    "query_rewriting": "feature_enable_query_rewriting",
    "query_rewrite_preview": "feature_enable_query_rewrite_preview",
    "tree_search_reasoning": "feature_enable_tree_search_reasoning",
    "org_memory": "feature_enable_org_memory",
    # 0.9.0 (R09-08): read by the chat stage gate; no override means the env default.
    "hybrid_retrieval": "feature_enable_hybrid_retrieval",
    "context_packing": "feature_enable_context_packing",
    "dynamic_retrieval_routing": "feature_enable_dynamic_retrieval_routing",
    "grounded_answer_verification": "feature_enable_grounded_answer_verification",
    "conflict_detection": "feature_enable_conflict_detection",
    "planner_critic_refiner": "feature_enable_planner_critic_refiner",
    "chat_tool_orchestration": "feature_enable_chat_tool_orchestration",
    "org_model_credentials": "feature_enable_org_model_credentials",
    "organization_full_export": "feature_enable_organization_full_export",
    "evaluation_run_engine_v2": "feature_enable_evaluation_run_engine_v2",
    "evaluation_schedules": "feature_enable_evaluation_schedules",
    "ai_security_monitoring": "feature_enable_ai_security_monitoring",
    "data_scan_policies_v2": "feature_enable_data_scan_policies_v2",
    "ai_security_inline_guard": "feature_enable_ai_security_inline_guard",
    "automations": "feature_enable_automations",
}

_OVERRIDE_MAP_ADAPTER: TypeAdapter[dict[str, bool]] = TypeAdapter(dict[str, bool])

# Flags the platform operator sets per organization (``scripts/org_model_credentials_flag.py``
# for ``org_model_credentials``), never an organization's own owner or admin: they gate
# access the operator grants, so the organization admin API refuses to change them (R11-12).
OPERATOR_ONLY_FLAGS: frozenset[str] = frozenset({"org_model_credentials"})


class OperatorOnlyFlagError(Exception):
    """The flag is changed by the platform operator, not through the organization API."""

    def __init__(self, flag_name: str) -> None:
        super().__init__(f"Feature flag {flag_name!r} is managed by the platform operator")
        self.flag_name = flag_name


def _check_writable(flag_name: str, *, allow_operator_only: bool) -> None:
    if flag_name not in _SETTINGS_ATTR:
        raise ValueError(f"Unknown feature flag: {flag_name!r}")
    if flag_name in OPERATOR_ONLY_FLAGS and not allow_operator_only:
        raise OperatorOnlyFlagError(flag_name)


def _env_default(flag_name: str) -> bool:
    """Returns the environment-level default for a flag (None treated as False)."""
    attr = _SETTINGS_ATTR.get(flag_name)
    if attr is None:
        return False
    value = getattr(settings, attr, False)
    return bool(value) if value is not None else False


def _resolve_flag(
    flag_name: str,
    override: OrgFeatureFlagOverride | None,
) -> FeatureFlagDetail:
    env_default = _env_default(flag_name)
    if override is not None:
        return FeatureFlagDetail(
            name=flag_name,
            enabled=override.enabled,
            env_default=env_default,
            has_org_override=True,
            override_enabled=override.enabled,
            override_reason=override.reason,
            overridden_by_user_id=(
                str(override.overridden_by_user_id)
                if override.overridden_by_user_id is not None
                else None
            ),
            overridden_at=override.overridden_at,
        )
    return FeatureFlagDetail(
        name=flag_name,
        enabled=env_default,
        env_default=env_default,
        has_org_override=False,
    )


class FeatureFlagService:
    def __init__(self, repository: FeatureFlagRepository | None = None) -> None:
        self._repository = repository or FeatureFlagRepository()

    async def list_flags(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> FeatureFlagsResponse:
        overrides = await self._repository.list_by_organization(
            session, organization_id=organization_id
        )
        override_map = {o.flag_name: o for o in overrides}
        flags = [_resolve_flag(name, override_map.get(name)) for name in ALL_FLAG_NAMES]
        return FeatureFlagsResponse(
            organization_id=str(organization_id),
            flags=flags,
        )

    async def get_public_flags(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> PublicFeatureFlagsResponse:
        overrides = await self._repository.list_by_organization(
            session, organization_id=organization_id
        )
        override_map = {o.flag_name: o for o in overrides}
        resolved = {
            name: _resolve_flag(name, override_map.get(name)).enabled for name in ALL_FLAG_NAMES
        }
        return PublicFeatureFlagsResponse(flags=cast(dict[str, bool], resolved))

    async def set_flag(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        flag_name: str,
        enabled: bool,
        reason: str | None,
        overridden_by_user_id: UUID | None,
        allow_operator_only: bool = False,
    ) -> FeatureFlagSetResponse:
        """Raises ``OperatorOnlyFlagError`` for an ``OPERATOR_ONLY_FLAGS`` flag unless
        ``allow_operator_only`` (operator scripts only)."""
        _check_writable(flag_name, allow_operator_only=allow_operator_only)
        override = await self._repository.upsert(
            session,
            organization_id=organization_id,
            flag_name=flag_name,
            enabled=enabled,
            reason=reason,
            overridden_by_user_id=overridden_by_user_id,
        )
        flag_detail = _resolve_flag(flag_name, override)
        return FeatureFlagSetResponse(
            organization_id=str(organization_id),
            flag=flag_detail,
        )

    async def clear_flag(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        flag_name: str,
        allow_operator_only: bool = False,
    ) -> FeatureFlagDeleteResponse:
        _check_writable(flag_name, allow_operator_only=allow_operator_only)
        await self._repository.delete(session, organization_id=organization_id, flag_name=flag_name)
        env_default = _env_default(flag_name)
        return FeatureFlagDeleteResponse(
            organization_id=str(organization_id),
            flag_name=flag_name,
            reverted_to_env_default=True,
            env_default=env_default,
        )

    async def is_enabled(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        flag_name: str,
    ) -> bool:
        overrides = await self.cached_override_map(session, organization_id=organization_id)
        if flag_name in overrides:
            return overrides[flag_name]
        return _env_default(flag_name)

    async def cached_override_map(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> dict[str, bool]:
        """The org's ``{flag_name: enabled}`` overrides, cached under the org scope (R04-05)."""

        async def load() -> dict[str, bool]:
            overrides = await self._repository.list_by_organization(
                session, organization_id=organization_id
            )
            return {override.flag_name: override.enabled for override in overrides}

        return await get_or_load(
            scope=OrgScope(organization_id),
            namespace=NAMESPACE_FEATURE_FLAGS,
            key_id="overrides",
            ttl=settings.cache_ttl_flags_seconds,
            adapter=_OVERRIDE_MAP_ADAPTER,
            loader=load,
        )


def resolve_flag_from_env(flag_name: FeatureFlagName) -> bool:
    """Stateless env-only resolution — no DB, used in guards that run before DB is available."""
    return _env_default(flag_name)
