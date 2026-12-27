"""What one run spends, and the gate before every model call (AU-08)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.automations.errors import CostLimit, LeaseLost, RunStopped
from app.domains.automations.repositories import runs
from app.domains.automations.services.budget import lock_organization, reserve
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.quota_service import check_quota, increment_quota_usage
from app.models.automation import AutomationRunStatus


def month_clock() -> datetime:
    return datetime.now(tz=UTC)


@dataclass
class Spending:
    organization_id: UUID
    run_id: UUID
    lease: str
    sessions: Callable[[], Any]
    limit_usd: float = field(default_factory=lambda: settings.automation_run_max_cost_usd)
    cost_usd: float = 0.0
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reserved: bool = False

    async def begin(self) -> None:
        """Before every model call. Reserves the most this run may cost the first time.

        One answer makes several calls inside the chat pipeline; the limit is checked between
        answers, so the last one may go over it by its own cost."""
        if self.reserved:
            if self.cost_usd >= self.limit_usd:
                raise CostLimit
            return
        async with self.sessions() as session:
            await self._reserve(session)
        self.reserved = True

    async def _reserve(self, session: AsyncSession) -> None:
        for quota in (QuotaType.automation_runs, QuotaType.tokens):
            checked = await check_quota(
                session, organization_id=self.organization_id, quota_type=quota
            )
            if not checked.allowed:
                raise RunStopped("quota_reached")
        row = await lock_organization(session, organization_id=self.organization_id)
        run = await runs.get(
            session, organization_id=self.organization_id, run_id=self.run_id, lock=True
        )
        if (
            run is None
            or run.lease_owner != self.lease
            or run.status != AutomationRunStatus.running.value
        ):
            raise LeaseLost
        if not reserve(row, run, amount=self.limit_usd, now=month_clock()):
            raise RunStopped("budget_reached")
        await increment_quota_usage(
            session, organization_id=self.organization_id, quota_type=QuotaType.automation_runs
        )
        await session.commit()

    def add(
        self, *, calls: int, input_tokens: int, output_tokens: int, cost_usd: Decimal | None
    ) -> None:
        """A model without a price counts as free; its tokens are still counted."""
        self.calls += calls
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost_usd += float(cost_usd or 0)
