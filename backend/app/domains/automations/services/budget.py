"""The monthly budget of an organization (AU-08).

A run reserves its largest possible cost before its first model call and gives back what it
did not use. Reservation and correction hold the organization's settings row, so parallel runs
cannot pass the budget together. The amounts live on that row, not on the runs: deleting an
automation does not give its money back.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.automation import AutomationOrgSettings, AutomationRun

# Float sums drift by less than this; it is not money anybody would notice.
_TOLERANCE = 1e-9


def month_of(now: datetime) -> str:
    return f"{now:%Y-%m}"


async def lock_organization(
    session: AsyncSession, *, organization_id: UUID
) -> AutomationOrgSettings:
    """The settings row of the organization, held until the transaction ends.

    Taken first by everything that also locks runs or automations, so nobody deadlocks."""
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    await session.execute(
        insert(AutomationOrgSettings)
        .values(organization_id=organization_id)
        .on_conflict_do_nothing(index_elements=["organization_id"])
    )
    row: AutomationOrgSettings = (
        await session.execute(
            select(AutomationOrgSettings)
            .where(AutomationOrgSettings.organization_id == organization_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    return row


def budget_of(row: AutomationOrgSettings | None) -> float:
    if row is None or row.monthly_budget_usd is None:
        return settings.automation_org_monthly_budget_usd
    return row.monthly_budget_usd


def used_in(row: AutomationOrgSettings | None, now: datetime) -> float:
    return row.budget_used_usd if row is not None and row.budget_month == month_of(now) else 0.0


def run_limit(max_cost_usd: float | None) -> float:
    """The most one run may cost: the person's own limit never raises the general one."""
    limit = settings.automation_run_max_cost_usd
    return limit if max_cost_usd is None else min(limit, max_cost_usd)


def reserve(
    row: AutomationOrgSettings, run: AutomationRun, *, amount: float, now: datetime
) -> bool:
    """Set ``amount`` aside for the run; ``False`` when the budget does not allow it."""
    used = used_in(row, now)
    if used + amount > budget_of(row) + _TOLERANCE:
        return False
    row.budget_month, row.budget_used_usd = month_of(now), used + amount
    run.cost_reserved_usd = amount
    return True


def settle(row: AutomationOrgSettings, run: AutomationRun, *, spent: float, now: datetime) -> None:
    """Replace the reservation by the real cost of this attempt."""
    if row.budget_month == month_of(now):
        row.budget_used_usd = max(0.0, row.budget_used_usd - run.cost_reserved_usd + spent)
    else:  # a new month began meanwhile; the reservation belongs to the old one
        row.budget_month, row.budget_used_usd = month_of(now), spent
    run.cost_reserved_usd = 0.0
    run.cost_usd += spent


def charge(row: AutomationOrgSettings, *, spent: float, now: datetime) -> None:
    """Add the cost of a call outside a run, such as reading a sentence."""
    row.budget_month, row.budget_used_usd = month_of(now), used_in(row, now) + spent
