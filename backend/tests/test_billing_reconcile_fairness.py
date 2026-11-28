"""Billing reconcile fairness and webhook event retention (1.0.0, B1).

- A failed reconcile never moved ``last_synced_at``, so with more than ``BATCH_LIMIT`` (200)
  failing subscriptions the same failing rows filled every batch and a healthy one was never
  reached. The attempt time is now written before the provider call and excludes the row for
  one interval: 250 failing plus 1 healthy subscription reconcile the healthy one within two
  runs.
- ``billing.purge_webhook_events`` deletes event rows older than the retention window in
  batches, idempotently, and a replay of a purged event older than the stored state is still
  ignored.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.metrics import registry
from app.core.settings.billing import BillingSettings, validate_billing
from app.domains.billing.repositories.billing import BillingRepository
from app.models.billing import BillingSubscription, BillingWebhookEvent
from app.workers import billing_retention_tasks, billing_tasks
from tests.billing_support import (
    FakeStripe,
    api_client,  # noqa: F401
    fake_stripe,  # noqa: F401
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_subscription,
)

URL = "/api/v1/billing/webhooks/stripe"


def _fresh(*entities: Any) -> Any:
    return select(*entities).execution_options(populate_existing=True)


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


@pytest.fixture
def same_session(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncSession:
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr(billing_tasks, "maintenance_session", _session)
    monkeypatch.setattr(billing_tasks, "session_factory", _session)
    monkeypatch.setattr(billing_retention_tasks, "maintenance_session", _session)
    return db_session


class _Provider:
    name = "stripe"


async def _seed_subscriptions(
    db_session: AsyncSession, *, failing: int, now: datetime
) -> tuple[str, set[str]]:
    org, _ = await seed_org_user(db_session)
    rows = [
        BillingSubscription(
            organization_id=org.id,
            provider="stripe",
            provider_subscription_id=f"sub_fail_{index:03d}",
            plan_key="team",
            status="active",
            last_synced_at=now - timedelta(hours=3),
        )
        for index in range(failing)
    ]
    # The healthy row was synced most recently, so the 0.9.0 order put it last.
    rows.append(
        BillingSubscription(
            organization_id=org.id,
            provider="stripe",
            provider_subscription_id="sub_healthy",
            plan_key="team",
            status="active",
            last_synced_at=now - timedelta(hours=2),
        )
    )
    db_session.add_all(rows)
    await db_session.commit()
    return "sub_healthy", {row.provider_subscription_id for row in rows[:failing]}


@pytest.mark.asyncio
@pytest.mark.both_dialects
async def test_failing_subscriptions_do_not_starve_a_healthy_one(
    same_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session = same_session
    now = datetime.now(UTC).replace(microsecond=0)
    healthy, failing = await _seed_subscriptions(db_session, failing=250, now=now)
    monkeypatch.setattr(billing_tasks, "get_payment_provider", lambda: _Provider())
    calls: list[list[str]] = []
    attempted_before_call: list[bool] = []

    async def _reconcile_one(
        provider: Any, organization_id: UUID, subscription_id: str, customer_id: str | None
    ) -> str:
        calls[-1].append(subscription_id)
        row = (
            await db_session.execute(
                _fresh(BillingSubscription).where(
                    BillingSubscription.provider_subscription_id == subscription_id
                )
            )
        ).scalar_one()
        attempted_before_call.append(_aware(row.reconcile_attempted_at) is not None)
        if subscription_id in failing:
            raise RuntimeError("provider unavailable")
        row.last_synced_at = datetime.now(UTC)
        await db_session.commit()
        return "processed"

    monkeypatch.setattr(billing_tasks, "_reconcile_one", _reconcile_one)

    runs = []
    for minute in range(3):
        calls.append([])
        runs.append(await billing_tasks.reconcile_subscriptions(now + timedelta(minutes=minute)))

    assert [run["due"] for run in runs] == [200, 51, 0]
    assert healthy not in calls[0]
    assert healthy in calls[1]
    assert runs[1]["results"] == {"processed": 1}
    assert len(set(calls[0]) | set(calls[1])) == 251
    assert all(attempted_before_call)

    # One interval later every failing row is due again, the least recently attempted first.
    later = now + timedelta(seconds=settings.billing_reconcile_interval_seconds, minutes=1)
    calls.append([])
    again = await billing_tasks.reconcile_subscriptions(later)
    assert again["due"] == 200
    assert set(calls[-1]) == set(calls[0])


@pytest.mark.asyncio
@pytest.mark.both_dialects
async def test_attempt_marks_are_written_and_exclude_rows(same_session: AsyncSession) -> None:
    db_session = same_session
    now = datetime.now(UTC).replace(microsecond=0)
    await _seed_subscriptions(db_session, failing=2, now=now)
    repo = BillingRepository()
    cutoff = now - timedelta(hours=1)
    due = await repo.list_due_for_reconcile(db_session, provider="stripe", cutoff=cutoff, limit=10)
    assert [row.provider_subscription_id for row in due][-1] == "sub_healthy"
    marked = await repo.mark_reconcile_attempted(
        db_session, subscription_ids=[due[0].id], attempted_at=now
    )
    assert marked == 1
    assert (
        await repo.mark_reconcile_attempted(db_session, subscription_ids=[], attempted_at=now) == 0
    )
    await db_session.commit()
    remaining = await repo.list_due_for_reconcile(
        db_session, provider="stripe", cutoff=cutoff, limit=10
    )
    assert due[0].id not in {row.id for row in remaining}
    assert len(remaining) == 2


# ── Webhook event retention ───────────────────────────────────────────────────


def _event(received_at: datetime, *, organization_id: UUID | None = None) -> BillingWebhookEvent:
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


def _purged_metric() -> float:
    value = registry.get_sample_value("rudix_billing_webhook_events_purged_total")
    return float(value or 0.0)


@pytest.mark.asyncio
@pytest.mark.both_dialects
async def test_purge_removes_only_old_rows_in_batches_and_is_idempotent(
    same_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_session = same_session
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(billing_retention_tasks, "PURGE_BATCH_SIZE", 2)
    now = datetime.now(UTC)
    retention = timedelta(days=settings.billing_webhook_event_retention_days)
    old = [_event(now - retention - timedelta(days=index + 1)) for index in range(5)]
    kept = [_event(now - retention + timedelta(hours=1)), _event(now - timedelta(minutes=5))]
    db_session.add_all([*old, *kept])
    await db_session.commit()
    kept_ids = {row.event_id for row in kept}
    before = _purged_metric()

    result = await billing_retention_tasks.purge_webhook_events(now)

    assert (result["purged"], result["batches"]) == (5, 3)
    assert _purged_metric() == before + 5
    remaining = set((await db_session.execute(select(BillingWebhookEvent.event_id))).scalars())
    assert remaining == kept_ids
    # A retry (or the next day's run at the same instant) deletes nothing more.
    retry = await billing_retention_tasks.purge_webhook_events(now)
    assert (retry["purged"], retry["batches"]) == (0, 1)
    assert _purged_metric() == before + 5


@pytest.mark.asyncio
async def test_purge_stops_at_the_batch_cap(
    same_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(billing_retention_tasks, "PURGE_BATCH_SIZE", 2)
    monkeypatch.setattr(billing_retention_tasks, "PURGE_MAX_BATCHES", 1)
    now = datetime.now(UTC)
    stale = now - timedelta(days=settings.billing_webhook_event_retention_days + 1)
    same_session.add_all([_event(stale) for _ in range(3)])
    await same_session.commit()
    first = await billing_retention_tasks.purge_webhook_events(now)
    assert (first["purged"], first["batches"]) == (2, 1)
    second = await billing_retention_tasks.purge_webhook_events(now)
    assert second["purged"] == 1
    with pytest.raises(ValueError, match="timezone-aware"):
        await billing_retention_tasks.purge_webhook_events(datetime(2026, 1, 1))


@pytest.mark.asyncio
async def test_replay_of_a_purged_event_older_than_the_stored_state_is_ignored(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(billing_retention_tasks, "maintenance_session", _same(db_session))
    await seed_plans(db_session)
    org, _ = await seed_org_user(db_session)
    await BillingRepository().add_customer(
        db_session, organization_id=org.id, provider="stripe", customer_id="cus_PfakeCustomer"
    )
    await db_session.commit()
    now = datetime.now(UTC)
    old_created = int((now - timedelta(days=120)).timestamp())
    new_created = int((now - timedelta(days=1)).timestamp())
    old_event = make_event(
        "customer.subscription.updated", stripe_subscription(org.id), created=old_created
    )
    newer = make_event(
        "customer.subscription.updated",
        stripe_subscription(org.id, price="price_business_month"),
        created=new_created,
    )
    for event in (old_event, newer):
        body, headers = signed(event)
        assert (await api_client.post(URL, content=body, headers=headers)).status_code == 200
    # The old delivery's row ages out of the retention window and is purged.
    await db_session.execute(
        update(BillingWebhookEvent)
        .where(BillingWebhookEvent.event_id == old_event["id"])
        .values(received_at=now - timedelta(days=120))
    )
    await db_session.commit()
    assert (await billing_retention_tasks.purge_webhook_events(now))["purged"] == 1

    body, headers = signed(old_event)
    replay = await api_client.post(URL, content=body, headers=headers)

    assert replay.status_code == 200
    assert replay.json()["status"] == "ignored"
    sub = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    assert sub.plan_key == "business"
    row = (
        await db_session.execute(
            _fresh(BillingWebhookEvent).where(BillingWebhookEvent.event_id == old_event["id"])
        )
    ).scalar_one()
    assert (row.status, row.error_code) == ("ignored", "stale_event")
    count = (await db_session.execute(select(func.count(BillingWebhookEvent.id)))).scalar_one()
    assert count == 2


def _same(db_session: AsyncSession) -> Any:
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        yield db_session

    return _session


# ── Settings and wiring ───────────────────────────────────────────────────────


def test_retention_setting_bounds_and_tolerance_check() -> None:
    assert BillingSettings().billing_webhook_event_retention_days == 90
    with pytest.raises(ValidationError):
        BillingSettings(billing_webhook_event_retention_days=6)
    base = {
        "billing_checkout_success_path": "/ok",
        "billing_checkout_cancel_path": "/cancel",
        "billing_provider": "none",
    }
    validate_billing(
        SimpleNamespace(  # type: ignore[arg-type]
            **base, billing_webhook_event_retention_days=7, billing_webhook_tolerance_seconds=900
        )
    )
    with pytest.raises(ValueError, match="RETENTION_DAYS must exceed"):
        validate_billing(
            SimpleNamespace(  # type: ignore[arg-type]
                **base,
                billing_webhook_event_retention_days=1,
                billing_webhook_tolerance_seconds=86400,
            )
        )


def test_purge_task_is_registered_routed_and_scheduled(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.celery_app import BEAT_SCHEDULE, INCLUDE, TASK_ROUTES

    assert "app.workers.billing_retention_tasks" in INCLUDE
    assert TASK_ROUTES[billing_retention_tasks.PURGE_TASK]["queue"] == (
        settings.celery_task_default_queue
    )
    entry = BEAT_SCHEDULE["billing-purge-webhook-events"]
    assert entry["task"] == billing_retention_tasks.PURGE_TASK

    seen: list[datetime] = []

    async def _fake(now: datetime) -> dict[str, Any]:
        seen.append(now)
        return {"purged": 0}

    monkeypatch.setattr(billing_retention_tasks, "purge_webhook_events", _fake)
    assert billing_retention_tasks.purge_webhook_events_task.run() == {"purged": 0}
    assert seen and seen[0].tzinfo is not None
