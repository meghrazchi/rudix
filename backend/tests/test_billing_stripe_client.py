"""Stripe HTTPS client and object mapping (0.9.0, B1, R09-03): form encoding, headers,
retries, error mapping, response parsing. No network: ``httpx.MockTransport`` only."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.billing.providers.base import PaymentProviderError
from app.domains.billing.providers.stripe.adapter import (
    normalize_event,
    parse_customer,
    parse_invoice,
    parse_subscription,
)
from app.domains.billing.providers.stripe.client import (
    StripeClient,
    encode_form,
    response_date,
)
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services.plan_lookup import MANUAL_PLAN_KEY, current_plan_key
from app.models.billing import BillingSubscription
from tests.billing_support import (
    FakeStripe,
    fake_stripe,  # noqa: F401
    load_fixture,
    seed_org_user,
)


def _client(handler: httpx.MockTransport, attempts: int = 3) -> StripeClient:
    return StripeClient(
        secret_key="sk_test_placeholder",
        api_base="https://api.stripe.test/",
        api_version="2024-06-20",
        timeout_seconds=1,
        transport=handler,
        max_attempts=attempts,
        retry_wait_seconds=0,
    )


def test_encode_form_flattens_nested_keys() -> None:
    pairs = encode_form(
        {
            "mode": "subscription",
            "metadata": {"organization_id": "org-1"},
            "line_items": [{"price": "price_1", "quantity": 1}],
            "cancel_at_period_end": False,
            "skipped": None,
        }
    )
    assert pairs == [
        ("mode", "subscription"),
        ("metadata[organization_id]", "org-1"),
        ("line_items[0][price]", "price_1"),
        ("line_items[0][quantity]", "1"),
        ("cancel_at_period_end", "false"),
    ]


@pytest.mark.asyncio
async def test_post_sends_auth_version_and_idempotency_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"id": "cus_1"}, headers={"Date": "Thu, 01 Jan 2026 00:00:00 GMT"}
        )

    body, observed = await _client(httpx.MockTransport(handler)).post(
        "/v1/customers", data={"name": "Acme"}, idempotency_key="key-1"
    )
    assert body == {"id": "cus_1"}
    assert observed == datetime(2026, 1, 1, tzinfo=UTC)
    request = seen[0]
    assert str(request.url) == "https://api.stripe.test/v1/customers"
    assert request.headers["authorization"] == "Bearer sk_test_placeholder"
    assert request.headers["stripe-version"] == "2024-06-20"
    assert request.headers["idempotency-key"] == "key-1"
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert request.content == b"name=Acme"
    with pytest.raises(ValueError):
        await _client(httpx.MockTransport(handler)).post("/v1/x", idempotency_key="")


@pytest.mark.asyncio
async def test_retries_only_429_and_5xx_with_the_same_key() -> None:
    statuses = [429, 503, 200]
    keys: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("idempotency-key"))
        status = statuses.pop(0)
        return httpx.Response(status, json={"id": "x"} if status == 200 else {"error": {}})

    body, _ = await _client(httpx.MockTransport(handler)).post(
        "/v1/x", data={}, idempotency_key="same"
    )
    assert body == {"id": "x"} and keys == ["same", "same", "same"]

    calls: list[int] = []

    def rejecting(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(402, json={"error": {"message": "card declined secret"}})

    with pytest.raises(PaymentProviderError) as exc:
        await _client(httpx.MockTransport(rejecting)).get("/v1/x")
    assert (exc.value.code, exc.value.status, len(calls)) == ("provider_rejected", 402, 1)
    assert "secret" not in str(exc.value)


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "provider_not_found"), (429, "provider_rate_limited"), (500, "provider_unavailable")],
)
@pytest.mark.asyncio
async def test_status_codes_map_to_typed_errors(status: int, code: str) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json={}))
    with pytest.raises(PaymentProviderError) as exc:
        await _client(transport, attempts=1).get("/v1/x")
    assert exc.value.code == code


@pytest.mark.asyncio
async def test_transport_errors_and_bad_bodies() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused to secret-host", request=request)

    with pytest.raises(PaymentProviderError) as exc:
        await _client(httpx.MockTransport(broken)).get("/v1/x")
    assert exc.value.code == "provider_unavailable"
    for content in (b"not json", b"[1]"):
        transport = httpx.MockTransport(lambda request, c=content: httpx.Response(200, content=c))
        with pytest.raises(PaymentProviderError) as exc:
            await _client(transport).get("/v1/x")
        assert exc.value.code == "invalid_provider_response"


def test_response_date_falls_back_to_now() -> None:
    before = datetime.now(UTC)
    assert response_date(httpx.Response(200)) >= before
    assert response_date(httpx.Response(200, headers={"Date": "nonsense"})) >= before
    naive = response_date(httpx.Response(200, headers={"Date": "Thu, 01 Jan 2026 00:00:00"}))
    assert naive.tzinfo is not None


def test_object_parsers() -> None:
    sub = parse_subscription(load_fixture("subscription", "org-1"))
    assert (sub.price_id, sub.item_id, sub.interval, sub.metadata_organization_id) == (
        "price_team_month",
        "si_PfakeItem",
        "month",
        "org-1",
    )
    assert sub.current_period_end == datetime(2026, 2, 1, tzinfo=UTC)
    expanded = load_fixture("subscription")
    expanded["customer"] = {"id": "cus_expanded", "object": "customer"}
    assert parse_subscription(expanded).customer_id == "cus_expanded"
    invoice = parse_invoice(load_fixture("invoice", "org-2"))
    assert (invoice.metadata_organization_id, invoice.amount_paid_minor) == ("org-2", 4900)
    assert invoice.issued_at == datetime(2026, 1, 1, tzinfo=UTC)
    customer = parse_customer(
        {"id": "cus_1", "address": {"line1": "1 Main", "country": "DE"}, "metadata": {}}
    )
    assert customer.address["address_line1"] == "1 Main"
    for broken in ({}, {"id": "sub_1"}):
        with pytest.raises(PaymentProviderError):
            parse_subscription(broken)
    with pytest.raises(PaymentProviderError):
        parse_customer({})
    with pytest.raises(PaymentProviderError):
        parse_invoice({})


def test_event_normalisation() -> None:
    session = load_fixture("checkout_session", "org-3")
    event = normalize_event(
        {
            "id": "evt_1",
            "type": "checkout.session.completed",
            "created": 1,
            "data": {"object": session},
        }
    )
    assert (event.type, event.customer_id, event.checkout_subscription_id) == (
        "checkout_completed",
        "cus_PfakeCustomer",
        "sub_1PfakeSubscription",
    )
    assert event.metadata_organization_id == "org-3"
    deleted = normalize_event(
        {
            "id": "evt_2",
            "type": "customer.subscription.deleted",
            "created": 2,
            "data": {"object": load_fixture("subscription", "org-3")},
        }
    )
    assert deleted.type == "subscription_deleted" and deleted.subscription is not None


@pytest.mark.asyncio
async def test_adapter_rejects_non_https_redirects(fake_stripe: FakeStripe) -> None:  # noqa: F811
    from app.domains.billing.providers.factory import get_payment_provider

    original = fake_stripe._route

    def http_url(method: str, path: str, form: dict[str, str]) -> httpx.Response:
        response = original(method, path, form)
        if path.startswith("/v1/billing_portal"):
            return httpx.Response(200, json={"id": "bps", "url": "http://billing.example/p"})
        return response

    fake_stripe._route = http_url  # type: ignore[method-assign]
    with pytest.raises(PaymentProviderError) as exc:
        await get_payment_provider().create_portal_session(customer_id="cus", return_url="r")
    assert exc.value.code == "invalid_provider_response"


@pytest.mark.asyncio
async def test_current_plan_key_with_a_provider(
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _ = await seed_org_user(db_session)
    assert await current_plan_key(db_session, organization_id=org.id) == MANUAL_PLAN_KEY
    db_session.add(
        BillingSubscription(
            organization_id=org.id,
            provider="stripe",
            provider_subscription_id="sub_lookup",
            plan_key="team",
            status="active",
        )
    )
    await db_session.commit()
    assert await current_plan_key(db_session, organization_id=org.id) == "team"
    row = await BillingRepository().current_subscription(db_session, org.id)
    assert row is not None
    row.status = "canceled"
    await db_session.commit()
    assert await current_plan_key(db_session, organization_id=org.id) == MANUAL_PLAN_KEY
