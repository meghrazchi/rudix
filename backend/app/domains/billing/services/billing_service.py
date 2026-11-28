"""Billing facade used by ``/billing/*`` (public methods unchanged since before 0.9.0).

With ``BILLING_PROVIDER=none`` every method answers exactly as before (``UsageBilling``).
With a provider, and once the organisation has a provider customer, plan information,
invoices, the portal, and the billing contact come from the provider and the tables the
webhooks fill. Usage summaries and quotas always come from usage data. No card field is
ever read or written.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.billing.providers.base import PaymentProviderError, ProviderCustomer
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.schemas.billing import (
    BillingContact,
    BillingContactUpdateRequest,
    BillingCycle,
    BillingDateRange,
    BillingPlanInfo,
    BillingPlanStatus,
    BillingPortalSession,
    BillingQuota,
    BillingUsageSummary,
    Invoice,
    InvoiceStatus,
)
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.billing_events import aware
from app.domains.billing.services.provider_calls import release_before_provider_call
from app.domains.billing.services.subscription_service import SubscriptionService, provider_error
from app.domains.billing.services.usage_billing import UsageBilling
from app.models.billing import BillingInvoice

_logger = get_logger("billing.service")
_repo = BillingRepository()

PORTAL_PAYMENT_SUMMARY = "Managed securely in the billing portal"
_INVOICE_LIMIT = 24
# ISO 4217 currencies without a minor unit (Stripe's list of zero-decimal currencies).
_ZERO_DECIMAL = frozenset(
    {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv"}
    | {"xaf", "xof", "xpf"}
)
_STATUS_MAP: dict[str, BillingPlanStatus] = {
    "active": BillingPlanStatus.active,
    "trialing": BillingPlanStatus.trialing,
    "past_due": BillingPlanStatus.past_due,
    "unpaid": BillingPlanStatus.past_due,
    "canceled": BillingPlanStatus.cancelled,
    "incomplete_expired": BillingPlanStatus.cancelled,
}
_LIVE = frozenset({"active", "trialing", "past_due", "unpaid"})


def minor_to_major(amount_minor: int, currency: str) -> float:
    if currency.lower() in _ZERO_DECIMAL:
        return float(amount_minor)
    return round(amount_minor / 100, 2)


def _invoice_status(status: str) -> InvoiceStatus:
    try:
        return InvoiceStatus(status)
    except ValueError:
        return InvoiceStatus.open


def _invoice_view(row: BillingInvoice) -> Invoice:
    amount = row.amount_paid_minor if row.status == "paid" else row.amount_due_minor
    return Invoice(
        id=row.number or row.provider_invoice_id,
        date=aware(row.issued_at) or aware(row.created_at) or datetime.now(UTC),
        amount_usd=minor_to_major(int(amount or 0), row.currency),
        status=_invoice_status(row.status),
        download_url=row.hosted_invoice_url,
    )


def _contact_view(customer: ProviderCustomer) -> BillingContact:
    address = customer.address
    return BillingContact(
        email=customer.email,
        name=customer.name,
        address_line1=address.get("address_line1"),
        address_line2=address.get("address_line2"),
        city=address.get("city"),
        state=address.get("state"),
        postal_code=address.get("postal_code"),
        country=address.get("country"),
        tax_id=None,
        payment_method_summary=PORTAL_PAYMENT_SUMMARY,
    )


class BillingService:
    def __init__(self) -> None:
        self._usage = UsageBilling()
        self._subscriptions = SubscriptionService()

    async def _customer_id(self, db_session: AsyncSession, organization_id: UUID) -> str | None:
        if get_payment_provider().name == "none":
            return None
        customer = await _repo.get_customer_for_org(db_session, organization_id)
        return customer.provider_customer_id if customer is not None else None

    async def get_plan_info(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> BillingPlanInfo:
        base = await self._usage.get_plan_info(db_session, organization_id=organization_id)
        if get_payment_provider().name == "none":
            return base
        row = await _repo.current_subscription(db_session, organization_id)
        if row is None:
            return base
        plan = await plan_catalog.get_plan(db_session, row.plan_key, include_inactive=True)
        cycle = {"month": BillingCycle.monthly, "year": BillingCycle.annual}.get(
            row.billing_interval or ""
        )
        live = row.status in _LIVE
        return base.model_copy(
            update={
                "plan_name": plan.display_name if plan is not None else row.plan_key,
                "status": _STATUS_MAP.get(row.status, BillingPlanStatus.unknown),
                "billing_cycle": cycle,
                "renewal_date": aware(row.current_period_end) if live else None,
                "trial_end_date": aware(row.current_period_end)
                if row.status == "trialing"
                else None,
                "can_manage_subscription": True,
                "can_cancel_plan": live and not row.cancel_at_period_end,
            }
        )

    async def get_usage_summary(
        self,
        db_session: AsyncSession,
        *,
        organization_id: UUID,
        range_name: BillingDateRange = BillingDateRange.thirty_days,
    ) -> BillingUsageSummary:
        return await self._usage.get_usage_summary(
            db_session, organization_id=organization_id, range_name=range_name
        )

    async def get_quotas(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> list[BillingQuota]:
        return await self._usage.get_quotas(db_session, organization_id=organization_id)

    async def get_invoices(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> list[Invoice]:
        if await self._customer_id(db_session, organization_id) is None:
            return await self._usage.get_invoices(db_session, organization_id=organization_id)
        rows = await _repo.list_invoices(db_session, organization_id, limit=_INVOICE_LIMIT)
        return [_invoice_view(row) for row in rows if row.status != "draft"]

    async def get_billing_contact(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> BillingContact:
        customer_id = await self._customer_id(db_session, organization_id)
        if customer_id is not None:
            await release_before_provider_call(db_session)
            try:
                return _contact_view(await get_payment_provider().get_customer(customer_id))
            except PaymentProviderError as exc:
                _logger.warning(
                    "billing.contact.provider_unavailable",
                    organization_id=str(organization_id),
                    error_code=exc.code,
                )
        return await self._usage.get_billing_contact(db_session, organization_id=organization_id)

    async def update_billing_contact(
        self,
        db_session: AsyncSession,
        *,
        organization_id: UUID,
        payload: BillingContactUpdateRequest,
    ) -> BillingContact:
        customer_id = await self._customer_id(db_session, organization_id)
        if customer_id is None:
            return await self._usage.update_billing_contact(
                db_session, organization_id=organization_id, payload=payload
            )
        fields = payload.model_dump(exclude_unset=True, exclude={"payment_method_summary"})
        fields.pop("tax_id", None)
        await release_before_provider_call(db_session)
        try:
            customer = await get_payment_provider().update_customer(
                customer_id, fields=fields, idempotency_key=f"rudix-contact-{uuid4()}"
            )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return _contact_view(customer)

    async def create_portal_session(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> BillingPortalSession:
        if await self._customer_id(db_session, organization_id) is None:
            return await self._usage.create_portal_session(
                db_session, organization_id=organization_id
            )
        return await self._subscriptions.portal(db_session, organization_id=organization_id)
