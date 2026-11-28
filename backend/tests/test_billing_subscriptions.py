"""Subscriptions with a payment provider (0.9.0, B1, R09-03): checkout, plan change with
proration preview, cancel and resume, portal, invoices, contact, grace and downgrade,
permissions and isolation. Stripe is ``FakeStripe`` on ``httpx.MockTransport``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.tenant_context import bind_session_tenant
from app.domains.billing.repositories.billing import BillingRepository
from app.models.billing import BillingSubscription
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.quotas import OrgQuotaChangeLog, OrgQuotaOverride, OrgQuotaPolicy
from app.models.usage import AuditLog
from app.models.user import User
from app.workers import billing_tasks, email_tasks
from tests.billing_support import (
    BUSINESS_LIMITS,
    FREE_LIMITS,
    PROVIDER_ERROR_BODY,
    TEAM_LIMITS,
    FakeStripe,
    add_member,
    api_client,  # noqa: F401
    auth_headers,
    fake_stripe,  # noqa: F401
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_invoice,
    stripe_subscription,
)

API = "/api/v1/billing"
T1 = 1_767_225_600


def _fresh(*entities: Any) -> Any:
    return select(*entities).execution_options(populate_existing=True)


async def _owner(db_session: AsyncSession) -> tuple[Organization, User, dict[str, str]]:
    await seed_plans(db_session)
    org, user = await seed_org_user(db_session)
    return org, user, auth_headers(user, org)


async def _subscribe(
    client: AsyncClient,
    fake: FakeStripe,
    db_session: AsyncSession,
    org_id: UUID,
    *,
    customer: str = "cus_PfakeCustomer",
    sub_id: str = "sub_1PfakeSubscription",
) -> None:
    if await BillingRepository().get_customer_for_org(db_session, org_id) is None:
        await BillingRepository().add_customer(
            db_session, organization_id=org_id, provider="stripe", customer_id=customer
        )
        await db_session.commit()
    sub = fake.add_subscription(stripe_subscription(org_id, customer=customer, sub_id=sub_id))
    response = await _webhook(
        client, db_session, make_event("customer.subscription.created", sub, created=T1)
    )
    assert response.json()["status"] == "processed"


def _unbind(db_session: AsyncSession) -> None:
    """The test shares one session across requests; a new request starts on a fresh session,
    without the tenant and guard an earlier authenticated request bound."""
    db_session.info.pop("enforce_tenant_guard", None)
    bind_session_tenant(db_session, None)


async def _webhook(client: AsyncClient, db_session: AsyncSession, event: dict[str, Any]) -> Any:
    _unbind(db_session)
    body, headers = signed(event)
    return await client.post(f"{API}/webhooks/stripe", content=body, headers=headers)


def _key(n: int = 1) -> dict[str, str]:
    return {"Idempotency-Key": f"test-key-{n:04d}"}


@pytest.mark.asyncio
async def test_checkout_creates_the_customer_once_and_sends_idempotency_keys(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, headers = await _owner(db_session)
    payload = {"plan_key": "team", "interval": "month"}
    first = await api_client.post(
        f"{API}/checkout-session", json=payload, headers={**headers, **_key(1)}
    )
    assert first.status_code == 200, first.text
    assert first.json()["url"].startswith("https://checkout.stripe.com/")
    second = await api_client.post(
        f"{API}/checkout-session", json=payload, headers={**headers, **_key(2)}
    )
    assert second.status_code == 200
    customers = fake_stripe.calls("POST", "/v1/customers")
    assert len(customers) == 1
    assert customers[0].headers["idempotency-key"] == f"rudix-customer-{org.id}"
    assert customers[0].form["metadata[organization_id]"] == str(org.id)
    checkouts = fake_stripe.calls("POST", "/v1/checkout/sessions")
    assert [c.headers["idempotency-key"] for c in checkouts] == [
        f"rudix-checkout-{org.id}-test-key-0001",
        f"rudix-checkout-{org.id}-test-key-0002",
    ]
    form = checkouts[0].form
    assert form["mode"] == "subscription"
    assert form["client_reference_id"] == str(org.id)
    assert form["subscription_data[metadata][organization_id]"] == str(org.id)
    assert form["line_items[0][price]"] == "price_team_month"
    base = str(settings.frontend_base_url).rstrip("/")
    assert form["success_url"] == base + settings.billing_checkout_success_path
    assert form["cancel_url"] == base + settings.billing_checkout_cancel_path
    assert checkouts[0].headers["authorization"] == "Bearer sk_test_placeholder_not_a_key"
    assert checkouts[0].headers["stripe-version"] == settings.stripe_api_version
    customer = await BillingRepository().get_customer_for_org(db_session, org.id)
    assert customer is not None and customer.provider_customer_id.startswith("cus_fake")
    audit = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert audit.count("billing.checkout_started") == 2


@pytest.mark.asyncio
async def test_checkout_request_validation(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, headers = await _owner(db_session)
    url = f"{API}/checkout-session"
    team = {"plan_key": "team", "interval": "month"}
    missing = await api_client.post(url, json=team, headers=headers)
    assert missing.status_code == 400
    assert missing.json()["detail"]["code"] == "idempotency_key_required"
    bad = await api_client.post(url, json=team, headers={**headers, "Idempotency-Key": "a b"})
    assert bad.json()["detail"]["code"] == "invalid_idempotency_key"
    unknown = await api_client.post(
        url, json={"plan_key": "gold", "interval": "month"}, headers={**headers, **_key()}
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "billing_plan_not_found"
    hidden = await api_client.post(
        url, json={"plan_key": "free", "interval": "month"}, headers={**headers, **_key()}
    )
    assert hidden.status_code == 404
    no_year = await api_client.post(
        url, json={"plan_key": "business", "interval": "year"}, headers={**headers, **_key()}
    )
    assert no_year.status_code == 400
    assert no_year.json()["detail"]["code"] == "plan_interval_unavailable"
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    exists = await api_client.post(url, json=team, headers={**headers, **_key()})
    assert exists.status_code == 409
    assert exists.json()["detail"]["code"] == "subscription_exists"


@pytest.mark.asyncio
async def test_provider_errors_are_mapped_without_leaking_bodies(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    _, _, headers = await _owner(db_session)
    url = f"{API}/checkout-session"
    team = {"plan_key": "team", "interval": "month"}
    fake_stripe.fail_next = [400]
    rejected = await api_client.post(url, json=team, headers={**headers, **_key(1)})
    assert rejected.status_code == 400
    assert rejected.json()["detail"]["code"] == "provider_rejected"
    assert PROVIDER_ERROR_BODY not in rejected.text
    fake_stripe.fail_next = [429, 429, 429]
    busy = await api_client.post(url, json=team, headers={**headers, **_key(2)})
    assert busy.status_code == 503
    assert busy.json()["detail"]["code"] == "provider_rate_limited"
    fake_stripe.fail_next = [500, 502]
    recovered = await api_client.post(url, json=team, headers={**headers, **_key(3)})
    assert recovered.status_code == 200
    retried = [c.headers["idempotency-key"] for c in fake_stripe.calls("POST", "/v1/customers")]
    assert len(retried) >= 3 and len(set(retried)) == 1
    fake_stripe.fail_next = [503, 503, 503]
    down = await api_client.post(url, json=team, headers={**headers, **_key(4)})
    assert down.status_code == 502
    assert down.json()["detail"]["code"] == "provider_unavailable"


@pytest.mark.asyncio
async def test_plan_change_with_proration_preview(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, headers = await _owner(db_session)
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    business = {"plan_key": "business", "interval": "month"}
    preview = await api_client.post(
        f"{API}/subscription/preview-change", json=business, headers=headers
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["amount_due_minor"], body["proration_minor"], body["currency"]) == (
        13427,
        7500,
        "usd",
    )
    assert body["next_billing_at"].startswith("2026-02-01")
    upcoming = fake_stripe.calls("GET", "/v1/invoices/upcoming")[0].form
    assert upcoming["subscription_items[0][id]"] == "si_PfakeItem"
    assert upcoming["subscription_items[0][price]"] == "price_business_month"
    assert upcoming["subscription_proration_behavior"] == "create_prorations"

    no_key = await api_client.post(f"{API}/subscription/change", json=business, headers=headers)
    assert no_key.status_code == 400
    changed = await api_client.post(
        f"{API}/subscription/change", json=business, headers={**headers, **_key(7)}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["subscription"]["plan_key"] == "business"
    update = fake_stripe.calls("POST", "/v1/subscriptions/")[-1]
    assert update.headers["idempotency-key"] == f"rudix-change-{org.id}-test-key-0007"
    assert update.form["items[0][id]"] == "si_PfakeItem"
    assert update.form["items[0][price]"] == "price_business_month"
    assert update.form["proration_behavior"] == "create_prorations"
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == BUSINESS_LIMITS and policy.stage_limits == {"graph_rag": True}
    notes = (await db_session.execute(select(OrgQuotaChangeLog.change_note))).scalars().all()
    assert notes == ["billing:team", "billing:business"]
    same = await api_client.post(
        f"{API}/subscription/change", json=business, headers={**headers, **_key(8)}
    )
    assert same.status_code == 409 and same.json()["detail"]["code"] == "plan_unchanged"


@pytest.mark.asyncio
async def test_cancel_resume_and_immediate_cancel_with_fallback(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, headers = await _owner(db_session)
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    resume_first = await api_client.post(f"{API}/subscription/resume", headers=headers)
    assert resume_first.json()["detail"]["code"] == "subscription_not_canceling"
    cancel = await api_client.post(f"{API}/subscription/cancel", headers=headers)
    assert cancel.status_code == 200
    assert cancel.json()["subscription"]["cancel_at_period_end"] is True
    assert fake_stripe.calls("POST", "/v1/subscriptions/")[-1].form == {
        "cancel_at_period_end": "true"
    }
    plan = (await api_client.get(f"{API}/plan", headers=headers)).json()
    assert (plan["plan_name"], plan["can_cancel_plan"]) == ("Team", False)
    resumed = await api_client.post(f"{API}/subscription/resume", headers={**headers, **_key(3)})
    assert resumed.json()["subscription"]["cancel_at_period_end"] is False
    assert fake_stripe.calls("POST", "/v1/subscriptions/")[-1].headers["idempotency-key"] == (
        f"rudix-resume-{org.id}-test-key-0003"
    )
    monkeypatch.setattr(settings, "billing_fallback_plan_key", "free")
    now = await api_client.post(
        f"{API}/subscription/cancel", json={"at_period_end": False}, headers=headers
    )
    assert now.json()["subscription"]["status"] == "canceled"
    assert fake_stripe.calls("DELETE", "/v1/subscriptions/")
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == FREE_LIMITS
    after = await api_client.post(f"{API}/subscription/cancel", headers=headers)
    assert after.status_code == 409
    assert after.json()["detail"]["code"] == "no_active_subscription"
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("billing.subscription_canceled") == 2
    assert "billing.subscription_resumed" in actions


@pytest.mark.asyncio
async def test_portal_and_contact_go_to_the_provider(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    _org, _, headers = await _owner(db_session)
    before = await api_client.post(f"{API}/portal-session", headers=headers)
    assert before.json()["url"].endswith("/settings?tab=billing")  # no customer yet
    await api_client.post(
        f"{API}/checkout-session",
        json={"plan_key": "team", "interval": "month"},
        headers={**headers, **_key()},
    )
    portal = await api_client.post(f"{API}/portal-session", headers=headers)
    assert portal.status_code == 200
    assert portal.json()["url"] == "https://billing.stripe.com/p/session/test_fake"
    call = fake_stripe.calls("POST", "/v1/billing_portal/sessions")[0]
    assert call.form["return_url"].endswith("/settings?tab=billing")
    assert call.headers["idempotency-key"]

    updated = await api_client.patch(
        f"{API}/contact",
        json={"name": "Acme Ltd", "address_line1": "1 Main St", "tax_id": "DE1", "country": "DE"},
        headers=headers,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert (body["name"], body["address_line1"], body["country"]) == ("Acme Ltd", "1 Main St", "DE")
    assert body["tax_id"] is None
    assert body["payment_method_summary"] == "Managed securely in the billing portal"
    form = fake_stripe.calls("POST", "/v1/customers/")[-1].form
    assert form == {"name": "Acme Ltd", "address[line1]": "1 Main St", "address[country]": "DE"}
    contact = (await api_client.get(f"{API}/contact", headers=headers)).json()
    assert contact["name"] == "Acme Ltd"
    fake_stripe.fail_next = [503, 503, 503]
    fallback = await api_client.get(f"{API}/contact", headers=headers)
    assert fallback.status_code == 200 and fallback.json()["email"].endswith("@example.com")
    fake_stripe.fail_next = [400]
    rejected = await api_client.patch(f"{API}/contact", json={"name": "X"}, headers=headers)
    assert rejected.status_code == 400
    fake_stripe.fail_next = [400]
    portal_error = await api_client.post(f"{API}/portal-session", headers=headers)
    assert portal_error.status_code == 400


@pytest.mark.asyncio
async def test_invoices_come_from_synced_provider_invoices(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, headers = await _owner(db_session)
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    for event_type, invoice in (
        ("invoice.paid", stripe_invoice(org.id)),
        ("invoice.finalized", stripe_invoice(org.id, invoice_id="in_draft", status="draft")),
    ):
        await _webhook(api_client, db_session, make_event(event_type, invoice, created=T1 + 5))
    invoices = (await api_client.get(f"{API}/invoices", headers=headers)).json()
    assert invoices == [
        {
            "id": "RUDIX-0001",
            "date": "2026-01-01T00:00:00Z",
            "amount_usd": 49.0,
            "status": "paid",
            "download_url": "https://invoice.stripe.com/i/acct_fake/test_fake",
        }
    ]
    plan = (await api_client.get(f"{API}/plan", headers=headers)).json()
    assert (plan["plan_name"], plan["status"], plan["billing_cycle"]) == (
        "Team",
        "active",
        "monthly",
    )
    assert plan["can_manage_subscription"] is True and plan["renewal_date"].startswith("2026-02")
    subscription = (await api_client.get(f"{API}/subscription", headers=headers)).json()
    assert subscription["payments_enabled"] is True
    assert subscription["subscription"]["plan_name"] == "Team"
    plans = (await api_client.get(f"{API}/plans", headers=headers)).json()
    assert [p["plan_key"] for p in plans["plans"]] == ["team", "business"]
    assert plans["plans"][0]["purchasable_intervals"] == ["month", "year"]
    assert plans["plans"][1]["prices"] == [
        {"interval": "month", "amount_minor": 19900, "currency": "usd"}
    ]


@asynccontextmanager
async def _same_session(db_session: AsyncSession) -> AsyncIterator[AsyncSession]:
    yield db_session


@pytest.mark.asyncio
async def test_failed_payment_grace_then_downgrade_then_recovery(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, owner, headers = await _owner(db_session)
    admin = await add_member(db_session, org, role=OrganizationRole.billing_admin)
    await add_member(db_session, org, role=OrganizationRole.member)
    db_session.add(
        OrgQuotaOverride(
            organization_id=org.id,
            quota_type="uploads",
            hard_limit_override=999,
            reason="contract",
        )
    )
    await db_session.commit()
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    monkeypatch.setattr(settings, "billing_fallback_plan_key", "free")
    monkeypatch.setattr(settings, "billing_grace_period_days", 7)
    monkeypatch.setattr(billing_tasks, "maintenance_session", lambda: _same_session(db_session))
    monkeypatch.setattr(billing_tasks, "session_factory", lambda: _same_session(db_session))
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kw: sent.append(kw))

    failed = stripe_invoice(org.id, status="open")
    await _webhook(
        api_client, db_session, make_event("invoice.payment_failed", failed, created=T1 + 10)
    )
    sub = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    grace_until = sub.grace_until if sub.grace_until.tzinfo else sub.grace_until.replace(tzinfo=UTC)
    assert sub.status == "past_due"
    assert timedelta(days=6, hours=23) < grace_until - datetime.now(UTC) <= timedelta(days=7)
    banner = (await api_client.get(f"{API}/subscription", headers=headers)).json()
    assert banner["subscription"]["status"] == "past_due"
    assert banner["subscription"]["grace_until"] is not None

    early = await billing_tasks.enforce_grace_periods(grace_until - timedelta(seconds=1))
    assert early == {"expired": 0, "enforced": 0}
    late = await billing_tasks.enforce_grace_periods(grace_until + timedelta(seconds=1))
    assert late == {"expired": 1, "enforced": 1}
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == FREE_LIMITS
    overrides = (await db_session.execute(_fresh(OrgQuotaOverride))).scalars().all()
    assert [(o.quota_type, o.hard_limit_override) for o in overrides] == [("uploads", 999)]
    assert sorted(m["recipient_email"] for m in sent) == sorted([owner.email, admin.email])
    assert {m["event_type"] for m in sent} == {"billing_warning"}
    again = await billing_tasks.enforce_grace_periods(grace_until + timedelta(hours=2))
    assert again == {"expired": 1, "enforced": 0}
    assert len(sent) == 2
    audits = (
        (
            await db_session.execute(
                select(AuditLog.action).where(AuditLog.action == billing_tasks.GRACE_EXPIRED_ACTION)
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 1

    paid = stripe_invoice(org.id, status="paid")
    await _webhook(api_client, db_session, make_event("invoice.paid", paid, created=T1 + 20))
    sub = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    assert (sub.status, sub.grace_until) == ("active", None)
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == TEAM_LIMITS
    notes = (await db_session.execute(select(OrgQuotaChangeLog.change_note))).scalars().all()
    assert notes == ["billing:team", "billing:free", "billing:team"]


@pytest.mark.asyncio
async def test_grace_enforcement_without_fallback_keeps_limits(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, _ = await _owner(db_session)
    await _subscribe(api_client, fake_stripe, db_session, org.id)
    monkeypatch.setattr(settings, "billing_fallback_plan_key", None)
    monkeypatch.setattr(billing_tasks, "maintenance_session", lambda: _same_session(db_session))
    monkeypatch.setattr(billing_tasks, "session_factory", lambda: _same_session(db_session))
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kw: None)
    await _webhook(
        api_client,
        db_session,
        make_event("invoice.payment_failed", stripe_invoice(org.id, status="open"), created=T1 + 9),
    )
    result = await billing_tasks.enforce_grace_periods(datetime.now(UTC) + timedelta(days=8))
    assert result == {"expired": 1, "enforced": 1}
    policy = (await db_session.execute(_fresh(OrgQuotaPolicy))).scalar_one()
    assert policy.limits == TEAM_LIMITS
    monkeypatch.setattr(settings, "billing_fallback_plan_key", "missing-plan")
    sub = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    from app.domains.billing.services.plan_apply import apply_fallback_plan

    assert await apply_fallback_plan(db_session, organization_id=sub.organization_id) is None


@pytest.mark.asyncio
async def test_permissions_and_cross_org_isolation(
    api_client: AsyncClient,  # noqa: F811
    fake_stripe: FakeStripe,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org_a, _, headers_a = await _owner(db_session)
    await _subscribe(api_client, fake_stripe, db_session, org_a.id)
    member = await add_member(db_session, org_a, role=OrganizationRole.member)
    member_headers = auth_headers(member, org_a)
    for method, path in (
        ("GET", "/plans"),
        ("GET", "/subscription"),
        ("POST", "/checkout-session"),
        ("POST", "/subscription/preview-change"),
        ("POST", "/subscription/change"),
        ("POST", "/subscription/cancel"),
        ("POST", "/subscription/resume"),
    ):
        response = await api_client.request(
            method,
            f"{API}{path}",
            json={"plan_key": "business", "interval": "month"} if method == "POST" else None,
            headers={**member_headers, **_key()},
        )
        assert response.status_code == 403, path
    billing_admin = await add_member(db_session, org_a, role=OrganizationRole.billing_admin)
    admin_headers = auth_headers(billing_admin, org_a)
    preview = await api_client.post(
        f"{API}/subscription/preview-change",
        json={"plan_key": "business", "interval": "month"},
        headers=admin_headers,
    )
    assert preview.status_code == 200

    org_b, owner_b = await seed_org_user(db_session)
    headers_b = auth_headers(owner_b, org_b)
    seen = (await api_client.get(f"{API}/subscription", headers=headers_b)).json()
    assert seen["subscription"] is None
    cancel_b = await api_client.post(f"{API}/subscription/cancel", headers=headers_b)
    assert cancel_b.status_code == 409
    invoices_b = (await api_client.get(f"{API}/invoices", headers=headers_b)).json()
    assert all(i["download_url"] is None for i in invoices_b)
    _unbind(db_session)
    sub_a = (await db_session.execute(_fresh(BillingSubscription))).scalar_one()
    assert sub_a.cancel_at_period_end is False
    assert (await api_client.get(f"{API}/subscription", headers=headers_a)).json()["subscription"][
        "plan_key"
    ] == "team"
