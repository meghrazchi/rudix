"""Billing beat tasks (0.9.0, B1, R09-03): reconciliation and their Celery wiring."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.metrics import registry
from app.domains.billing.repositories.billing import BillingRepository
from app.models.billing import BillingInvoice, BillingSubscription, BillingWebhookEvent
from app.models.quotas import OrgQuotaChangeLog, OrgQuotaPolicy
from app.workers import billing_tasks
from tests.billing_support import (
    BUSINESS_LIMITS,
    FakeStripe,
    api_client,  # noqa: F401
    fake_stripe,  # noqa: F401
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_invoice,
    stripe_subscription,
)

T1 = 1_767_225_600
DATE_HEADER = "Thu, 01 Jan 2026 00:10:00 GMT"
OBSERVED = datetime(2026, 1, 1, 0, 10, tzinfo=UTC)


def _fresh(*entities: Any) -> Any:
    return select(*entities).execution_options(populate_existing=True)


def _runs(result: str) -> float:
    value = registry.get_sample_value("rudix_billing_reconcile_runs_total", {"result": result})
    return float(value or 0.0)


@pytest.fixture
def same_session(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncSession:
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr(billing_tasks, "maintenance_session", _session)
    monkeypatch.setattr(billing_tasks, "session_factory", _session)
    return db_session


async def _subscribed(client: AsyncClient, fake: FakeStripe, db_session: AsyncSession) -> Any:
    await seed_plans(db_session)
    org, _ = await seed_org_user(db_session)
    await BillingRepository().add_customer(
        db_session, organization_id=org.id, provider="stripe", customer_id="cus_PfakeCustomer"
    )
    await db_session.commit()
    sub = fake.add_subscription(stripe_subscription(org.id))
    body, headers = signed(make_event("customer.subscription.created", sub, created=T1))
    response = await client.post("/api/v1/billing/webhooks/stripe", content=body, headers=headers)
    assert response.json()["status"] == "processed"
    return org


async def _age_sync(db_session: AsyncSession, hours: int = 2) -> None:
    # Time passes for both the last sync and the last attempt (1.0.0: an attempt within the
    # interval keeps a subscription out of the due queue).
    aged = datetime.now(UTC) - timedelta(hours=hours)
    await db_session.execute(
        update(BillingSubscription).values(last_synced_at=aged, reconcile_attempted_at=aged)
    )
    await db_session.commit()


@pytest.mark.asyncio
async def test_reconcile_is_a_no_op_without_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    before = _runs("skipped")
    assert await billing_tasks.reconcile_subscriptions(datetime.now(UTC)) == {"skipped": True}
    assert _runs("skipped") == before + 1


@pytest.mark.asyncio
async def test_reconcile_repairs_drift_and_syncs_invoices_idempotently(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    same_session: AsyncSession,
) -> None:
    db_session = same_session
    org = await _subscribed(api_client, fake_stripe, db_session)
    # A missed webhook: the provider moved the subscription to Business.
    drifted = fake_stripe.subscriptions["sub_1PfakeSubscription"]
    drifted["items"]["data"][0]["price"]["id"] = "price_business_month"
    fake_stripe.invoices = [stripe_invoice(org.id)]
    fake_stripe.date_header = DATE_HEADER
    now = datetime.now(UTC)
    fresh = await billing_tasks.reconcile_subscriptions(now)
    assert fresh["due"] == 0  # synced by the webhook just now
    await _age_sync(db_session)
    before = _runs("success")
    result = await billing_tasks.reconcile_subscriptions(now)
    assert result == {"due": 1, "failed": 0, "results": {"processed": 1}, "result": "success"}
    assert _runs("success") == before + 1
    sub = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    assert sub.plan_key == "business"
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == BUSINESS_LIMITS
    invoice = (await db_session.execute(_fresh(BillingInvoice))).scalar_one()
    assert (invoice.status, invoice.organization_id) == ("paid", org.id)
    event_ids = (await db_session.execute(select(BillingWebhookEvent.event_id))).scalars().all()
    assert f"reconcile:sub_1PfakeSubscription:{int(OBSERVED.timestamp())}" in event_ids

    await _age_sync(db_session)
    again = await billing_tasks.reconcile_subscriptions(now)
    assert again["results"] == {"duplicate": 1}
    notes = (await db_session.execute(select(OrgQuotaChangeLog.change_note))).scalars().all()
    assert notes == ["billing:team", "billing:business"]
    invoices = (await db_session.execute(select(func.count(BillingInvoice.id)))).scalar_one()
    assert invoices == 1


@pytest.mark.asyncio
async def test_reconcile_counts_failures_and_skips_ended_subscriptions(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    same_session: AsyncSession,
) -> None:
    db_session = same_session
    await _subscribed(api_client, fake_stripe, db_session)
    await _age_sync(db_session)
    fake_stripe.fail_next = [503, 503, 503]
    before = _runs("failed")
    result = await billing_tasks.reconcile_subscriptions(datetime.now(UTC))
    assert (result["due"], result["failed"], result["result"]) == (1, 1, "failed")
    assert _runs("failed") == before + 1
    await db_session.execute(update(BillingSubscription).values(status="canceled"))
    await db_session.commit()
    assert (await billing_tasks.reconcile_subscriptions(datetime.now(UTC)))["due"] == 0


@pytest.mark.asyncio
async def test_reconcile_rejects_a_subscription_moved_to_another_org(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    same_session: AsyncSession,
) -> None:
    db_session = same_session
    await _subscribed(api_client, fake_stripe, db_session)
    other, _ = await seed_org_user(db_session)
    sub = fake_stripe.subscriptions["sub_1PfakeSubscription"]
    sub["customer"] = "cus_someone_else"
    await BillingRepository().add_customer(
        db_session, organization_id=other.id, provider="stripe", customer_id="cus_someone_else"
    )
    await db_session.commit()
    await _age_sync(db_session)
    result = await billing_tasks.reconcile_subscriptions(datetime.now(UTC))
    assert result["results"] == {"rejected": 1}


def test_billing_tasks_are_registered_routed_and_scheduled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.celery_app import BEAT_SCHEDULE, INCLUDE, TASK_ROUTES

    assert "app.workers.billing_tasks" in INCLUDE
    for name in (billing_tasks.RECONCILE_TASK, billing_tasks.ENFORCE_GRACE_TASK):
        assert TASK_ROUTES[name]["queue"] == settings.celery_task_default_queue
    schedules = {entry["task"]: entry["schedule"] for entry in BEAT_SCHEDULE.values()}
    assert schedules[billing_tasks.RECONCILE_TASK] == settings.billing_reconcile_interval_seconds
    assert billing_tasks.ENFORCE_GRACE_TASK in schedules

    seen: list[datetime] = []

    async def _fake(now: datetime) -> dict[str, Any]:
        seen.append(now)
        return {"ok": True}

    monkeypatch.setattr(billing_tasks, "reconcile_subscriptions", _fake)
    monkeypatch.setattr(billing_tasks, "enforce_grace_periods", _fake)
    assert billing_tasks.reconcile_subscriptions_task.run() == {"ok": True}
    assert billing_tasks.enforce_grace_periods_task.run() == {"ok": True}
    assert len(seen) == 2 and all(now.tzinfo is not None for now in seen)


@pytest.mark.asyncio
async def test_grace_enforcement_survives_a_failing_subscription(
    same_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _boom(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError("boom")

    async def _ids(now: datetime) -> list[Any]:
        return ["x"]

    monkeypatch.setattr(billing_tasks, "_grace_expired", _ids)
    monkeypatch.setattr(billing_tasks, "_enforce_one", _boom)
    assert await billing_tasks.enforce_grace_periods(datetime.now(UTC)) == {
        "expired": 1,
        "enforced": 0,
    }


@pytest.mark.asyncio
async def test_grace_listing_pages_past_already_enforced_rows(
    same_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Enforced rows stay past_due; a newer expiry behind a full page is still listed."""
    monkeypatch.setattr(billing_tasks, "BATCH_LIMIT", 2)
    org, _ = await seed_org_user(same_session)
    now = datetime.now(UTC)
    tied = now - timedelta(days=3)
    graces = [tied, tied, tied, now - timedelta(days=1), now + timedelta(days=1)]
    rows = [
        BillingSubscription(
            organization_id=org.id,
            provider="stripe",
            provider_subscription_id=f"sub_page_{index}",
            plan_key="team",
            status="past_due",
            grace_until=grace,
        )
        for index, grace in enumerate(graces)
    ]
    same_session.add_all(rows)
    await same_session.commit()

    listed = await billing_tasks._grace_expired(now)

    expected = sorted((row for row in rows[:4]), key=lambda row: (row.grace_until, row.id))
    assert listed == [row.id for row in expected]
    assert len(set(listed)) == 4
