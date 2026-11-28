"""No database transaction is open while Rudix waits on the payment provider (0.9.0, B1).

A provider call can last ``BILLING_PROVIDER_TIMEOUT_SECONDS`` per attempt with retries; an
open transaction would hold a pooled connection, and in the webhook route the unique
``billing_webhook_events`` entry, for that long. ``FakeStripe.on_request`` records whether
the shared test session was inside a transaction when each provider request was sent.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.tenant_context import bind_session_tenant
from app.domains.billing.services.provider_calls import release_before_provider_call
from app.models.billing import BillingSubscription
from app.workers import billing_tasks
from tests.billing_support import (
    FakeStripe,
    api_client,  # noqa: F401
    auth_headers,
    fake_stripe,  # noqa: F401
    load_fixture,
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_invoice,
)

API = "/api/v1/billing"
T1 = 1_767_225_600


def _unbind(db_session: AsyncSession) -> None:
    db_session.info.pop("enforce_tenant_guard", None)
    bind_session_tenant(db_session, None)


@pytest.mark.asyncio
async def test_release_commits_only_an_open_transaction(db_session: AsyncSession) -> None:
    await release_before_provider_call(db_session)  # nothing open: a no-op
    await db_session.execute(select(BillingSubscription.id))
    assert db_session.in_transaction()
    await release_before_provider_call(db_session)
    assert not db_session.in_transaction()


@pytest.mark.asyncio
async def test_no_transaction_is_open_during_any_provider_call(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[str, str, bool]] = []

    def _observe(request: httpx.Request) -> None:
        seen.append((request.method, request.url.path, db_session.in_transaction()))

    await seed_plans(db_session)
    org, user = await seed_org_user(db_session)
    await db_session.commit()
    headers = auth_headers(user, org)
    fake_stripe.on_request = _observe
    key = {"Idempotency-Key": "provider-call-0001"}

    # Checkout: customer create, then the hosted session.
    checkout = await api_client.post(
        f"{API}/checkout-session",
        json={"plan_key": "team", "interval": "month"},
        headers={
            **headers,
            **key,
        },
    )
    assert checkout.status_code == 200, checkout.text
    # Webhook: the completed checkout's subscription is fetched before any database work.
    customer_id = next(iter(fake_stripe.customers))
    session_obj = {**load_fixture("checkout_session", org.id), "customer": customer_id}
    sub = load_fixture("subscription", org.id)
    sub["customer"] = customer_id
    fake_stripe.add_subscription(sub)
    _unbind(db_session)
    body, sig = signed(make_event("checkout.session.completed", session_obj, created=T1))
    webhook = await api_client.post(f"{API}/webhooks/stripe", content=body, headers=sig)
    assert webhook.json()["status"] == "processed", webhook.text

    for path, payload in (
        ("subscription/preview-change", {"plan_key": "business", "interval": "month"}),
        ("subscription/change", {"plan_key": "business", "interval": "month"}),
    ):
        response = await api_client.post(f"{API}/{path}", json=payload, headers={**headers, **key})
        assert response.status_code == 200, (path, response.text)
    for path in ("subscription/cancel", "subscription/resume", "portal-session"):
        response = await api_client.post(f"{API}/{path}", headers=headers)
        assert response.status_code == 200, (path, response.text)
    assert (await api_client.get(f"{API}/contact", headers=headers)).status_code == 200
    patched = await api_client.patch(f"{API}/contact", json={"name": "Acme"}, headers=headers)
    assert patched.status_code == 200

    # Reconciliation: subscription and invoices are fetched before the session opens.
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        # Like a real session's exit, leaving the block ends its transaction.
        yield db_session
        await db_session.commit()

    monkeypatch.setattr(billing_tasks, "maintenance_session", _session)
    monkeypatch.setattr(billing_tasks, "session_factory", _session)
    fake_stripe.invoices = [stripe_invoice(org.id, customer=customer_id)]
    await db_session.execute(
        update(BillingSubscription).values(last_synced_at=datetime.now(UTC) - timedelta(hours=2))
    )
    await db_session.commit()
    _unbind(db_session)
    result = await billing_tasks.reconcile_subscriptions(datetime.now(UTC))
    assert result["failed"] == 0 and result["due"] == 1

    paths = {(method, path.split("/")[2]) for method, path, _ in seen}
    assert {
        ("POST", "customers"),
        ("POST", "checkout"),
        ("GET", "subscriptions"),
        ("POST", "subscriptions"),
        ("GET", "invoices"),
        ("POST", "billing_portal"),
        ("GET", "customers"),
    } <= paths
    assert [call for call in seen if call[2]] == []
