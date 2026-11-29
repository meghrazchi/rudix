"""Apply provider events (webhooks and synthetic reconcile/API events) to billing state.

Rules (R09-03):

* Every event is recorded once in ``billing_webhook_events`` (unique ``provider, event_id``);
  a duplicate of a processed or ignored event is a successful no-op. A ``failed`` event is
  processed again when the provider retries.
* The organisation comes from ``billing_customers`` when a row exists for the customer;
  metadata is never trusted over that row (a mismatch is ``failed`` with ``org_mismatch``).
  Metadata alone is used only when no customer row exists, and then creates the mapping.
* The tenant is bound (``bind_resolved_tenant``) before any tenant-table write.
* Subscription events older than ``last_event_created_at`` are ignored (out-of-order
  delivery). Invoice rows are always upserted, but never move back from a final status,
  and an old invoice event never changes the subscription status.
* ``active``/``trialing`` apply the plan's limits; a deletion applies the fallback plan;
  a failed payment starts the grace period; a paid invoice ends it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache_invalidation import mark_dirty
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_billing import record_payment_failure
from app.db.tenant_context import (
    apply_tenant_context,
    bind_resolved_tenant,
    bind_session_tenant,
)
from app.domains.billing.providers.base import (
    SUBSCRIPTION_EVENT_TYPES,
    BillingEvent,
    PaymentProvider,
    ProviderInvoice,
    ProviderSubscription,
)
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.plan_apply import apply_fallback_plan, apply_plan_limits
from app.models.billing import (
    BILLING_SUBSCRIPTION_STATUSES,
    BillingInvoice,
    BillingSubscription,
    BillingWebhookEvent,
)
from app.models.organization import Organization

_logger = get_logger("billing.events")
_repo = BillingRepository()

EventOutcomeStatus = Literal["processed", "ignored", "duplicate", "rejected"]
_PLAN_STATUSES = frozenset({"active", "trialing"})
_DUNNING_STATUSES = frozenset({"past_due", "unpaid"})
_ENDED_STATUSES = frozenset({"canceled", "incomplete_expired"})
_FINAL_INVOICE_STATUSES = frozenset({"paid", "void", "uncollectible"})
_RETRYABLE_EVENT_STATUSES = frozenset({"failed", "received"})
UNKNOWN_PLAN_KEY = "unknown"


class OrganizationMismatchError(Exception):
    """The event's metadata names a different organisation than the stored mapping."""


@dataclass(frozen=True)
class EventOutcome:
    status: EventOutcomeStatus
    error_code: str | None = None
    organization_id: UUID | None = None


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _parse_uuid(value: str | None) -> UUID | None:
    if not value:
        return None
    try:
        return UUID(value)
    except ValueError:
        return None


async def resolve_organization(
    session: AsyncSession, *, provider: str, customer_id: str | None, metadata_org: str | None
) -> UUID | None:
    meta = _parse_uuid(metadata_org)
    if customer_id:
        customer = await _repo.get_customer(session, provider=provider, customer_id=customer_id)
        if customer is not None:
            if meta is not None and meta != customer.organization_id:
                raise OrganizationMismatchError
            return customer.organization_id
    if meta is None:
        return None
    exists = await session.execute(select(Organization.id).where(Organization.id == meta))
    if exists.scalar_one_or_none() is None:
        return None
    existing = await _repo.get_customer_for_org(session, meta)
    if existing is not None:
        if customer_id and existing.provider_customer_id != customer_id:
            raise OrganizationMismatchError
        return meta
    if customer_id:
        await _repo.add_customer(
            session, organization_id=meta, provider=provider, customer_id=customer_id
        )
    return meta


def _grace_deadline(now: datetime) -> datetime:
    return now + timedelta(days=settings.billing_grace_period_days)


async def apply_subscription_state(
    session: AsyncSession,
    *,
    provider: str,
    organization_id: UUID,
    subscription: ProviderSubscription,
    event_time: datetime,
    deleted: bool = False,
) -> tuple[BillingSubscription, bool]:
    """Upsert the subscription row; ``(row, False)`` when the state is older than stored."""
    now = datetime.now(UTC)
    row = await _repo.get_subscription(
        session, provider=provider, subscription_id=subscription.subscription_id
    )
    if row is not None and row.organization_id != organization_id:
        raise OrganizationMismatchError
    last = aware(row.last_event_created_at) if row is not None else None
    if row is not None and last is not None and event_time < last:
        return row, False
    mapped = await plan_catalog.plan_for_price(
        session, provider=provider, price_id=subscription.price_id
    )
    status = "canceled" if deleted else subscription.status
    if status not in BILLING_SUBSCRIPTION_STATUSES:
        status = "incomplete"
    previous_status = row.status if row is not None else None
    if row is None:
        row = BillingSubscription(
            organization_id=organization_id,
            provider=provider,
            provider_subscription_id=subscription.subscription_id,
            plan_key=mapped[0] if mapped else UNKNOWN_PLAN_KEY,
            status=status,
        )
        session.add(row)
    elif mapped:
        row.plan_key = mapped[0]
    row.status = status
    row.billing_interval = (mapped[1] if mapped else None) or subscription.interval
    row.current_period_start = subscription.current_period_start
    row.current_period_end = subscription.current_period_end
    row.cancel_at_period_end = subscription.cancel_at_period_end
    row.last_event_created_at = event_time
    row.last_synced_at = now
    if status in _DUNNING_STATUSES:
        if row.grace_until is None:
            row.grace_until = _grace_deadline(now)
    else:
        row.grace_until = None
    await session.flush()
    await _apply_plan_effects(session, row, previous_status=previous_status)
    mark_dirty(session, org_ids=[organization_id])
    return row, True


async def _apply_plan_effects(
    session: AsyncSession, row: BillingSubscription, *, previous_status: str | None
) -> None:
    if row.status in _PLAN_STATUSES:
        plan = await plan_catalog.get_plan(session, row.plan_key, include_inactive=True)
        if plan is not None:
            await apply_plan_limits(session, organization_id=row.organization_id, plan=plan)
    elif row.status in _ENDED_STATUSES and previous_status not in _ENDED_STATUSES:
        await apply_fallback_plan(session, organization_id=row.organization_id)


async def apply_invoice(
    session: AsyncSession,
    *,
    provider: str,
    organization_id: UUID,
    invoice: ProviderInvoice,
    event_type: str,
    event_time: datetime,
) -> bool:
    """Upsert the invoice and move the subscription; ``False`` when the status move is stale."""
    subscription = None
    if invoice.subscription_id:
        subscription = await _repo.get_subscription(
            session, provider=provider, subscription_id=invoice.subscription_id
        )
        if subscription is not None and subscription.organization_id != organization_id:
            raise OrganizationMismatchError
    await _upsert_invoice(
        session, provider=provider, organization_id=organization_id, invoice=invoice
    )
    if event_type == "invoice_payment_failed":
        record_payment_failure(provider)
    if subscription is None or event_type == "invoice_finalized":
        return True
    if subscription.status in _ENDED_STATUSES:
        # A late payment on an ended subscription records the invoice only: it never
        # reopens the subscription (past_due would block a new checkout, paid would
        # restore the paid plan's limits).
        return True
    last = aware(subscription.last_event_created_at)
    if last is not None and event_time < last:
        return False
    now = datetime.now(UTC)
    previous_status = subscription.status
    if event_type == "invoice_payment_failed":
        subscription.status = "past_due"
        if subscription.grace_until is None:
            subscription.grace_until = _grace_deadline(now)
    elif event_type == "invoice_paid" and subscription.status in (
        _DUNNING_STATUSES | {"incomplete"}
    ):
        subscription.status = "active"
        subscription.grace_until = None
    subscription.last_event_created_at = event_time
    await session.flush()
    await _apply_plan_effects(session, subscription, previous_status=previous_status)
    mark_dirty(session, org_ids=[organization_id])
    return True


async def _upsert_invoice(
    session: AsyncSession, *, provider: str, organization_id: UUID, invoice: ProviderInvoice
) -> BillingInvoice:
    row = await _repo.get_invoice(session, provider=provider, invoice_id=invoice.invoice_id)
    if row is None:
        row = BillingInvoice(
            organization_id=organization_id,
            provider=provider,
            provider_invoice_id=invoice.invoice_id,
            status=invoice.status,
            currency=invoice.currency,
        )
        session.add(row)
    elif row.organization_id != organization_id:
        raise OrganizationMismatchError
    elif row.status in _FINAL_INVOICE_STATUSES and invoice.status not in _FINAL_INVOICE_STATUSES:
        return row
    row.status = invoice.status
    row.number = invoice.number
    row.currency = invoice.currency
    row.amount_due_minor = invoice.amount_due_minor
    row.amount_paid_minor = invoice.amount_paid_minor
    row.hosted_invoice_url = invoice.hosted_invoice_url
    row.invoice_pdf_url = invoice.invoice_pdf_url
    row.period_start = invoice.period_start
    row.period_end = invoice.period_end
    row.issued_at = invoice.issued_at
    await session.flush()
    return row


async def _record(
    session: AsyncSession, event: BillingEvent, payload_sha256: str
) -> BillingWebhookEvent | None:
    """The event row to process, or ``None`` for a duplicate of a finished event."""
    # Locked (Postgres): a concurrent retry of a failed event waits here, then sees the
    # finished status and is a duplicate instead of applying the event a second time.
    existing = await _repo.get_event(
        session, provider=event.provider, event_id=event.event_id, for_update=True
    )
    if existing is not None:
        return existing if existing.status in _RETRYABLE_EVENT_STATUSES else None
    row = BillingWebhookEvent(
        provider=event.provider,
        event_id=event.event_id,
        event_type=event.raw_type[:128],
        event_created_at=event.created_at,
        status="received",
        payload_sha256=payload_sha256,
    )
    return await _repo.insert_event(session, row)


async def fetch_checkout_subscription(
    provider: PaymentProvider, event: BillingEvent
) -> ProviderSubscription | None:
    """The subscription a completed checkout names, fetched before any database work so no
    transaction (and no pooled connection or event-row lock) is held across the call."""
    if event.type != "checkout_completed" or not event.checkout_subscription_id:
        return None
    return await provider.get_subscription(event.checkout_subscription_id)


async def process_event(
    session: AsyncSession,
    event: BillingEvent,
    *,
    payload_sha256: str,
    checkout_subscription: ProviderSubscription | None = None,
) -> EventOutcome:
    """Record and apply one event in the caller's transaction (the caller commits).

    Makes no provider call: a checkout event's subscription is passed in
    (:func:`fetch_checkout_subscription`).

    Starts unbound: the event row has no tenant until the organisation is resolved, and a
    tenant left on the session by earlier work would hide it from the lookup policy.
    """
    bind_session_tenant(session, None)
    await apply_tenant_context(session)
    row = await _record(session, event, payload_sha256)
    if row is None:
        return EventOutcome(status="duplicate")
    now = datetime.now(UTC)
    if event.type == "ignored":
        return _finish(row, now, "ignored", "unhandled_event_type")
    try:
        organization_id = await resolve_organization(
            session,
            provider=event.provider,
            customer_id=event.customer_id,
            metadata_org=event.metadata_organization_id,
        )
    except OrganizationMismatchError:
        return _reject(row, now, event)
    if organization_id is None:
        return _finish(row, now, "ignored", "unresolved_organization")
    # Written while no tenant is bound: once bound, the lookup policy hides the row's
    # NULL organisation from the UPDATE.
    row.organization_id = organization_id
    await session.flush()
    await bind_resolved_tenant(session, organization_id, path="billing_webhook")
    try:
        applied = await _dispatch(session, event, organization_id, checkout_subscription)
    except OrganizationMismatchError:
        return _reject(row, now, event)
    if not applied:
        return _finish(row, now, "ignored", "stale_event", organization_id)
    return _finish(row, now, "processed", None, organization_id)


async def _dispatch(
    session: AsyncSession,
    event: BillingEvent,
    organization_id: UUID,
    checkout_subscription: ProviderSubscription | None,
) -> bool:
    if event.type in SUBSCRIPTION_EVENT_TYPES and event.subscription is not None:
        _, applied = await apply_subscription_state(
            session,
            provider=event.provider,
            organization_id=organization_id,
            subscription=event.subscription,
            event_time=event.created_at,
            deleted=event.type == "subscription_deleted",
        )
        return applied
    if event.invoice is not None:
        return await apply_invoice(
            session,
            provider=event.provider,
            organization_id=organization_id,
            invoice=event.invoice,
            event_type=event.type,
            event_time=event.created_at,
        )
    if event.type == "checkout_completed" and checkout_subscription is not None:
        fetched = checkout_subscription
        _, applied = await apply_subscription_state(
            session,
            provider=event.provider,
            organization_id=organization_id,
            subscription=fetched,
            event_time=max(event.created_at, aware(fetched.observed_at) or event.created_at),
        )
        return applied
    return True


def _finish(
    row: BillingWebhookEvent,
    now: datetime,
    status: Literal["processed", "ignored"],
    error_code: str | None,
    organization_id: UUID | None = None,
) -> EventOutcome:
    row.status = status
    row.error_code = error_code
    row.processed_at = now
    return EventOutcome(status=status, error_code=error_code, organization_id=organization_id)


def _reject(row: BillingWebhookEvent, now: datetime, event: BillingEvent) -> EventOutcome:
    row.status = "failed"
    row.error_code = "org_mismatch"
    row.processed_at = now
    _logger.warning(
        "billing.webhook.org_mismatch", event_id=event.event_id, event_type=event.raw_type
    )
    return EventOutcome(status="rejected", error_code="org_mismatch")


async def mark_failed(
    session: AsyncSession, event: BillingEvent, *, payload_sha256: str, error_code: str
) -> None:
    """After a rollback: record the event as ``failed`` so a provider retry reprocesses it.

    A row another delivery already finished (``processed``/``ignored``) is left as it is: the
    event was handled, and marking it failed would make a later retry apply it again.
    """
    existing = await _repo.get_event(session, provider=event.provider, event_id=event.event_id)
    if existing is not None and existing.status not in _RETRYABLE_EVENT_STATUSES:
        return
    if existing is None:
        existing = BillingWebhookEvent(
            provider=event.provider,
            event_id=event.event_id,
            event_type=event.raw_type[:128],
            event_created_at=event.created_at,
            payload_sha256=payload_sha256,
        )
        session.add(existing)
    existing.status = "failed"
    existing.error_code = error_code[:64]
    existing.processed_at = datetime.now(UTC)
    await session.flush()
