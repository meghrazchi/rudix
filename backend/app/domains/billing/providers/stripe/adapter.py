"""Stripe adapter for the payment port (API version pinned by ``STRIPE_API_VERSION``).

Hosted Checkout and the Customer Portal only: Rudix never sees card data. Every object
Rudix creates carries ``metadata[organization_id]``; webhooks are verified by
:mod:`webhook_signature` before the body is parsed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.domains.billing.providers.base import (
    BillingEvent,
    BillingEventType,
    CheckoutRequest,
    CheckoutSession,
    PaymentProviderError,
    PlanChangePreview,
    PortalSession,
    ProviderCustomer,
    ProviderInvoice,
    ProviderSubscription,
    WebhookVerificationError,
)
from app.domains.billing.providers.stripe.client import StripeClient
from app.domains.billing.providers.stripe.webhook_signature import (
    SIGNATURE_HEADER,
    verify_signature,
)

PROVIDER_NAME = "stripe"

EVENT_TYPE_MAP: dict[str, BillingEventType] = {
    "checkout.session.completed": "checkout_completed",
    "customer.subscription.created": "subscription_created",
    "customer.subscription.updated": "subscription_updated",
    "customer.subscription.deleted": "subscription_deleted",
    "invoice.paid": "invoice_paid",
    "invoice.payment_failed": "invoice_payment_failed",
    "invoice.finalized": "invoice_finalized",
}

_CONTACT_FIELDS = {"name", "email"}
_ADDRESS_FIELDS = {
    "address_line1": "line1",
    "address_line2": "line2",
    "city": "city",
    "state": "state",
    "postal_code": "postal_code",
    "country": "country",
}


def _ts(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return datetime.fromtimestamp(int(value), tz=UTC)


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _id_of(value: Any) -> str | None:
    """A Stripe reference is an id string, or an expanded object with ``id``."""
    if isinstance(value, dict):
        return _str(value.get("id"))
    return _str(value)


def _metadata_org(obj: dict[str, Any]) -> str | None:
    metadata = obj.get("metadata")
    if isinstance(metadata, dict):
        return _str(metadata.get("organization_id"))
    return None


def _require_https(url: Any) -> str:
    if not isinstance(url, str) or urlsplit(url).scheme != "https" or not urlsplit(url).netloc:
        raise PaymentProviderError("invalid_provider_response")
    return url


def parse_customer(obj: dict[str, Any]) -> ProviderCustomer:
    customer_id = _str(obj.get("id"))
    if customer_id is None:
        raise PaymentProviderError("invalid_provider_response")
    raw_address = obj.get("address") if isinstance(obj.get("address"), dict) else {}
    address = {ours: _str(raw_address.get(theirs)) for ours, theirs in _ADDRESS_FIELDS.items()}
    return ProviderCustomer(
        customer_id=customer_id,
        email=_str(obj.get("email")),
        name=_str(obj.get("name")),
        address=address,
        metadata_organization_id=_metadata_org(obj),
    )


def parse_subscription(
    obj: dict[str, Any], *, observed_at: datetime | None = None
) -> ProviderSubscription:
    subscription_id = _str(obj.get("id"))
    status = _str(obj.get("status"))
    if subscription_id is None or status is None:
        raise PaymentProviderError("invalid_provider_response")
    items = obj.get("items") if isinstance(obj.get("items"), dict) else {}
    data = items.get("data") if isinstance(items.get("data"), list) else []
    first = data[0] if data and isinstance(data[0], dict) else {}
    price = first.get("price") if isinstance(first.get("price"), dict) else {}
    recurring = price.get("recurring") if isinstance(price.get("recurring"), dict) else {}
    return ProviderSubscription(
        subscription_id=subscription_id,
        customer_id=_id_of(obj.get("customer")),
        status=status,
        price_id=_str(price.get("id")),
        item_id=_str(first.get("id")),
        interval=_str(recurring.get("interval")),
        current_period_start=_ts(obj.get("current_period_start")),
        current_period_end=_ts(obj.get("current_period_end")),
        cancel_at_period_end=bool(obj.get("cancel_at_period_end")),
        metadata_organization_id=_metadata_org(obj),
        observed_at=observed_at,
    )


def parse_invoice(obj: dict[str, Any]) -> ProviderInvoice:
    invoice_id = _str(obj.get("id"))
    if invoice_id is None:
        raise PaymentProviderError("invalid_provider_response")
    details = obj.get("subscription_details")
    metadata_org = _metadata_org(obj)
    if metadata_org is None and isinstance(details, dict):
        metadata_org = _metadata_org(details)
    transitions = obj.get("status_transitions")
    finalized = transitions.get("finalized_at") if isinstance(transitions, dict) else None
    currency = _str(obj.get("currency")) or "usd"
    return ProviderInvoice(
        invoice_id=invoice_id,
        customer_id=_id_of(obj.get("customer")),
        subscription_id=_id_of(obj.get("subscription")),
        status=_str(obj.get("status")) or "draft",
        number=_str(obj.get("number")),
        currency=currency.lower()[:3],
        amount_due_minor=int(obj.get("amount_due") or 0),
        amount_paid_minor=int(obj.get("amount_paid") or 0),
        hosted_invoice_url=_str(obj.get("hosted_invoice_url")),
        invoice_pdf_url=_str(obj.get("invoice_pdf")),
        period_start=_ts(obj.get("period_start")),
        period_end=_ts(obj.get("period_end")),
        issued_at=_ts(finalized) or _ts(obj.get("created")),
        metadata_organization_id=metadata_org,
    )


def normalize_event(event: dict[str, Any], *, provider: str = PROVIDER_NAME) -> BillingEvent:
    """Map a verified Stripe event onto :class:`BillingEvent`; unknown types are ``ignored``."""
    event_id = _str(event.get("id"))
    raw_type = _str(event.get("type"))
    created_at = _ts(event.get("created"))
    if event_id is None or raw_type is None or created_at is None:
        raise WebhookVerificationError("invalid_payload")
    normalized: BillingEventType = EVENT_TYPE_MAP.get(raw_type, "ignored")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    obj = data.get("object") if isinstance(data.get("object"), dict) else {}
    base: dict[str, Any] = {
        "provider": provider,
        "event_id": event_id,
        "raw_type": raw_type,
        "created_at": created_at,
    }
    if normalized == "ignored":
        return BillingEvent(type="ignored", **base)
    try:
        if normalized == "checkout_completed":
            metadata_org = _metadata_org(obj) or _str(obj.get("client_reference_id"))
            return BillingEvent(
                type=normalized,
                customer_id=_id_of(obj.get("customer")),
                metadata_organization_id=metadata_org,
                checkout_subscription_id=_id_of(obj.get("subscription")),
                **base,
            )
        if normalized.startswith("subscription_"):
            subscription = parse_subscription(obj, observed_at=created_at)
            return BillingEvent(
                type=normalized,
                customer_id=subscription.customer_id,
                metadata_organization_id=subscription.metadata_organization_id,
                subscription=subscription,
                **base,
            )
        invoice = parse_invoice(obj)
    except PaymentProviderError:
        raise WebhookVerificationError("invalid_payload") from None
    return BillingEvent(
        type=normalized,
        customer_id=invoice.customer_id,
        metadata_organization_id=invoice.metadata_organization_id,
        invoice=invoice,
        **base,
    )


class StripePaymentProvider:
    name = PROVIDER_NAME

    def __init__(
        self,
        *,
        client: StripeClient,
        webhook_secrets: tuple[str, ...],
        webhook_tolerance_seconds: int,
        proration_behavior: str,
    ) -> None:
        self._client = client
        self._webhook_secrets = webhook_secrets
        self._tolerance = webhook_tolerance_seconds
        self._proration = proration_behavior

    async def create_customer(
        self, *, organization_id: str, name: str | None, email: str | None
    ) -> ProviderCustomer:
        body, _ = await self._client.post(
            "/v1/customers",
            data={"name": name, "email": email, "metadata": {"organization_id": organization_id}},
            # One customer per organisation even when two checkouts race (Stripe keeps the
            # key for 24 hours; the unique row in billing_customers covers the rest).
            idempotency_key=f"rudix-customer-{organization_id}",
        )
        return parse_customer(body)

    async def get_customer(self, customer_id: str) -> ProviderCustomer:
        body, _ = await self._client.get(f"/v1/customers/{customer_id}")
        return parse_customer(body)

    async def update_customer(
        self, customer_id: str, *, fields: dict[str, str | None], idempotency_key: str
    ) -> ProviderCustomer:
        data: dict[str, Any] = {k: v for k, v in fields.items() if k in _CONTACT_FIELDS}
        address = {
            theirs: fields[ours] for ours, theirs in _ADDRESS_FIELDS.items() if ours in fields
        }
        if address:
            data["address"] = address
        body, _ = await self._client.post(
            f"/v1/customers/{customer_id}", data=data, idempotency_key=idempotency_key
        )
        return parse_customer(body)

    async def create_checkout_session(self, request: CheckoutRequest) -> CheckoutSession:
        metadata = {"organization_id": request.organization_id, "plan_key": request.plan_key}
        body, _ = await self._client.post(
            "/v1/checkout/sessions",
            data={
                "mode": "subscription",
                "customer": request.customer_id,
                "client_reference_id": request.organization_id,
                "line_items": [{"price": request.price_id, "quantity": 1}],
                "success_url": request.success_url,
                "cancel_url": request.cancel_url,
                "metadata": metadata,
                "subscription_data": {"metadata": metadata},
            },
            idempotency_key=request.idempotency_key,
        )
        session_id = _str(body.get("id"))
        if session_id is None:
            raise PaymentProviderError("invalid_provider_response")
        return CheckoutSession(session_id=session_id, url=_require_https(body.get("url")))

    async def create_portal_session(self, *, customer_id: str, return_url: str) -> PortalSession:
        body, _ = await self._client.post(
            "/v1/billing_portal/sessions",
            data={"customer": customer_id, "return_url": return_url},
            idempotency_key=f"rudix-portal-{customer_id}-{int(datetime.now(UTC).timestamp())}",
        )
        return PortalSession(url=_require_https(body.get("url")))

    async def get_subscription(self, subscription_id: str) -> ProviderSubscription:
        body, observed_at = await self._client.get(f"/v1/subscriptions/{subscription_id}")
        return parse_subscription(body, observed_at=observed_at)

    async def change_subscription_price(
        self, subscription_id: str, *, price_id: str, idempotency_key: str
    ) -> ProviderSubscription:
        current = await self.get_subscription(subscription_id)
        if current.item_id is None:
            raise PaymentProviderError("invalid_provider_response")
        body, observed_at = await self._client.post(
            f"/v1/subscriptions/{subscription_id}",
            data={
                "items": [{"id": current.item_id, "price": price_id}],
                "proration_behavior": self._proration,
            },
            idempotency_key=idempotency_key,
        )
        return parse_subscription(body, observed_at=observed_at)

    async def preview_price_change(
        self, subscription_id: str, *, price_id: str
    ) -> PlanChangePreview:
        current = await self.get_subscription(subscription_id)
        if current.item_id is None:
            raise PaymentProviderError("invalid_provider_response")
        body, _ = await self._client.get(
            "/v1/invoices/upcoming",
            params={
                "customer": current.customer_id,
                "subscription": subscription_id,
                "subscription_items": [{"id": current.item_id, "price": price_id}],
                "subscription_proration_behavior": self._proration,
            },
        )
        lines = body.get("lines") if isinstance(body.get("lines"), dict) else {}
        data = lines.get("data") if isinstance(lines.get("data"), list) else []
        proration = sum(
            int(line.get("amount") or 0)
            for line in data
            if isinstance(line, dict) and line.get("proration") is True
        )
        return PlanChangePreview(
            currency=(_str(body.get("currency")) or "usd").lower()[:3],
            amount_due_minor=int(body.get("amount_due") or 0),
            proration_minor=proration,
            next_billing_at=_ts(body.get("next_payment_attempt")) or _ts(body.get("period_end")),
        )

    async def set_cancel_at_period_end(
        self, subscription_id: str, *, cancel: bool, idempotency_key: str
    ) -> ProviderSubscription:
        body, observed_at = await self._client.post(
            f"/v1/subscriptions/{subscription_id}",
            data={"cancel_at_period_end": cancel},
            idempotency_key=idempotency_key,
        )
        return parse_subscription(body, observed_at=observed_at)

    async def cancel_subscription_now(
        self, subscription_id: str, *, idempotency_key: str
    ) -> ProviderSubscription:
        body, observed_at = await self._client.delete(
            f"/v1/subscriptions/{subscription_id}", idempotency_key=idempotency_key
        )
        return parse_subscription(body, observed_at=observed_at)

    async def list_invoices(self, customer_id: str, *, limit: int) -> list[ProviderInvoice]:
        body, _ = await self._client.get(
            "/v1/invoices", params={"customer": customer_id, "limit": max(1, min(limit, 100))}
        )
        data = body.get("data") if isinstance(body.get("data"), list) else []
        return [parse_invoice(item) for item in data if isinstance(item, dict)]

    def verify_and_parse_webhook(
        self, *, payload: bytes, headers: dict[str, str], now: datetime
    ) -> BillingEvent:
        header = next((v for k, v in headers.items() if k.lower() == SIGNATURE_HEADER), None)
        verify_signature(
            payload=payload,
            header=header,
            secrets=self._webhook_secrets,
            now_unix=int(now.timestamp()),
            tolerance_seconds=self._tolerance,
        )
        try:
            event = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            raise WebhookVerificationError("invalid_payload") from None
        if not isinstance(event, dict):
            raise WebhookVerificationError("invalid_payload")
        return normalize_event(event, provider=self.name)


def build_stripe_provider(
    *,
    secret_key: str,
    webhook_secrets: tuple[str, ...],
    api_base: str,
    api_version: str,
    timeout_seconds: float,
    webhook_tolerance_seconds: int,
    proration_behavior: str,
    transport: httpx.AsyncBaseTransport | None = None,
    retry_wait_seconds: float = 0.5,
) -> StripePaymentProvider:
    client = StripeClient(
        secret_key=secret_key,
        api_base=api_base,
        api_version=api_version,
        timeout_seconds=timeout_seconds,
        transport=transport,
        retry_wait_seconds=retry_wait_seconds,
    )
    return StripePaymentProvider(
        client=client,
        webhook_secrets=webhook_secrets,
        webhook_tolerance_seconds=webhook_tolerance_seconds,
        proration_behavior=proration_behavior,
    )
