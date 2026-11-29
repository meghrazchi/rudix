"""``BILLING_PROVIDER=none``: no payment provider (the default, behaviour before 0.9.0).

Plans are assigned by hand and invoices are derived from usage
(:mod:`app.domains.billing.services.usage_billing`). Every provider call answers
``payments_not_configured``, which the routes turn into ``409``.
"""

from __future__ import annotations

from datetime import datetime
from typing import NoReturn

from app.domains.billing.providers.base import (
    BillingEvent,
    CheckoutRequest,
    CheckoutSession,
    PaymentProviderError,
    PlanChangePreview,
    PortalSession,
    ProviderCustomer,
    ProviderInvoice,
    ProviderSubscription,
)


def _not_configured() -> NoReturn:
    raise PaymentProviderError("payments_not_configured")


class NonePaymentProvider:
    name = "none"

    async def create_customer(
        self, *, organization_id: str, name: str | None, email: str | None
    ) -> ProviderCustomer:
        _not_configured()

    async def get_customer(self, customer_id: str) -> ProviderCustomer:
        _not_configured()

    async def update_customer(
        self, customer_id: str, *, fields: dict[str, str | None], idempotency_key: str
    ) -> ProviderCustomer:
        _not_configured()

    async def create_checkout_session(self, request: CheckoutRequest) -> CheckoutSession:
        _not_configured()

    async def create_portal_session(self, *, customer_id: str, return_url: str) -> PortalSession:
        _not_configured()

    async def get_subscription(self, subscription_id: str) -> ProviderSubscription:
        _not_configured()

    async def change_subscription_price(
        self, subscription_id: str, *, price_id: str, idempotency_key: str
    ) -> ProviderSubscription:
        _not_configured()

    async def preview_price_change(
        self, subscription_id: str, *, price_id: str
    ) -> PlanChangePreview:
        _not_configured()

    async def set_cancel_at_period_end(
        self, subscription_id: str, *, cancel: bool, idempotency_key: str
    ) -> ProviderSubscription:
        _not_configured()

    async def cancel_subscription_now(
        self, subscription_id: str, *, idempotency_key: str
    ) -> ProviderSubscription:
        _not_configured()

    async def list_invoices(self, customer_id: str, *, limit: int) -> list[ProviderInvoice]:
        _not_configured()

    def verify_and_parse_webhook(
        self, *, payload: bytes, headers: dict[str, str], now: datetime
    ) -> BillingEvent:
        _not_configured()
