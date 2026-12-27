"""The admin page: all automations without their content, budget, and switch (AU-12)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.manage import Caller
from app.application.automations.pausing import pause
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.automations.errors import AutomationError
from app.domains.automations.repositories import automations
from app.domains.automations.schemas.api import (
    AdminAutomation,
    AdminAutomationSettings,
    UpdateAdminAutomationSettings,
)
from app.domains.automations.services.budget import budget_of, lock_organization, used_in
from app.domains.automations.services.switches import organization_switch
from app.models.automation import (
    Automation,
    AutomationOrgSettings,
    AutomationRun,
    AutomationStatus,
)
from app.models.automation_result import AutomationResult, AutomationResultKind
from app.models.user import User

_audit = AuditLogService()


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def list_all(
    session: AsyncSession,
    *,
    organization_id: UUID,
    now: datetime,
    limit: int,
    needs_attention: bool = False,
    before: tuple[datetime, UUID] | None = None,
) -> list[tuple[AdminAutomation, datetime]]:
    """Newest first, with the creation time for the cursor."""
    month = (
        select(
            AutomationRun.automation_id,
            func.count().label("runs"),
            func.sum(AutomationRun.cost_usd).label("cost"),
        )
        .where(
            AutomationRun.organization_id == organization_id,
            AutomationRun.created_at >= month_start(now),
        )
        .group_by(AutomationRun.automation_id)
        .subquery()
    )
    query = (
        select(Automation, User.display_name, User.email, month.c.runs, month.c.cost)
        .outerjoin(User, User.id == Automation.owner_id)
        .outerjoin(month, month.c.automation_id == Automation.id)
        .where(
            Automation.organization_id == organization_id,
            Automation.status != AutomationStatus.draft.value,
        )
    )
    if needs_attention:
        query = query.where(
            or_(
                Automation.failure_count > 0,
                (Automation.status == AutomationStatus.paused.value)
                & Automation.pause_reason.not_in(("paused_by_user", "ended", "taken_over")),
            )
        )
    if before is not None:
        at, automation_id = before
        query = query.where(
            or_(
                Automation.created_at < at,
                (Automation.created_at == at) & (Automation.id < automation_id),
            )
        )
    rows = await session.execute(
        query.order_by(Automation.created_at.desc(), Automation.id.desc()).limit(limit)
    )
    return [
        (
            AdminAutomation(
                id=str(row.id),
                name=row.name,
                recipe_key=row.recipe_key,
                owner_id=str(row.owner_id) if row.owner_id else None,
                owner_name=display_name or email,
                status=row.status,
                pause_reason=row.pause_reason,
                last_run_at=row.last_run_at,
                last_outcome=row.last_outcome_code,
                runs_this_month=int(count or 0),
                cost_this_month_usd=round(float(cost or 0), 6),
            ),
            row.created_at,
        )
        for row, display_name, email, count, cost in rows.all()
    ]


async def pause_by_admin(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, now: datetime
) -> None:
    row = await automations.get(
        session, organization_id=caller.organization_id, automation_id=automation_id, lock=True
    )
    if row is None or row.status == AutomationStatus.draft.value:
        raise AutomationError("automation_not_found", "Automation not found", status_code=404)
    await pause(
        session,
        row,
        reason="paused_by_admin",
        now=now,
        actor_id=caller.user_id,
        request_id=caller.request_id,
    )
    await session.commit()


async def read_settings(
    session: AsyncSession, *, organization_id: UUID, now: datetime
) -> AdminAutomationSettings:
    row = (
        await session.execute(
            select(AutomationOrgSettings).where(
                AutomationOrgSettings.organization_id == organization_id
            )
        )
    ).scalar_one_or_none()
    results = await session.execute(
        select(func.count())
        .select_from(AutomationResult)
        .where(
            AutomationResult.organization_id == organization_id,
            AutomationResult.kind != AutomationResultKind.preview.value,
            AutomationResult.created_at >= month_start(now),
        )
    )
    return AdminAutomationSettings(
        enabled=row is None or row.enabled,
        email_allowed=row is None or row.email_allowed,
        monthly_budget_usd=budget_of(row),
        budget_is_default=row is None or row.monthly_budget_usd is None,
        used_this_month_usd=round(used_in(row, now), 6),
        results_this_month=int(results.scalar_one()),
        switch=await organization_switch(session, organization_id=organization_id) or "on",
    )


async def update_settings(
    session: AsyncSession, caller: Caller, payload: UpdateAdminAutomationSettings
) -> None:
    """Turning off keeps everything; after turning on, each one waits for its next time."""
    row = await lock_organization(session, organization_id=caller.organization_id)
    before = (row.enabled, row.email_allowed, row.monthly_budget_usd)
    if payload.enabled is not None:
        row.enabled = payload.enabled
    if payload.email_allowed is not None:
        row.email_allowed = payload.email_allowed
    if payload.use_default_budget:
        row.monthly_budget_usd = None
    elif payload.monthly_budget_usd is not None:
        row.monthly_budget_usd = payload.monthly_budget_usd
    after = (row.enabled, row.email_allowed, row.monthly_budget_usd)
    if after != before:
        if after[2] != before[2]:
            row.budget_warned = None  # the steps of the new amount are told again
        await _audit.record(
            session,
            organization_id=caller.organization_id,
            user_id=caller.user_id,
            action="automation.settings.updated",
            resource_type="automation_settings",
            resource_id=row.id,
            request_id=caller.request_id,
            metadata={
                "enabled": row.enabled,
                "email_allowed": row.email_allowed,
                "monthly_budget_usd": row.monthly_budget_usd,
            },
        )
    await session.commit()
