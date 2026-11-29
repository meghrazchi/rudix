"""Billing beat tasks (0.9.0, R09-03), default queue.

* ``billing.reconcile_subscriptions`` (every ``BILLING_RECONCILE_INTERVAL_SECONDS``): fetch
  each subscription not synced within the interval from the provider and apply it as a
  synthetic event at the provider's timestamp (response ``Date``), then sync its recent
  invoices. Repairs missed or failed webhooks. Idempotent: the synthetic event id is
  ``reconcile:<subscription>:<unix seconds>``, and applying the same state twice writes
  nothing new. A no-op when ``BILLING_PROVIDER=none``. 1.0.0 (B1): the batch's
  ``reconcile_attempted_at`` is written before any provider call, and rows attempted within
  the interval are not due, so failing subscriptions cannot starve the healthy ones.
* ``billing.enforce_grace_periods`` (hourly): a ``past_due`` subscription whose
  ``grace_until`` has passed gets the fallback plan's limits, one audit record
  (``billing.grace_expired``), and one ``billing_warning`` email to owners and billing
  admins. The audit record marks it done, so later runs skip it.

Due rows are listed with ``maintenance_session()`` (the billing tables are lookup tables);
each subscription is fetched from the provider with no session open, then applied in its
own session with its tenant bound (no connection is held across a provider call).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_billing import record_reconcile_run
from app.db.session import SessionLocal, maintenance_session
from app.db.tenant_context import bind_resolved_tenant, bind_session_tenant
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.billing.providers.base import BillingEvent, PaymentProvider
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services.billing_events import (
    apply_invoice,
    aware,
    process_event,
)
from app.domains.billing.services.plan_apply import apply_fallback_plan
from app.models.billing import BillingCustomer, BillingSubscription
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from app.workers import email_tasks
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

RECONCILE_TASK = "billing.reconcile_subscriptions"
ENFORCE_GRACE_TASK = "billing.enforce_grace_periods"
GRACE_EXPIRED_ACTION = "billing.grace_expired"
BATCH_LIMIT = 200
INVOICE_SYNC_LIMIT = 10
_BILLING_ROLES = ("owner", "billing_admin")

_logger = get_logger("events.billing.tasks")
_repo = BillingRepository()
_audit = AuditLogService()
# Indirection so tests can hand in their own session.
session_factory: Any = SessionLocal


async def _due_subscriptions(
    provider: str, cutoff: datetime, now: datetime
) -> list[tuple[UUID, str, str | None]]:
    """``(organization, subscription id, stored customer id)`` for each due subscription.

    The attempt time of the whole batch is committed here, before any provider call.
    """
    async with maintenance_session() as session:
        rows = await _repo.list_due_for_reconcile(
            session, provider=provider, cutoff=cutoff, limit=BATCH_LIMIT
        )
        await _repo.mark_reconcile_attempted(
            session, subscription_ids=[row.id for row in rows], attempted_at=now
        )
        org_ids = {row.organization_id for row in rows}
        customers = (
            await session.execute(
                select(BillingCustomer.organization_id, BillingCustomer.provider_customer_id)
                .where(BillingCustomer.organization_id.in_(org_ids))
                .where(BillingCustomer.provider == provider)
            )
            if org_ids
            else None
        )
        customer_by_org = dict(customers.tuples().all()) if customers is not None else {}
        due = [
            (
                row.organization_id,
                row.provider_subscription_id,
                customer_by_org.get(row.organization_id),
            )
            for row in rows
        ]
        await session.commit()
        return due


async def _reconcile_one(
    provider: PaymentProvider,
    organization_id: UUID,
    subscription_id: str,
    customer_id: str | None,
) -> str:
    fetched = await provider.get_subscription(subscription_id)
    invoices = (
        await provider.list_invoices(customer_id, limit=INVOICE_SYNC_LIMIT)
        if customer_id is not None
        else []
    )
    observed = aware(fetched.observed_at) or datetime.now(UTC)
    event = BillingEvent(
        provider=provider.name,
        event_id=f"reconcile:{subscription_id}:{int(observed.timestamp())}",
        raw_type="reconcile.subscription",
        type="subscription_updated",
        created_at=observed,
        customer_id=fetched.customer_id,
        metadata_organization_id=str(organization_id),
        subscription=fetched,
    )
    digest = hashlib.sha256(repr(fetched).encode("utf-8")).hexdigest()
    async with session_factory() as session:
        outcome = await process_event(session, event, payload_sha256=digest)
        if outcome.status == "rejected":
            await session.commit()
            return "rejected"
        await bind_resolved_tenant(session, organization_id, path="billing_worker")
        for invoice in invoices:
            await apply_invoice(
                session,
                provider=provider.name,
                organization_id=organization_id,
                invoice=invoice,
                event_type="invoice_finalized",
                event_time=observed,
            )
        await session.commit()
    bind_session_tenant(None, None)
    return outcome.status


async def reconcile_subscriptions(now: datetime) -> dict[str, Any]:
    provider = get_payment_provider()
    if provider.name == "none":
        record_reconcile_run("skipped")
        return {"skipped": True}
    cutoff = now - timedelta(seconds=settings.billing_reconcile_interval_seconds)
    due = await _due_subscriptions(provider.name, cutoff, now)
    results: dict[str, int] = {}
    failed = 0
    for organization_id, subscription_id, customer_id in due:
        try:
            status = await _reconcile_one(provider, organization_id, subscription_id, customer_id)
        except Exception as exc:
            failed += 1
            bind_session_tenant(None, None)
            _logger.warning(
                "billing.reconcile.subscription_failed",
                organization_id=str(organization_id),
                error=type(exc).__name__,
            )
            continue
        results[status] = results.get(status, 0) + 1
    outcome = "failed" if due and failed == len(due) else "partial" if failed else "success"
    record_reconcile_run(outcome)
    _logger.info(
        "billing.reconcile.completed", due=len(due), failed=failed, result=outcome, **results
    )
    return {"due": len(due), "failed": failed, "results": results, "result": outcome}


async def _grace_expired(now: datetime) -> list[UUID]:
    """Every expired row, page by page: enforced rows stay ``past_due`` and keep matching,
    so a single page of the oldest would hide newer expiries once it filled up."""
    ids: list[UUID] = []
    after: tuple[datetime, UUID] | None = None
    async with maintenance_session() as session:
        while True:
            rows = await _repo.list_grace_expired(session, now=now, limit=BATCH_LIMIT, after=after)
            ids.extend(row.id for row in rows)
            if len(rows) < BATCH_LIMIT:
                return ids
            last = rows[-1]
            grace_until = last.grace_until
            if grace_until is None:  # pragma: no cover - excluded by the query
                return ids
            after = (grace_until, last.id)


async def _already_enforced(session: AsyncSession, row: BillingSubscription) -> bool:
    """True when this grace period (``grace_until``) was enforced already."""
    grace_until = aware(row.grace_until)
    marker = grace_until.isoformat() if grace_until is not None else None
    stmt = select(AuditLog.metadata_json).where(
        AuditLog.organization_id == row.organization_id,
        AuditLog.action == GRACE_EXPIRED_ACTION,
        AuditLog.resource_id == row.id,
    )
    for metadata in (await session.execute(stmt)).scalars().all():
        if isinstance(metadata, dict) and metadata.get("grace_until") == marker:
            return True
    return False


async def _billing_recipients(
    session: AsyncSession, organization_id: UUID
) -> list[tuple[UUID, str]]:
    rows = await session.execute(
        select(User.id, User.email)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role.in_(_BILLING_ROLES),
        )
        .order_by(User.email)
    )
    return [(user_id, email) for user_id, email in rows.all() if email]


async def _enforce_one(subscription_row_id: UUID, now: datetime) -> bool:
    async with session_factory() as session:
        row = await session.get(BillingSubscription, subscription_row_id)
        if row is None or row.status not in ("past_due", "unpaid"):
            return False
        grace_until = aware(row.grace_until)
        if grace_until is None or grace_until > now:
            return False
        organization_id = row.organization_id
        await bind_resolved_tenant(session, organization_id, path="billing_worker")
        if await _already_enforced(session, row):
            return False
        fallback = await apply_fallback_plan(session, organization_id=organization_id)
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=None,
            action=GRACE_EXPIRED_ACTION,
            resource_type="billing_subscription",
            resource_id=row.id,
            metadata={
                "plan_key": row.plan_key,
                "fallback_plan_key": fallback,
                "grace_until": grace_until.isoformat(),
            },
            required=True,
        )
        recipients = await _billing_recipients(session, organization_id)
        org_name = (
            await session.execute(
                select(Organization.name).where(Organization.id == organization_id)
            )
        ).scalar_one_or_none()
        await session.commit()
    bind_session_tenant(None, None)
    billing_url = f"{str(settings.frontend_base_url).rstrip('/')}/settings?tab=billing"
    for user_id, email in recipients:
        email_tasks.dispatch_email(
            organization_id=str(organization_id),
            user_id=str(user_id),
            recipient_email=email,
            event_type="billing_warning",
            template_name="billing_warning.html",
            subject="Payment overdue: plan limits reduced",
            template_context={
                "warning_title": "Payment overdue",
                "warning_message": (
                    "We could not collect the payment for your subscription and the grace "
                    "period has ended. Your plan limits have been reduced."
                ),
                "billing_url": billing_url,
                "org_name": org_name or "your organization",
            },
        )
    _logger.info(
        "billing.grace.enforced",
        organization_id=str(organization_id),
        fallback_plan_key=fallback,
        recipients=len(recipients),
    )
    return True


async def enforce_grace_periods(now: datetime) -> dict[str, Any]:
    expired = await _grace_expired(now)
    enforced = 0
    for row_id in expired:
        try:
            if await _enforce_one(row_id, now):
                enforced += 1
        except Exception as exc:
            bind_session_tenant(None, None)
            _logger.warning("billing.grace.enforce_failed", error=type(exc).__name__)
    return {"expired": len(expired), "enforced": enforced}


@celery_app.task(name=RECONCILE_TASK, bind=True, base=RudixTask, ignore_result=True)
def reconcile_subscriptions_task(self: RudixTask) -> dict[str, Any]:
    """Repair subscription drift from the provider (no-op without a provider)."""
    return run_async(reconcile_subscriptions(datetime.now(UTC)))


@celery_app.task(name=ENFORCE_GRACE_TASK, bind=True, base=RudixTask, ignore_result=True)
def enforce_grace_periods_task(self: RudixTask) -> dict[str, Any]:
    """Downgrade subscriptions whose payment grace period has ended."""
    return run_async(enforce_grace_periods(datetime.now(UTC)))
