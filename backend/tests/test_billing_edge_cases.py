"""Edge paths of the payment code (0.9.0, B1, R09-03): races, mismatches, stale invoice
events, provider errors on every command, disabled metrics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core import metrics_billing
from app.core.config import settings
from app.domains.billing.providers.base import (
    BillingEvent,
    PaymentProviderError,
    ProviderInvoice,
    ProviderSubscription,
)
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.providers.stripe.adapter import parse_subscription
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import billing_events, plan_catalog
from app.domains.billing.services.billing_service import (
    BillingService,
    _invoice_status,
    minor_to_major,
)
from app.domains.billing.services.subscription_service import (
    BillingCommandError,
    SubscriptionService,
    provider_error,
)
from app.interfaces.http import billing_webhooks
from app.interfaces.http.billing_subscription import actor_of, org_id_of
from app.models.billing import BillingSubscription, BillingWebhookEvent
from tests.billing_support import (
    FakeStripe,
    api_client,  # noqa: F401
    fake_stripe,  # noqa: F401
    load_fixture,
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_subscription,
)

T1 = 1_767_225_600
NOW = datetime.fromtimestamp(T1, tz=UTC)
_repo = BillingRepository()


def _sub(sub_id: str = "sub_e", status: str = "active", price: str = "price_team_month") -> Any:
    return ProviderSubscription(
        subscription_id=sub_id,
        customer_id=None,
        status=status,
        price_id=price,
        item_id="si_1",
        interval="month",
        current_period_start=None,
        current_period_end=None,
        cancel_at_period_end=False,
        metadata_organization_id=None,
    )


def _invoice(invoice_id: str = "in_e", subscription_id: str | None = None) -> ProviderInvoice:
    return ProviderInvoice(
        invoice_id=invoice_id,
        customer_id=None,
        subscription_id=subscription_id,
        status="open",
        number=None,
        currency="usd",
        amount_due_minor=100,
        amount_paid_minor=0,
        hosted_invoice_url=None,
        invoice_pdf_url=None,
        period_start=None,
        period_end=None,
        issued_at=None,
    )


def test_metric_recorders_are_no_ops_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics_billing.record_webhook_event("stripe", "ignored", "processed")
    metrics_billing.observe_webhook_lag("stripe", 1.0)
    metrics_billing.record_payment_failure("stripe")
    metrics_billing.record_reconcile_run("success")


def test_small_helpers() -> None:
    assert minor_to_major(500, "JPY") == 500.0 and minor_to_major(4999, "usd") == 49.99
    assert _invoice_status("draft").value == "open"
    assert provider_error(PaymentProviderError("payments_not_configured")).http_status == 409
    principal = AuthenticatedPrincipal(user_id="svc-account", auth_provider="app")
    assert actor_of(principal) is None
    with pytest.raises(Exception) as exc:
        org_id_of(principal)
    assert getattr(exc.value, "status_code", None) == 400
    sub = load_fixture("subscription")
    sub["metadata"] = None
    assert parse_subscription(sub).metadata_organization_id is None


@pytest.mark.asyncio
async def test_repository_races(db_session: AsyncSession) -> None:
    await seed_plans(db_session)
    assert [p.plan_key for p in await _repo.list_plans(db_session, active_only=True)] == [
        "team",
        "business",
    ]
    org_a, _ = await seed_org_user(db_session)
    org_b, _ = await seed_org_user(db_session)
    await _repo.add_customer(
        db_session, organization_id=org_a.id, provider="stripe", customer_id="cus_a"
    )
    # Same organisation, second customer id: the first mapping wins.
    again = await _repo.add_customer(
        db_session, organization_id=org_a.id, provider="stripe", customer_id="cus_other"
    )
    assert again.provider_customer_id == "cus_a"
    # Another organisation claiming the same customer id: not silently merged.
    with pytest.raises(IntegrityError):
        await _repo.add_customer(
            db_session, organization_id=org_b.id, provider="stripe", customer_id="cus_a"
        )
    row = BillingWebhookEvent(
        provider="stripe",
        event_id="evt_dup",
        event_type="x",
        event_created_at=NOW,
        status="received",
        payload_sha256="0" * 64,
    )
    assert await _repo.insert_event(db_session, row) is row
    clone = BillingWebhookEvent(
        provider="stripe",
        event_id="evt_dup",
        event_type="x",
        event_created_at=NOW,
        status="received",
        payload_sha256="0" * 64,
    )
    assert await _repo.insert_event(db_session, clone) is None
    assert await plan_catalog.plan_for_price(db_session, provider="stripe", price_id="nope") is None


@pytest.mark.asyncio
async def test_event_application_edge_paths(
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await seed_plans(db_session)
    org_a, _ = await seed_org_user(db_session)
    org_b, _ = await seed_org_user(db_session)
    assert (
        await billing_events.resolve_organization(
            db_session, provider="stripe", customer_id=None, metadata_org=None
        )
        is None
    )
    assert (
        await billing_events.resolve_organization(
            db_session, provider="stripe", customer_id=None, metadata_org=str(org_a.id)
        )
        == org_a.id
    )
    row, applied = await billing_events.apply_subscription_state(
        db_session,
        provider="stripe",
        organization_id=org_a.id,
        subscription=_sub(status="weird_new_status"),
        event_time=NOW,
    )
    assert applied and row.status == "incomplete"
    row, _ = await billing_events.apply_subscription_state(
        db_session,
        provider="stripe",
        organization_id=org_a.id,
        subscription=_sub(status="past_due"),
        event_time=NOW + timedelta(seconds=1),
    )
    assert row.grace_until is not None
    with pytest.raises(billing_events.OrganizationMismatchError):
        await billing_events.apply_subscription_state(
            db_session,
            provider="stripe",
            organization_id=org_b.id,
            subscription=_sub(),
            event_time=NOW + timedelta(seconds=2),
        )
    stale = await billing_events.apply_invoice(
        db_session,
        provider="stripe",
        organization_id=org_a.id,
        invoice=_invoice(subscription_id="sub_e"),
        event_type="invoice_paid",
        event_time=NOW - timedelta(days=1),
    )
    assert stale is False
    with pytest.raises(billing_events.OrganizationMismatchError):
        await billing_events.apply_invoice(
            db_session,
            provider="stripe",
            organization_id=org_b.id,
            invoice=_invoice(),
            event_type="invoice_finalized",
            event_time=NOW,
        )
    checkout = BillingEvent(
        provider="stripe",
        event_id="evt_checkout_no_sub",
        raw_type="checkout.session.completed",
        type="checkout_completed",
        created_at=NOW,
        metadata_organization_id=str(org_a.id),
    )
    outcome = await billing_events.process_event(db_session, checkout, payload_sha256="0" * 64)
    assert outcome.status == "processed"
    await billing_events.mark_failed(
        db_session,
        checkout.__class__(**{**checkout.__dict__, "event_id": "evt_new"}),
        payload_sha256="1" * 64,
        error_code="processing_error",
    )
    failed = (
        await db_session.execute(
            select(BillingWebhookEvent).where(BillingWebhookEvent.event_id == "evt_new")
        )
    ).scalar_one()
    assert failed.status == "failed"


@pytest.mark.asyncio
async def test_every_command_maps_provider_errors(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    from tests.billing_support import auth_headers

    await seed_plans(db_session)
    org, user = await seed_org_user(db_session)
    headers = {**auth_headers(user, org), "Idempotency-Key": "edge-key-0001"}
    service = SubscriptionService()
    with pytest.raises(BillingCommandError) as exc:
        await service.portal(db_session, organization_id=org.id)
    assert exc.value.code == "no_billing_customer"
    plan = await BillingService().get_plan_info(db_session, organization_id=org.id)
    assert plan.plan_name == "Self-hosted"

    await _repo.add_customer(
        db_session, organization_id=org.id, provider="stripe", customer_id="cus_PfakeCustomer"
    )
    await db_session.commit()
    sub = fake_stripe.add_subscription(stripe_subscription(org.id))
    sub["cancel_at_period_end"] = True
    body, sig = signed(make_event("customer.subscription.created", sub, created=T1))
    await api_client.post("/api/v1/billing/webhooks/stripe", content=body, headers=sig)
    change = {"plan_key": "business", "interval": "month"}
    for path, payload in (
        ("/subscription/preview-change", change),
        ("/subscription/change", change),
        ("/subscription/cancel", None),
        ("/subscription/resume", None),
    ):
        db_session.info.pop("enforce_tenant_guard", None)
        fake_stripe.fail_next = [400]
        response = await api_client.post(f"/api/v1/billing{path}", json=payload, headers=headers)
        assert response.status_code == 400, path
        assert response.json()["detail"]["code"] == "provider_rejected", path


@pytest.mark.asyncio
async def test_adapter_needs_a_subscription_item(fake_stripe: FakeStripe) -> None:  # noqa: F811
    sub = stripe_subscription("org")
    sub["id"] = "sub_no_items"
    sub["items"] = {"data": []}
    fake_stripe.add_subscription(sub)
    provider = get_payment_provider()
    with pytest.raises(PaymentProviderError):
        await provider.change_subscription_price("sub_no_items", price_id="p", idempotency_key="k")
    with pytest.raises(PaymentProviderError):
        await provider.preview_price_change("sub_no_items", price_id="p")
    original = fake_stripe._route

    def no_id(method: str, path: str, form: dict[str, str]) -> Any:
        import httpx

        if path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"url": "https://checkout.stripe.com/x"})
        return original(method, path, form)

    fake_stripe._route = no_id  # type: ignore[method-assign]
    from app.domains.billing.providers.base import CheckoutRequest

    with pytest.raises(PaymentProviderError):
        await provider.create_checkout_session(
            CheckoutRequest("o", "c", "p", "team", "month", "s", "c", f"k-{uuid4()}")
        )


@pytest.mark.asyncio
async def test_webhook_failure_is_reported_even_when_marking_fails(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await seed_plans(db_session)
    org, _ = await seed_org_user(db_session)

    async def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("boom")

    monkeypatch.setattr(billing_webhooks, "process_event", boom)
    monkeypatch.setattr(billing_webhooks, "mark_failed", boom)
    body, sig = signed(
        make_event("customer.subscription.created", stripe_subscription(org.id), created=T1)
    )
    response = await api_client.post("/api/v1/billing/webhooks/stripe", content=body, headers=sig)
    assert response.status_code == 500
    rows = (await db_session.execute(select(BillingSubscription))).scalars().all()
    assert rows == []
