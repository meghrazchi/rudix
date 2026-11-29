"""Apply a catalogue plan to an organisation's quota policy (plan contract 5.2.6).

A plan writes ``OrgQuotaPolicy.limits`` and ``.stage_limits`` through
``upsert_policy_with_log`` with change note ``billing:<plan_key>``. ``OrgQuotaOverride`` rows
are never touched, so per-organisation exceptions survive plan changes. Writing is skipped
when the policy already matches the plan, so webhook retries and reconciliation do not add
change-log entries.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.plan_catalog import PlanSnapshot
from app.domains.quota.repositories.quota_repository import QuotaRepository
from app.domains.quota.services.quota_service import upsert_policy_with_log

_logger = get_logger("billing.plans")
_quota_repo = QuotaRepository()

CHANGE_NOTE_PREFIX = "billing:"


async def apply_plan_limits(
    session: AsyncSession, *, organization_id: UUID, plan: PlanSnapshot
) -> bool:
    """Write the plan's limits; ``False`` when the policy already holds them."""
    policy = await _quota_repo.get_policy(session, organization_id=organization_id)
    limits = dict(plan.quota_limits)
    stage_limits = dict(plan.stage_limits) if plan.stage_limits is not None else None
    if (
        policy is not None
        and dict(policy.limits or {}) == limits
        and policy.stage_limits == stage_limits
    ):
        return False
    await upsert_policy_with_log(
        session,
        organization_id=organization_id,
        limits=limits,
        updated_by_id=None,
        change_note=f"{CHANGE_NOTE_PREFIX}{plan.plan_key}",
        stage_limits=stage_limits,
    )
    _logger.info(
        "billing.plan.applied", organization_id=str(organization_id), plan_key=plan.plan_key
    )
    return True


async def apply_fallback_plan(session: AsyncSession, *, organization_id: UUID) -> str | None:
    """Apply ``BILLING_FALLBACK_PLAN_KEY``; unset or unknown leaves the limits as they are."""
    plan_key = settings.billing_fallback_plan_key
    if not plan_key:
        return None
    plan = await plan_catalog.get_plan(session, plan_key, include_inactive=True)
    if plan is None:
        _logger.warning(
            "billing.plan.fallback_missing",
            organization_id=str(organization_id),
            plan_key=plan_key,
        )
        return None
    await apply_plan_limits(session, organization_id=organization_id, plan=plan)
    return plan.plan_key
