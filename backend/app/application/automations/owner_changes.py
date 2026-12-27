"""Pause what somebody leaves behind, and let an admin take it over (AU-12)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.manage import Caller, forget
from app.application.automations.pausing import pause
from app.application.automations.retention import OWNER_GONE
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.automations.errors import AutomationError
from app.domains.automations.repositories import automations
from app.models.automation import Automation, AutomationStatus

OWNER_LEFT = "owner_left"
_audit = AuditLogService()


async def pause_all_of(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, now: datetime
) -> int:
    """In the transaction that removes or deactivates the member. A run in progress finds
    the automation paused before it saves, and saves nothing."""
    rows = await session.execute(
        select(Automation)
        .where(
            Automation.organization_id == organization_id,
            Automation.owner_id == user_id,
            Automation.status == AutomationStatus.active.value,
        )
        .order_by(Automation.id)
        .with_for_update()
    )
    paused = 0
    for row in rows.scalars().all():
        paused += await pause(session, row, reason=OWNER_LEFT, now=now)
    return paused


async def take_over(
    session: AsyncSession, caller: Caller, automation_id: UUID, *, now: datetime
) -> Automation:
    """The admin becomes the owner. It stays paused with an empty memory, runs with the
    admin's rights from then on, and shows no result of the person before."""
    row = await automations.get(
        session, organization_id=caller.organization_id, automation_id=automation_id, lock=True
    )
    if row is None or row.status == AutomationStatus.draft.value:
        raise AutomationError("automation_not_found", "Automation not found", status_code=404)
    if row.owner_id == caller.user_id:
        raise AutomationError("already_yours", "This is your automation", status_code=409)
    if row.owner_id is not None and row.pause_reason not in OWNER_GONE:
        # Its settings are private while the person is here.
        raise AutomationError(
            "owner_active",
            "Only an automation without its owner can be taken over",
            status_code=409,
        )
    previous = row.owner_id
    row.owner_id, row.pause_reason, row.paused_at = caller.user_id, "taken_over", now
    row.idempotency_key = row.request_hash = None
    row.email_enabled = False
    row.revision += 1
    await forget(session, row)
    row.last_run_at = row.last_outcome_code = None
    await _audit.record(
        session,
        organization_id=caller.organization_id,
        user_id=caller.user_id,
        action="automation.taken_over",
        resource_type="automation",
        resource_id=row.id,
        request_id=caller.request_id,
        metadata={
            "recipe": row.recipe_key,
            "previous_owner_id": str(previous) if previous else None,
        },
    )
    await session.commit()
    return row
