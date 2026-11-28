"""Provider-neutral payment port (0.9.0, R09-03).

Services depend on :class:`PaymentProvider` and these dataclasses only; an adapter maps its
provider's objects onto them. Nothing here carries card data or provider secrets, and
amounts are integers in the currency's minor unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

BillingInterval = Literal["month", "year"]

BillingEventType = Literal[
    "checkout_completed",
    "subscription_created",
    "subscription_updated",
    "subscription_deleted",
    "invoice_paid",
    "invoice_payment_failed",
    "invoice_finalized",
    "ignored",
]

SUBSCRIPTION_EVENT_TYPES: frozenset[str] = frozenset(
    {"subscription_created", "subscription_updated", "subscription_deleted"}
)
INVOICE_EVENT_TYPES: frozenset[str] = frozenset(
    {"invoice_paid", "invoice_payment_failed", "invoice_finalized"}
)

PaymentErrorCode = Literal[
    "provider_unavailable",
    "provider_rejected",
    "provider_rate_limited",
    "provider_not_found",
    "invalid_provider_response",
    "payments_not_configured",
]


class PaymentProviderError(Exception):
    """Typed provider failure. ``code`` and ``status`` are safe to log and return; the
    provider's response body is never kept."""

    def __init__(self, code: PaymentErrorCode, *, status: int | None = None) -> None:
        super().__init__(code)
        self.code: PaymentErrorCode = code
        self.status = status


class WebhookVerificationError(Exception):
    """Webhook rejected: ``invalid_signature`` or ``stale_timestamp`` (before parsing), or
    ``invalid_payload`` (signed, but not an event this adapter can read)."""

    def __init__(
        self, code: Literal["invalid_signature", "stale_timestamp", "invalid_payload"]
    ) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CheckoutRequest:
    organization_id: str
    customer_id: str
    price_id: str
    plan_key: str
    interval: BillingInterval
    success_url: str
    cancel_url: str
    idempotency_key: str


@dataclass(frozen=True)
class CheckoutSession:
    session_id: str
    url: str


@dataclass(frozen=True)
class PortalSession:
    url: str


@dataclass(frozen=True)
class ProviderCustomer:
    customer_id: str
    email: str | None = None
    name: str | None = None
    address: dict[str, str | None] = field(default_factory=dict)
    metadata_organization_id: str | None = None


@dataclass(frozen=True)
class ProviderSubscription:
    subscription_id: str
    customer_id: str | None
    status: str
    price_id: str | None
    item_id: str | None
    interval: str | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    metadata_organization_id: str | None
    # When the provider reported this state (response ``Date`` for fetched objects).
    observed_at: datetime | None = None


@dataclass(frozen=True)
class ProviderInvoice:
    invoice_id: str
    customer_id: str | None
    subscription_id: str | None
    status: str
    number: str | None
    currency: str
    amount_due_minor: int
    amount_paid_minor: int
    hosted_invoice_url: str | None
    invoice_pdf_url: str | None
    period_start: datetime | None
    period_end: datetime | None
    issued_at: datetime | None
    metadata_organization_id: str | None = None


@dataclass(frozen=True)
class PlanChangePreview:
    currency: str
    amount_due_minor: int
    proration_minor: int
    next_billing_at: datetime | None


@dataclass(frozen=True)
class BillingEvent:
    """A provider event normalised for :mod:`billing_events`; ``raw_type`` is the
    provider's own name (kept for the event table and metrics)."""

    provider: str
    event_id: str
    raw_type: str
    type: BillingEventType
    created_at: datetime
    customer_id: str | None = None
    metadata_organization_id: str | None = None
    subscription: ProviderSubscription | None = None
    invoice: ProviderInvoice | None = None
    checkout_subscription_id: str | None = None


@runtime_checkable
class PaymentProvider(Protocol):
    name: str

    async def create_customer(
        self, *, organization_id: str, name: str | None, email: str | None
    ) -> ProviderCustomer: ...

    async def get_customer(self, customer_id: str) -> ProviderCustomer: ...

    async def update_customer(
        self, customer_id: str, *, fields: dict[str, str | None], idempotency_key: str
    ) -> ProviderCustomer: ...

    async def create_checkout_session(self, request: CheckoutRequest) -> CheckoutSession: ...

    async def create_portal_session(
        self, *, customer_id: str, return_url: str
    ) -> PortalSession: ...

    async def get_subscription(self, subscription_id: str) -> ProviderSubscription: ...

    async def change_subscription_price(
        self, subscription_id: str, *, price_id: str, idempotency_key: str
    ) -> ProviderSubscription: ...

    async def preview_price_change(
        self, subscription_id: str, *, price_id: str
    ) -> PlanChangePreview: ...

    async def set_cancel_at_period_end(
        self, subscription_id: str, *, cancel: bool, idempotency_key: str
    ) -> ProviderSubscription: ...

    async def cancel_subscription_now(
        self, subscription_id: str, *, idempotency_key: str
    ) -> ProviderSubscription: ...

    async def list_invoices(self, customer_id: str, *, limit: int) -> list[ProviderInvoice]: ...

    def verify_and_parse_webhook(
        self, *, payload: bytes, headers: dict[str, str], now: datetime
    ) -> BillingEvent: ...
