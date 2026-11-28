"""``BILLING_PROVIDER=none`` (the default) keeps the billing behaviour before 0.9.0; the new
payment endpoints answer ``409 payments_not_configured`` (never 501). Also the settings
checks and the provider factory (0.9.0, B1, R09-03)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import AnyHttpUrl, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Environment, settings
from app.core.settings.billing import validate_billing
from app.domains.billing.providers.base import CheckoutRequest, PaymentProviderError
from app.domains.billing.providers.factory import build_payment_provider, payments_enabled
from app.domains.billing.providers.none_provider import NonePaymentProvider
from app.domains.billing.providers.stripe.adapter import StripePaymentProvider
from app.domains.billing.schemas import BillingContactUpdateRequest, BillingDateRange
from app.domains.billing.services import BillingService
from app.domains.billing.services.plan_lookup import MANUAL_PLAN_KEY, current_plan_key
from app.domains.billing.services.usage_billing import UsageBilling
from app.domains.quota.repositories.quota_repository import QuotaRepository
from app.models.enums import OrganizationRole
from tests.billing_support import (
    api_client,  # noqa: F401
    auth_headers,
    seed_org_user,
    seed_plans,
)

API = "/api/v1/billing"
_VOLATILE = {"renewal_date", "expires_at", "range"}


def _stable(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {k: _stable(v) for k, v in payload.items() if k not in _VOLATILE}
    if isinstance(payload, list):
        return [_stable(item) for item in payload]
    return payload


async def _managed_org(db_session: AsyncSession) -> tuple[Any, Any]:
    org, user = await seed_org_user(db_session, role=OrganizationRole.billing_admin)
    await QuotaRepository().upsert_policy(
        db_session,
        organization_id=org.id,
        limits={"seats": {"soft_limit": 4, "hard_limit": 5, "reset_window": "none"}},
        updated_by_id=user.id,
    )
    await db_session.commit()
    return org, user


@pytest.mark.asyncio
async def test_existing_billing_responses_are_unchanged(
    api_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    assert settings.billing_provider == "none"
    org, user = await _managed_org(db_session)
    headers = auth_headers(user, org)
    legacy = UsageBilling()
    expected = {
        "/plan": (await legacy.get_plan_info(db_session, organization_id=org.id)).model_dump(
            mode="json"
        ),
        "/usage": (
            await legacy.get_usage_summary(
                db_session, organization_id=org.id, range_name=BillingDateRange.thirty_days
            )
        ).model_dump(mode="json"),
        "/quotas": [
            q.model_dump(mode="json")
            for q in await legacy.get_quotas(db_session, organization_id=org.id)
        ],
        "/invoices": [
            i.model_dump(mode="json")
            for i in await legacy.get_invoices(db_session, organization_id=org.id)
        ],
        "/contact": (
            await legacy.get_billing_contact(db_session, organization_id=org.id)
        ).model_dump(mode="json"),
    }
    for path, body in expected.items():
        response = await api_client.get(f"{API}{path}", headers=headers)
        assert response.status_code == 200, path
        assert _stable(response.json()) == _stable(body), path
    plan = (await api_client.get(f"{API}/plan", headers=headers)).json()
    assert (plan["plan_name"], plan["status"]) == ("Managed plan", "active")

    update = {"email": "billing@example.com", "payment_method_summary": "Visa 4242"}
    patched = await api_client.patch(f"{API}/contact", json=update, headers=headers)
    legacy_patch = await legacy.update_billing_contact(
        db_session,
        organization_id=org.id,
        payload=BillingContactUpdateRequest.model_validate(update),
    )
    assert patched.json() == legacy_patch.model_dump(mode="json")
    portal = (await api_client.post(f"{API}/portal-session", headers=headers)).json()
    assert portal["url"] == f"{str(settings.frontend_base_url).rstrip('/')}/settings?tab=billing"


@pytest.mark.asyncio
async def test_facade_delegates_every_method_to_usage_billing(db_session: AsyncSession) -> None:
    org, _ = await _managed_org(db_session)
    service, legacy = BillingService(), UsageBilling()
    for name in ("get_plan_info", "get_quotas", "get_invoices", "get_billing_contact"):
        ours = await getattr(service, name)(db_session, organization_id=org.id)
        theirs = await getattr(legacy, name)(db_session, organization_id=org.id)
        dump = (
            (lambda v: [i.model_dump() for i in v])
            if isinstance(ours, list)
            else (lambda v: v.model_dump())
        )
        assert _stable(dump(ours)) == _stable(dump(theirs)), name


@pytest.mark.asyncio
async def test_new_endpoints_answer_payments_not_configured(
    api_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await seed_plans(db_session)
    org, user = await seed_org_user(db_session)
    headers = {**auth_headers(user, org), "Idempotency-Key": "none-provider-key"}
    body = {"plan_key": "team", "interval": "month"}
    for path in (
        "/checkout-session",
        "/subscription/preview-change",
        "/subscription/change",
        "/subscription/cancel",
        "/subscription/resume",
    ):
        response = await api_client.post(f"{API}{path}", json=body, headers=headers)
        assert response.status_code == 409, path
        assert response.json()["detail"]["code"] == "payments_not_configured", path
    plans = (await api_client.get(f"{API}/plans", headers=headers)).json()
    assert plans["provider"] == "none" and plans["payments_enabled"] is False
    assert [p["plan_key"] for p in plans["plans"]] == ["team", "business"]
    assert all(p["purchasable_intervals"] == [] for p in plans["plans"])
    subscription = (await api_client.get(f"{API}/subscription", headers=headers)).json()
    assert subscription == {"provider": "none", "payments_enabled": False, "subscription": None}
    assert await current_plan_key(db_session, organization_id=org.id) == MANUAL_PLAN_KEY


@pytest.mark.asyncio
async def test_none_provider_refuses_every_call() -> None:
    provider = NonePaymentProvider()
    request = CheckoutRequest("o", "c", "p", "team", "month", "s", "c", "k")
    calls = [
        provider.create_customer(organization_id="o", name=None, email=None),
        provider.get_customer("c"),
        provider.update_customer("c", fields={}, idempotency_key="k"),
        provider.create_checkout_session(request),
        provider.create_portal_session(customer_id="c", return_url="u"),
        provider.get_subscription("s"),
        provider.change_subscription_price("s", price_id="p", idempotency_key="k"),
        provider.preview_price_change("s", price_id="p"),
        provider.set_cancel_at_period_end("s", cancel=True, idempotency_key="k"),
        provider.cancel_subscription_now("s", idempotency_key="k"),
        provider.list_invoices("c", limit=1),
    ]
    for call in calls:
        with pytest.raises(PaymentProviderError) as exc:
            await call
        assert exc.value.code == "payments_not_configured"
    with pytest.raises(PaymentProviderError):
        provider.verify_and_parse_webhook(payload=b"", headers={}, now=datetime.now(UTC))
    assert payments_enabled() is False


def test_factory_builds_the_configured_provider() -> None:
    assert isinstance(
        build_payment_provider(SimpleNamespace(billing_provider="none")), (NonePaymentProvider)
    )
    stripe_settings = settings.model_copy(
        update={
            "billing_provider": "stripe",
            "stripe_secret_key": SecretStr("sk_test_placeholder"),
            "stripe_webhook_secret": SecretStr("whsec_current"),
            "stripe_webhook_secret_previous": SecretStr("whsec_previous"),
        }
    )
    provider = build_payment_provider(stripe_settings)
    assert isinstance(provider, StripePaymentProvider)
    assert provider._webhook_secrets == ("whsec_current", "whsec_previous")


def _with(**update: Any) -> Any:
    base = {
        "billing_provider": "stripe",
        "stripe_secret_key": SecretStr("sk_test_placeholder"),
        "stripe_webhook_secret": SecretStr("whsec_placeholder"),
    }
    return settings.model_copy(update={**base, **update})


def test_settings_defaults_keep_payments_off() -> None:
    assert settings.billing_provider == "none"
    assert settings.stripe_secret_key is None and settings.stripe_webhook_secret is None
    assert str(settings.stripe_api_base) == "https://api.stripe.com/"
    assert settings.billing_grace_period_days == 7
    assert settings.billing_webhook_tolerance_seconds == 300
    validate_billing(settings)
    snapshot = settings.sanitized_snapshot()["product_completeness"]
    assert snapshot["stripe_secret_key_set"] is False
    assert "stripe_secret_key" not in snapshot


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"stripe_secret_key": None}, "STRIPE_SECRET_KEY"),
        ({"stripe_secret_key": SecretStr("")}, "STRIPE_SECRET_KEY"),
        ({"stripe_webhook_secret": None}, "STRIPE_WEBHOOK_SECRET"),
        (
            {
                "environment": Environment.production,
                "stripe_api_base": AnyHttpUrl("http://stripe-mock:12111"),
            },
            "https",
        ),
        ({"billing_checkout_success_path": "https://evil.example"}, "SUCCESS_PATH"),
        ({"billing_checkout_cancel_path": "//evil.example"}, "CANCEL_PATH"),
    ],
)
def test_settings_validation_rejects_unsafe_stripe_config(
    update: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_billing(_with(**update))


def test_settings_validation_accepts_a_complete_stripe_config() -> None:
    validate_billing(_with())
    validate_billing(_with(stripe_api_base=AnyHttpUrl("http://stripe-mock:12111")))
