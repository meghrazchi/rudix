from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.repositories.governance import GovernancePolicyRepository
from app.domains.agents.repositories.agent_policy import (
    AgentToolPolicyRepository,
    to_org_tool_override,
)
from app.domains.agents.schemas.agent_policy import (
    AgentPolicyResponse,
    DefaultRunBudget,
    EffectivePolicyResponse,
    OrgBudgetPolicySummary,
    ToolPolicyOverrideState,
    ToolPolicyUpsertRequest,
    ToolPolicyUpsertResponse,
)
from app.domains.agents.schemas.agent_tools import ToolSpec
from app.domains.agents.services.tool_input_schemas import input_schema_for
from app.domains.agents.services.tool_policy_overrides import (
    effective_approval,
    effective_roles,
    loosening_reason,
)
from app.domains.agents.services.tool_registry import build_default_tool_specs
from app.domains.agents.services.tool_selector import provider_tool, spec_tokens
from app.domains.chat.services.tool_orchestrator import CHAT_TOOL_CAPABILITIES
from app.models.agent import AgentRun
from app.models.agent_policy import AgentToolPolicyOverride

CHAT_CAPABILITY_NAMES: frozenset[str] = frozenset(cap.name for cap in CHAT_TOOL_CAPABILITIES)


def _spec_tokens(spec: ToolSpec) -> int | None:
    """Estimated tokens of ``spec`` as the tool loop sends it; None without an input schema."""
    schema = input_schema_for(spec.name)
    if schema is None:
        return None
    return spec_tokens(provider_tool(spec, schema))


def _default_run_budget() -> DefaultRunBudget:
    return DefaultRunBudget(
        runtime_mode=settings.agent_runtime_mode,
        max_steps=settings.agent_max_steps,
        max_tool_calls_per_run=settings.agent_tool_max_calls_per_run,
        max_total_tokens=settings.agent_run_max_total_tokens,
        max_total_cost_usd=float(settings.agent_run_max_cost_usd),
        tool_spec_max_tokens=settings.agent_tool_spec_max_tokens,
    )


class AgentPolicyService:
    def __init__(
        self,
        *,
        tool_policy_repository: AgentToolPolicyRepository | None = None,
        governance_repository: GovernancePolicyRepository | None = None,
        tool_specs: tuple[ToolSpec, ...] | None = None,
    ) -> None:
        self._tool_policy_repo = tool_policy_repository or AgentToolPolicyRepository()
        self._governance_repo = governance_repository or GovernancePolicyRepository()
        self._tool_specs = tool_specs or build_default_tool_specs(
            max_calls_per_run=settings.agent_tool_max_calls_per_run,
            max_input_bytes=settings.agent_tool_max_input_bytes,
            max_output_bytes=settings.agent_tool_max_output_bytes,
            timeout_ms=settings.agent_tool_timeout_ms,
        )
        self._spec_by_name = {spec.name: spec for spec in self._tool_specs}

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    async def get_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> AgentPolicyResponse:
        overrides = await self._tool_policy_repo.list_by_organization(
            session, organization_id=organization_id
        )
        override_by_name = {o.tool_name: o for o in overrides}
        governance = await self._governance_repo.get_by_organization(
            session, organization_id=organization_id
        )

        org_budget = _budget_from_governance(governance)
        tool_overrides = [to_org_tool_override(o) for o in overrides]
        resolved = [
            self._resolve_tool_state(spec, override_by_name.get(spec.name))
            for spec in sorted(self._tool_specs, key=lambda s: s.name)
        ]

        policy_updated_at: datetime | None = None
        if overrides:
            policy_updated_at = max(o.updated_at for o in overrides if o.updated_at)

        return AgentPolicyResponse(
            organization_id=str(organization_id),
            org_budget=org_budget,
            tool_overrides=tool_overrides,
            resolved_tools=resolved,
            policy_updated_at=policy_updated_at,
            default_run_budget=_default_run_budget(),
        )

    async def get_effective_policy_for_run(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run: AgentRun,
    ) -> EffectivePolicyResponse:
        snapshot = run.policy_snapshot_json or {}
        overrides = await self._tool_policy_repo.list_by_organization(
            session, organization_id=organization_id
        )
        override_by_name = {o.tool_name: o for o in overrides}
        governance = await self._governance_repo.get_by_organization(
            session, organization_id=organization_id
        )

        resolved = [
            self._resolve_tool_state(spec, override_by_name.get(spec.name))
            for spec in sorted(self._tool_specs, key=lambda s: s.name)
        ]

        snapshot_at_str: str | None = (
            snapshot.get("recorded_at") if isinstance(snapshot, dict) else None
        )
        snapshot_at: datetime | None = None
        if snapshot_at_str:
            try:
                snapshot_at = datetime.fromisoformat(snapshot_at_str)
            except ValueError:
                pass

        return EffectivePolicyResponse(
            run_id=str(run.id),
            organization_id=str(organization_id),
            snapshot=snapshot if snapshot else None,
            resolved_tools=resolved,
            org_budget=_budget_from_governance(governance),
            snapshot_recorded_at=snapshot_at,
        )

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    async def upsert_tool_override(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        tool_name: str,
        updated_by_user_id: UUID,
        request: ToolPolicyUpsertRequest,
    ) -> ToolPolicyUpsertResponse:
        # R13-05: chat capabilities (F342) take overrides too; the chat pipeline applies them.
        if tool_name not in self._spec_by_name and tool_name not in CHAT_CAPABILITY_NAMES:
            raise ValueError(f"Unknown tool: {tool_name!r}")
        spec = self._spec_by_name.get(tool_name)
        # R13-05: overrides only tighten a side-effect tool's approval and roles.
        reason = (
            loosening_reason(
                spec,
                approval_required=request.approval_required,
                required_roles=request.required_roles,
            )
            if spec is not None
            else None
        )
        if reason is not None:
            raise ValueError(reason)

        override = await self._tool_policy_repo.upsert(
            session,
            organization_id=organization_id,
            tool_name=tool_name,
            updated_by_user_id=updated_by_user_id,
            enabled=request.enabled,
            approval_required=request.approval_required,
            required_roles=request.required_roles,
            max_calls_per_run=request.max_calls_per_run,
            max_input_bytes=request.max_input_bytes,
            max_output_bytes=request.max_output_bytes,
            timeout_ms=request.timeout_ms,
            max_retry_attempts=request.max_retry_attempts,
        )
        return ToolPolicyUpsertResponse(
            organization_id=str(organization_id),
            override=to_org_tool_override(override),
            audit_recorded=False,
            enforcement="enforced" if spec is not None else "advisory",
        )

    async def delete_tool_override(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        tool_name: str,
    ) -> bool:
        return await self._tool_policy_repo.delete_by_tool(
            session, organization_id=organization_id, tool_name=tool_name
        )

    # ------------------------------------------------------------------
    # Policy enforcement
    # ------------------------------------------------------------------

    def check_tool_allowed(
        self,
        tool_name: str,
        override: AgentToolPolicyOverride | None,
        allowed_tool_names: list[str],
    ) -> bool:
        """Return False if the tool is disabled by org governance or per-tool override."""
        if allowed_tool_names and tool_name not in allowed_tool_names:
            return False
        if override is not None and not override.enabled:
            return False
        return True

    def is_run_over_budget(
        self,
        run: AgentRun,
        *,
        org_max_steps: int | None,
        org_max_tool_calls: int | None,
        org_max_total_cost_usd: Decimal | None,
    ) -> tuple[bool, str]:
        """Return (exceeded, reason) for mid-run budget enforcement."""
        budget: dict[str, Any] = run.budget_json or {}
        costs: dict[str, Any] = run.costs_json or {}

        steps_taken: int = costs.get("steps_taken", 0) or 0
        tool_calls_made: int = costs.get("tool_calls_made", 0) or 0
        total_cost_usd_raw = costs.get("total_cost_usd", 0)
        try:
            total_cost_usd: Decimal = Decimal(str(total_cost_usd_raw))
        except Exception:
            total_cost_usd = Decimal("0")

        run_max_steps: int | None = run.max_steps or budget.get("max_steps")
        effective_max_steps = _min_non_none(run_max_steps, org_max_steps)
        if effective_max_steps is not None and steps_taken >= effective_max_steps:
            return (
                True,
                f"Budget exceeded: steps_taken={steps_taken} >= max_steps={effective_max_steps}",
            )

        run_max_tool_calls: int | None = budget.get("max_tool_calls")
        effective_max_tool_calls = _min_non_none(run_max_tool_calls, org_max_tool_calls)
        if effective_max_tool_calls is not None and tool_calls_made >= effective_max_tool_calls:
            return (
                True,
                f"Budget exceeded: tool_calls_made={tool_calls_made} >= max_tool_calls={effective_max_tool_calls}",
            )

        run_max_cost_raw = budget.get("max_total_cost_usd")
        run_max_cost: Decimal | None = None
        if run_max_cost_raw is not None:
            try:
                run_max_cost = Decimal(str(run_max_cost_raw))
            except Exception:
                pass
        effective_max_cost = _decimal_min_non_none(run_max_cost, org_max_total_cost_usd)
        if effective_max_cost is not None and total_cost_usd >= effective_max_cost:
            return (
                True,
                f"Budget exceeded: total_cost_usd={total_cost_usd} >= max_total_cost_usd={effective_max_cost}",
            )

        return False, ""

    def build_policy_snapshot(
        self,
        *,
        org_budget: OrgBudgetPolicySummary,
        resolved_tools: list[ToolPolicyOverrideState],
    ) -> dict[str, Any]:
        return {
            "recorded_at": datetime.now(tz=UTC).isoformat(),
            "org_budget": org_budget.model_dump(),
            "resolved_tools": [t.model_dump() for t in resolved_tools],
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_tool_state(
        self,
        spec: ToolSpec,
        override: AgentToolPolicyOverride | None,
    ) -> ToolPolicyOverrideState:
        tokens = _spec_tokens(spec)
        within = None if tokens is None else tokens <= settings.agent_tool_spec_max_tokens
        if override is None:
            return ToolPolicyOverrideState(
                spec_tokens=tokens,
                within_spec_budget=within,
                tool_name=spec.name,
                enabled=True,
                approval_required=spec.approval_required,
                required_roles=list(spec.required_roles),
                max_calls_per_run=spec.budget.max_calls_per_run,
                max_input_bytes=spec.budget.max_input_bytes,
                max_output_bytes=spec.budget.max_output_bytes,
                timeout_ms=spec.budget.timeout_ms,
                max_retry_attempts=spec.budget.max_retry_attempts,
                is_overridden=False,
            )

        is_overridden = True
        return ToolPolicyOverrideState(
            spec_tokens=tokens,
            within_spec_budget=within,
            tool_name=spec.name,
            enabled=override.enabled,
            approval_required=effective_approval(spec, override.approval_required),
            required_roles=effective_roles(spec, override.required_roles_json),
            max_calls_per_run=(
                override.max_calls_per_run
                if override.max_calls_per_run is not None
                else spec.budget.max_calls_per_run
            ),
            max_input_bytes=(
                override.max_input_bytes
                if override.max_input_bytes is not None
                else spec.budget.max_input_bytes
            ),
            max_output_bytes=(
                override.max_output_bytes
                if override.max_output_bytes is not None
                else spec.budget.max_output_bytes
            ),
            timeout_ms=override.timeout_ms
            if override.timeout_ms is not None
            else spec.budget.timeout_ms,
            max_retry_attempts=(
                override.max_retry_attempts
                if override.max_retry_attempts is not None
                else spec.budget.max_retry_attempts
            ),
            is_overridden=is_overridden,
        )


# ------------------------------------------------------------------
# Module-level helpers
# ------------------------------------------------------------------


def _budget_from_governance(governance: Any) -> OrgBudgetPolicySummary:
    if governance is None:
        return OrgBudgetPolicySummary()
    return OrgBudgetPolicySummary(
        max_steps=governance.max_steps,
        max_tool_calls_per_run=governance.max_tool_calls_per_run,
        max_tool_timeout_ms=governance.max_tool_timeout_ms,
        max_tool_input_bytes=governance.max_tool_input_bytes,
        max_tool_output_bytes=governance.max_tool_output_bytes,
        max_tool_retry_attempts=governance.max_tool_retry_attempts,
        max_total_tokens=governance.max_total_tokens,
        max_total_cost_usd=float(governance.max_total_cost_usd)
        if governance.max_total_cost_usd is not None
        else None,
    )


def _min_non_none(a: int | None, b: int | None) -> int | None:
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def _decimal_min_non_none(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)
