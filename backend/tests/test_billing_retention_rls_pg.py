"""Billing reconcile attempts and webhook event retention under RLS (1.0.0, B1).

The test role ``rudix`` bypasses RLS, so the SQLite and ``both_dialects`` tests cannot show
whether the beat tasks see their rows when ``DATABASE_MAINTENANCE_URL`` is unset and the
application role (no ``BYPASSRLS``) runs them. ``billing_subscriptions`` and
``billing_webhook_events`` carry the lookup policy (an unset tenant is never denied), so the
attempt mark and the purge must reach every organisation's rows with no tenant bound, under
strict mode, instead of silently matching nothing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.billing import BillingSubscription, BillingWebhookEvent
from app.workers import billing_retention_tasks, billing_tasks
from tests.billing_support import seed_org_user
from tests.conftest import RLS_PROBE_ROLE, RlsProbe

pytestmark = [pytest.mark.requires_postgres, pytest.mark.asyncio]


def _same(session: AsyncSession) -> Any:
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        yield session

    return _session


def _event(received_at: datetime, organization_id: UUID) -> BillingWebhookEvent:
    return BillingWebhookEvent(
        provider="stripe",
        event_id=f"evt_{uuid4().hex[:20]}",
        event_type="customer.subscription.updated",
        event_created_at=received_at,
        organization_id=organization_id,
        status="processed",
        payload_sha256="0" * 64,
        received_at=received_at,
    )


async def _as_probe(probe: RlsProbe) -> None:
    session = probe.session
    await session.execute(
        text(f"GRANT UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await probe.become_probe(organization_id=None, mode="strict")
    await session.commit()
    assert (await session.execute(text("SELECT current_user"))).scalar_one() == RLS_PROBE_ROLE


class _Provider:
    name = "stripe"


async def test_attempt_mark_reaches_every_organisation_without_a_tenant(
    rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = rls_probe_session.session
    now = datetime.now(UTC).replace(microsecond=0)
    orgs = [(await seed_org_user(session))[0] for _ in range(2)]
    session.add_all(
        BillingSubscription(
            organization_id=org.id,
            provider="stripe",
            provider_subscription_id=f"sub_rls_{index}",
            plan_key="team",
            status="active",
            last_synced_at=now - timedelta(hours=3),
        )
        for index, org in enumerate(orgs)
    )
    await session.commit()
    await _as_probe(rls_probe_session)
    monkeypatch.setattr(billing_tasks, "maintenance_session", _same(session))
    monkeypatch.setattr(billing_tasks, "get_payment_provider", lambda: _Provider())
    called: list[str] = []

    async def _reconcile_one(
        provider: Any, organization_id: UUID, subscription_id: str, customer_id: str | None
    ) -> str:
        called.append(subscription_id)
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(billing_tasks, "_reconcile_one", _reconcile_one)

    first = await billing_tasks.reconcile_subscriptions(now)
    second = await billing_tasks.reconcile_subscriptions(now + timedelta(minutes=1))

    assert sorted(called) == ["sub_rls_0", "sub_rls_1"]
    assert (first["due"], second["due"]) == (2, 0)
    await rls_probe_session.become_owner()
    attempted = (
        await session.execute(
            select(BillingSubscription.reconcile_attempted_at)
            .where(BillingSubscription.organization_id.in_([org.id for org in orgs]))
            .execution_options(populate_existing=True)
        )
    ).scalars()
    assert set(attempted) == {now}


async def test_purge_reaches_every_organisation_without_a_tenant(
    rls_probe_session: RlsProbe, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = rls_probe_session.session
    monkeypatch.setattr(billing_retention_tasks, "PURGE_BATCH_SIZE", 2)
    monkeypatch.setattr(billing_retention_tasks, "maintenance_session", _same(session))
    now = datetime.now(UTC)
    retention = timedelta(days=settings.billing_webhook_event_retention_days)
    orgs = [(await seed_org_user(session))[0] for _ in range(2)]
    old = [_event(now - retention - timedelta(days=1), org.id) for org in orgs for _ in range(2)]
    kept = [_event(now - timedelta(minutes=5), org.id) for org in orgs]
    session.add_all([*old, *kept])
    await session.commit()
    await _as_probe(rls_probe_session)

    result = await billing_retention_tasks.purge_webhook_events(now)
    retry = await billing_retention_tasks.purge_webhook_events(now)

    assert (result["purged"], retry["purged"]) == (4, 0)
    await rls_probe_session.become_owner()
    remaining = set(
        (
            await session.execute(
                select(BillingWebhookEvent.event_id).where(
                    BillingWebhookEvent.organization_id.in_([org.id for org in orgs])
                )
            )
        ).scalars()
    )
    assert remaining == {row.event_id for row in kept}
