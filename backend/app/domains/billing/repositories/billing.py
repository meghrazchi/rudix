"""Persistence for plans, provider customers, subscriptions, invoices and webhook events.

``billing_customers``, ``billing_subscriptions`` and ``billing_webhook_events`` are RLS
lookup tables (read before a tenant is bound, by the webhook route); ``billing_invoices`` is
strict, so callers bind the tenant before writing invoices.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.billing import (
    BillingCustomer,
    BillingInvoice,
    BillingPlan,
    BillingSubscription,
    BillingWebhookEvent,
)

LIVE_SUBSCRIPTION_STATUSES: frozenset[str] = frozenset(
    {"active", "trialing", "past_due", "unpaid", "incomplete", "paused"}
)
_TERMINAL_SUBSCRIPTION_STATUSES = ("canceled", "incomplete_expired")


class BillingRepository:
    # -- plans ---------------------------------------------------------------

    async def list_plans(self, session: AsyncSession, *, active_only: bool) -> list[BillingPlan]:
        stmt = select(BillingPlan).order_by(BillingPlan.sort_order, BillingPlan.plan_key)
        if active_only:
            stmt = stmt.where(BillingPlan.is_active.is_(True))
        return list((await session.execute(stmt)).scalars().all())

    async def get_plan(self, session: AsyncSession, plan_key: str) -> BillingPlan | None:
        result = await session.execute(select(BillingPlan).where(BillingPlan.plan_key == plan_key))
        return result.scalar_one_or_none()

    async def upsert_plan(self, session: AsyncSession, values: dict[str, Any]) -> BillingPlan:
        plan = await self.get_plan(session, values["plan_key"])
        if plan is None:
            plan = BillingPlan(**values)
            session.add(plan)
        else:
            for key, value in values.items():
                setattr(plan, key, value)
        await session.flush()
        return plan

    # -- customers -----------------------------------------------------------

    async def get_customer_for_org(
        self, session: AsyncSession, organization_id: UUID
    ) -> BillingCustomer | None:
        result = await session.execute(
            select(BillingCustomer).where(BillingCustomer.organization_id == organization_id)
        )
        return result.scalar_one_or_none()

    async def get_customer(
        self, session: AsyncSession, *, provider: str, customer_id: str
    ) -> BillingCustomer | None:
        result = await session.execute(
            select(BillingCustomer).where(
                BillingCustomer.provider == provider,
                BillingCustomer.provider_customer_id == customer_id,
            )
        )
        return result.scalar_one_or_none()

    async def add_customer(
        self, session: AsyncSession, *, organization_id: UUID, provider: str, customer_id: str
    ) -> BillingCustomer:
        """Insert the mapping; a concurrent insert for the organisation wins and is returned."""
        row = BillingCustomer(
            organization_id=organization_id, provider=provider, provider_customer_id=customer_id
        )
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError:
            existing = await self.get_customer_for_org(session, organization_id)
            if existing is None:
                raise
            return existing
        return row

    # -- subscriptions -------------------------------------------------------

    async def get_subscription(
        self, session: AsyncSession, *, provider: str, subscription_id: str
    ) -> BillingSubscription | None:
        result = await session.execute(
            select(BillingSubscription).where(
                BillingSubscription.provider == provider,
                BillingSubscription.provider_subscription_id == subscription_id,
            )
        )
        return result.scalar_one_or_none()

    async def current_subscription(
        self, session: AsyncSession, organization_id: UUID
    ) -> BillingSubscription | None:
        """The newest live subscription, else the newest one of any status."""
        rows = (
            (
                await session.execute(
                    select(BillingSubscription)
                    .where(BillingSubscription.organization_id == organization_id)
                    .order_by(BillingSubscription.created_at.desc(), BillingSubscription.id)
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        live = [row for row in rows if row.status in LIVE_SUBSCRIPTION_STATUSES]
        if live:
            return live[0]
        return rows[0] if rows else None

    async def list_due_for_reconcile(
        self, session: AsyncSession, *, provider: str, cutoff: datetime, limit: int
    ) -> list[BillingSubscription]:
        """Live subscriptions neither synced nor attempted since ``cutoff``, oldest first.

        1.0.0 (B1): a failed attempt does not move ``last_synced_at``, so the attempt time is
        part of both the filter and the order; failing rows wait one interval instead of
        filling every batch.
        """
        attempted = BillingSubscription.reconcile_attempted_at
        synced = BillingSubscription.last_synced_at
        stmt = (
            select(BillingSubscription)
            .where(
                BillingSubscription.provider == provider,
                BillingSubscription.status.not_in(_TERMINAL_SUBSCRIPTION_STATUSES),
                or_(synced.is_(None), synced < cutoff),
                or_(attempted.is_(None), attempted < cutoff),
            )
            .order_by(
                func.coalesce(attempted, synced).asc().nulls_first(),
                BillingSubscription.id.asc(),
            )
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def mark_reconcile_attempted(
        self, session: AsyncSession, *, subscription_ids: list[UUID], attempted_at: datetime
    ) -> int:
        """Record the attempt before the provider is called (1.0.0, B1)."""
        if not subscription_ids:
            return 0
        result = await session.execute(
            update(BillingSubscription)
            .where(BillingSubscription.id.in_(subscription_ids))
            .values(reconcile_attempted_at=attempted_at)
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_grace_expired(
        self,
        session: AsyncSession,
        *,
        now: datetime,
        limit: int,
        after: tuple[datetime, UUID] | None = None,
    ) -> list[BillingSubscription]:
        """One keyset page ordered by ``(grace_until, id)``; ``after`` is the last row seen."""
        conditions = [
            BillingSubscription.status.in_(("past_due", "unpaid")),
            BillingSubscription.grace_until.is_not(None),
            BillingSubscription.grace_until <= now,
        ]
        if after is not None:
            conditions.append(
                or_(
                    BillingSubscription.grace_until > after[0],
                    and_(
                        BillingSubscription.grace_until == after[0],
                        BillingSubscription.id > after[1],
                    ),
                )
            )
        stmt = (
            select(BillingSubscription)
            .where(and_(*conditions))
            .order_by(BillingSubscription.grace_until.asc(), BillingSubscription.id.asc())
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    # -- invoices ------------------------------------------------------------

    async def get_invoice(
        self, session: AsyncSession, *, provider: str, invoice_id: str
    ) -> BillingInvoice | None:
        result = await session.execute(
            select(BillingInvoice).where(
                BillingInvoice.provider == provider,
                BillingInvoice.provider_invoice_id == invoice_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_invoices(
        self, session: AsyncSession, organization_id: UUID, *, limit: int
    ) -> list[BillingInvoice]:
        stmt = (
            select(BillingInvoice)
            .where(BillingInvoice.organization_id == organization_id)
            .order_by(BillingInvoice.issued_at.desc().nulls_last(), BillingInvoice.id)
            .limit(limit)
        )
        return list((await session.execute(stmt)).scalars().all())

    # -- webhook events ------------------------------------------------------

    async def get_event(
        self, session: AsyncSession, *, provider: str, event_id: str, for_update: bool = False
    ) -> BillingWebhookEvent | None:
        """``for_update`` locks the row (Postgres) so concurrent retries apply it once."""
        stmt = select(BillingWebhookEvent).where(
            BillingWebhookEvent.provider == provider,
            BillingWebhookEvent.event_id == event_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def insert_event(
        self, session: AsyncSession, row: BillingWebhookEvent
    ) -> BillingWebhookEvent | None:
        """Insert the event row; ``None`` when ``(provider, event_id)`` already exists."""
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError:
            return None
        return row

    async def purge_events_before(
        self, session: AsyncSession, *, cutoff: datetime, limit: int
    ) -> int:
        """Delete up to ``limit`` webhook event rows received before ``cutoff`` (1.0.0, B1).

        Oldest first, by the ``received_at`` index; the caller commits each batch.
        """
        ids = (
            (
                await session.execute(
                    select(BillingWebhookEvent.id)
                    .where(BillingWebhookEvent.received_at < cutoff)
                    .order_by(BillingWebhookEvent.received_at.asc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if not ids:
            return 0
        result = await session.execute(
            delete(BillingWebhookEvent)
            .where(BillingWebhookEvent.id.in_(list(ids)))
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)
