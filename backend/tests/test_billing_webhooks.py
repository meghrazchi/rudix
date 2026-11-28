"""``POST /billing/webhooks/{provider}`` (0.9.0, B1, R09-03): signature, idempotency,
ordering, organisation resolution, failure and retry."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.metrics import registry
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import billing_events
from app.interfaces.http import billing_webhooks
from app.models.billing import BillingInvoice, BillingSubscription, BillingWebhookEvent
from app.models.organization import Organization
from app.models.quotas import OrgQuotaChangeLog, OrgQuotaPolicy
from tests.billing_support import (
    BUSINESS_LIMITS,
    PREVIOUS_SECRET,
    TEAM_LIMITS,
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

URL = "/api/v1/billing/webhooks/stripe"
T1 = 1_767_225_600
T2 = T1 + 60


def _fresh(*entities: Any) -> Any:
    """``select`` that refreshes rows already in the session (the route wrote them)."""
    return select(*entities).execution_options(populate_existing=True)


async def _setup(db_session: AsyncSession, customer: str = "cus_PfakeCustomer") -> Organization:
    await seed_plans(db_session)
    organization, _ = await seed_org_user(db_session)
    await BillingRepository().add_customer(
        db_session, organization_id=organization.id, provider="stripe", customer_id=customer
    )
    await db_session.commit()
    return organization


async def _post(client: AsyncClient, event: dict[str, Any], **kwargs: Any) -> Any:
    body, headers = signed(event, **kwargs)
    return await client.post(URL, content=body, headers=headers)


def _webhook_count(event_type: str, result: str) -> float:
    value = registry.get_sample_value(
        "rudix_billing_webhook_events_total",
        {"provider": "stripe", "event_type": event_type, "result": result},
    )
    return float(value or 0.0)


async def _subscription(db_session: AsyncSession) -> BillingSubscription:
    return (await db_session.execute(_fresh(BillingSubscription))).scalar_one()


async def _event_rows(db_session: AsyncSession) -> list[BillingWebhookEvent]:
    return list((await db_session.execute(_fresh(BillingWebhookEvent))).scalars().all())


@pytest.mark.asyncio
async def test_subscription_created_applies_plan_limits(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    before = _webhook_count("subscription_created", "processed")
    event = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    response = await _post(api_client, event)
    assert response.status_code == 200, response.text
    assert response.json() == {"received": True, "status": "processed"}
    sub = await _subscription(db_session)
    assert (sub.plan_key, sub.status, sub.billing_interval) == ("team", "active", "month")
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == TEAM_LIMITS
    notes = (await db_session.execute(_fresh(OrgQuotaChangeLog.change_note))).scalars().all()
    assert notes == ["billing:team"]
    rows = await _event_rows(db_session)
    assert [(r.status, r.organization_id) for r in rows] == [("processed", org.id)]
    assert len(rows[0].payload_sha256) == 64
    assert _webhook_count("subscription_created", "processed") == before + 1


@pytest.mark.asyncio
async def test_duplicate_delivery_is_an_idempotent_no_op(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    event = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    assert (await _post(api_client, event)).json()["status"] == "processed"
    second = await _post(api_client, event)
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert len(await _event_rows(db_session)) == 1
    count = (await db_session.execute(_fresh(func.count(OrgQuotaChangeLog.id)))).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_old_event_replayed_after_newer_state_is_ignored(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    newer = make_event(
        "customer.subscription.updated",
        stripe_subscription(org.id, price="price_business_month"),
        created=T2,
    )
    older = make_event("customer.subscription.updated", stripe_subscription(org.id), created=T1)
    assert (await _post(api_client, newer)).json()["status"] == "processed"
    replay = await _post(api_client, older)
    assert replay.status_code == 200 and replay.json()["status"] == "ignored"
    sub = await _subscription(db_session)
    assert sub.plan_key == "business"
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == BUSINESS_LIMITS and policy.stage_limits == {"graph_rag": True}
    statuses = {r.event_id: (r.status, r.error_code) for r in await _event_rows(db_session)}
    assert statuses[older["id"]] == ("ignored", "stale_event")


@pytest.mark.asyncio
async def test_out_of_order_created_after_updated_keeps_the_newer_state(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    updated = stripe_subscription(org.id)
    updated["cancel_at_period_end"] = True
    await _post(api_client, make_event("customer.subscription.updated", updated, created=T2))
    created = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    assert (await _post(api_client, created)).json()["status"] == "ignored"
    assert (await _subscription(db_session)).cancel_at_period_end is True


@pytest.mark.asyncio
async def test_unknown_event_type_is_acknowledged_and_ignored(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await _setup(db_session)
    response = await _post(api_client, make_event("charge.refunded", {"id": "ch_1"}, created=T1))
    assert response.status_code == 200 and response.json()["status"] == "ignored"
    rows = await _event_rows(db_session)
    assert [(r.status, r.error_code, r.event_type) for r in rows] == [
        ("ignored", "unhandled_event_type", "charge.refunded")
    ]


@pytest.mark.asyncio
async def test_customer_of_org_a_cannot_change_org_b(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org_a = await _setup(db_session, customer="cus_A")
    org_b, _ = await seed_org_user(db_session)
    # Org A's customer with metadata naming org B: the stored mapping wins -> rejected.
    forged = make_event(
        "customer.subscription.created",
        stripe_subscription(org_b.id, customer="cus_A"),
        created=T1,
    )
    response = await _post(api_client, forged)
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    # A new customer claiming org A, which already has a different customer -> rejected.
    hijack = make_event(
        "customer.subscription.created",
        stripe_subscription(org_a.id, customer="cus_other", sub_id="sub_other"),
        created=T1,
    )
    assert (await _post(api_client, hijack)).json()["status"] == "rejected"
    assert (await db_session.execute(_fresh(BillingSubscription))).scalars().all() == []
    assert (await db_session.execute(_fresh(OrgQuotaPolicy))).scalars().all() == []
    rows = await _event_rows(db_session)
    assert {(r.status, r.error_code, r.organization_id) for r in rows} == {
        ("failed", "org_mismatch", None)
    }


@pytest.mark.asyncio
async def test_invoice_for_other_orgs_subscription_is_rejected(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org_a = await _setup(db_session, customer="cus_A")
    org_b, _ = await seed_org_user(db_session)
    await BillingRepository().add_customer(
        db_session, organization_id=org_b.id, provider="stripe", customer_id="cus_B"
    )
    await db_session.commit()
    await _post(
        api_client,
        make_event(
            "customer.subscription.created",
            stripe_subscription(org_a.id, customer="cus_A"),
            created=T1,
        ),
    )
    # Org B's customer pays an invoice that names org A's subscription.
    invoice = stripe_invoice(org_b.id, customer="cus_B", status="paid")
    response = await _post(api_client, make_event("invoice.paid", invoice, created=T2))
    assert response.json()["status"] == "rejected"
    assert (await db_session.execute(_fresh(BillingInvoice))).scalars().all() == []


@pytest.mark.asyncio
async def test_metadata_only_creates_the_customer_mapping(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await seed_plans(db_session)
    org, _ = await seed_org_user(db_session)
    event = make_event(
        "customer.subscription.created",
        stripe_subscription(org.id, customer="cus_new"),
        created=T1,
    )
    assert (await _post(api_client, event)).json()["status"] == "processed"
    customer = await BillingRepository().get_customer_for_org(db_session, org.id)
    assert customer is not None and customer.provider_customer_id == "cus_new"


@pytest.mark.asyncio
async def test_unresolvable_organisation_is_ignored(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await seed_plans(db_session)
    sub = stripe_subscription("not-a-uuid", customer="cus_unknown")
    response = await _post(api_client, make_event("customer.subscription.created", sub, created=T1))
    assert response.json()["status"] == "ignored"
    missing = stripe_subscription("00000000-0000-0000-0000-000000000001", customer="cus_x")
    response = await _post(
        api_client, make_event("customer.subscription.created", missing, created=T1)
    )
    assert response.json()["status"] == "ignored"
    rows = await _event_rows(db_session)
    assert {r.error_code for r in rows} == {"unresolved_organization"}


@pytest.mark.asyncio
async def test_processing_failure_answers_500_then_retry_succeeds(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await _setup(db_session)
    original = billing_events.apply_subscription_state
    calls = {"n": 0}

    async def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database hiccup with secret detail")
        return await original(*args, **kwargs)

    monkeypatch.setattr(billing_events, "apply_subscription_state", flaky)
    event = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    failed = await _post(api_client, event)
    assert failed.status_code == 500
    assert failed.json()["detail"]["code"] == "webhook_processing_failed"
    assert "secret detail" not in failed.text
    rows = await _event_rows(db_session)
    assert [(r.status, r.error_code) for r in rows] == [("failed", "processing_error")]
    assert (await db_session.execute(_fresh(BillingSubscription))).scalars().all() == []
    retry = await _post(api_client, event)
    assert retry.status_code == 200 and retry.json()["status"] == "processed"
    assert [r.status for r in await _event_rows(db_session)] == ["processed"]
    assert (await _subscription(db_session)).status == "active"


@pytest.mark.asyncio
async def test_provider_failure_during_checkout_event_is_retryable(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    fake_stripe.add_subscription(stripe_subscription(org.id))
    from tests.billing_support import load_fixture

    session_obj = load_fixture("checkout_session", org.id)
    event = make_event("checkout.session.completed", session_obj, created=T1)
    fake_stripe.fail_next = [503, 503, 503]
    failed = await _post(api_client, event)
    assert failed.status_code == 500
    rows = await _event_rows(db_session)
    assert [(r.status, r.error_code) for r in rows] == [("failed", "provider_unavailable")]
    ok = await _post(api_client, event)
    assert ok.status_code == 200 and ok.json()["status"] == "processed"
    sub = await _subscription(db_session)
    assert (sub.provider_subscription_id, sub.plan_key) == ("sub_1PfakeSubscription", "team")


@pytest.mark.asyncio
async def test_signature_and_transport_rejections(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await _setup(db_session)
    event = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    before = _webhook_count("unknown", "invalid_signature")
    bad = await _post(api_client, event, secret="whsec_wrong_placeholder")
    assert bad.status_code == 400 and bad.json()["detail"]["code"] == "invalid_signature"
    assert _webhook_count("unknown", "invalid_signature") == before + 1
    stale = await _post(api_client, event, timestamp=int(time.time()) - 3600)
    assert stale.status_code == 400 and stale.json()["detail"]["code"] == "stale_timestamp"
    unsigned = await api_client.post(URL, content=b"{}")
    assert unsigned.status_code == 400
    for header in (f"t={T1},v1=éé".encode("latin-1"), b"t=\xb2,v1=ab"):
        odd = await api_client.post(URL, content=b"{}", headers={"Stripe-Signature": header})
        assert odd.status_code == 400 and odd.json()["detail"]["code"] == "invalid_signature"
    rotated = await _post(api_client, event, secret=PREVIOUS_SECRET)
    assert rotated.status_code == 200
    monkeypatch.setattr(billing_webhooks, "MAX_WEBHOOK_BYTES", 64)
    too_large = await _post(api_client, event)
    assert too_large.status_code == 413

    async def _chunks() -> AsyncIterator[bytes]:
        yield b"x" * 40
        yield b"y" * 40

    chunked = await api_client.post(URL, content=_chunks())
    assert chunked.status_code == 413
    assert (
        await api_client.post("/api/v1/billing/webhooks/paypal", content=b"{}")
    ).status_code == (404)
    assert len(await _event_rows(db_session)) == 1


@pytest.mark.asyncio
async def test_webhook_route_is_404_without_a_provider(
    api_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    assert settings.billing_provider == "none"
    response = await api_client.post(URL, content=b"{}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "unknown_billing_provider"


@pytest.mark.asyncio
async def test_failed_payment_then_paid_invoice(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    await _post(
        api_client,
        make_event("customer.subscription.created", stripe_subscription(org.id), created=T1),
    )
    failures = (
        registry.get_sample_value("rudix_billing_payment_failures_total", {"provider": "stripe"})
        or 0.0
    )
    open_invoice = stripe_invoice(org.id, status="open")
    await _post(api_client, make_event("invoice.payment_failed", open_invoice, created=T1 + 10))
    sub = await _subscription(db_session)
    assert sub.status == "past_due" and sub.grace_until is not None
    assert (
        registry.get_sample_value("rudix_billing_payment_failures_total", {"provider": "stripe"})
        == failures + 1
    )
    paid = stripe_invoice(org.id, status="paid")
    await _post(api_client, make_event("invoice.paid", paid, created=T1 + 20))
    sub = await _subscription(db_session)
    assert sub.status == "active" and sub.grace_until is None
    # A late "open" finalisation never moves the paid invoice back.
    await _post(api_client, make_event("invoice.finalized", open_invoice, created=T1 + 5))
    invoice = (await db_session.execute(_fresh(BillingInvoice))).scalar_one()
    assert invoice.status == "paid" and invoice.amount_paid_minor == 4900
    assert invoice.hosted_invoice_url == "https://invoice.stripe.com/i/acct_fake/test_fake"


@pytest.mark.asyncio
async def test_invoice_events_never_reopen_an_ended_subscription(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await _setup(db_session)
    sub_obj = stripe_subscription(org.id)
    await _post(api_client, make_event("customer.subscription.created", sub_obj, created=T1))
    await _post(api_client, make_event("customer.subscription.deleted", sub_obj, created=T1 + 10))
    assert (await _subscription(db_session)).status == "canceled"
    late_failure = make_event(
        "invoice.payment_failed",
        {**stripe_invoice(org.id, status="open"), "id": "in_late_open"},
        created=T1 + 20,
    )
    assert (await _post(api_client, late_failure)).status_code == 200
    sub = await _subscription(db_session)
    assert sub.status == "canceled" and sub.grace_until is None
    late_paid = make_event(
        "invoice.paid", {**stripe_invoice(org.id, status="paid"), "id": "in_late_paid"}, created=T2
    )
    assert (await _post(api_client, late_paid)).status_code == 200
    assert (await _subscription(db_session)).status == "canceled"
    invoices = (await db_session.execute(_fresh(BillingInvoice))).scalars().all()
    assert {row.provider_invoice_id for row in invoices} == {"in_late_open", "in_late_paid"}


@pytest.mark.asyncio
async def test_failure_after_a_concurrent_success_keeps_the_event_processed(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    """A delivery that fails after another one finished the event must not mark it failed:
    a later retry would then apply it a second time."""
    from app.domains.billing.providers.stripe.adapter import normalize_event

    org = await _setup(db_session)
    event = make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    assert (await _post(api_client, event)).json()["status"] == "processed"
    await billing_events.mark_failed(
        db_session, normalize_event(event), payload_sha256="0" * 64, error_code="late_failure"
    )
    await db_session.commit()
    assert [(r.status, r.error_code) for r in await _event_rows(db_session)] == [
        ("processed", None)
    ]
    assert (await _post(api_client, event)).json()["status"] == "duplicate"
