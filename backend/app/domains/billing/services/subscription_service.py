"""Subscription commands: checkout, plan change with proration preview, cancel, resume,
portal, current subscription (R09-03).

Every command needs a configured provider (``BILLING_PROVIDER=stripe``); with ``none`` it
raises ``payments_not_configured`` (409). Provider idempotency keys are namespaced by
organisation, so a client key never collides across tenants. State returned by the
provider is applied locally at once (as a synthetic event at the provider's timestamp);
the webhook that follows is then a no-op or newer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.billing.providers.base import (
    CheckoutRequest,
    PaymentProvider,
    PaymentProviderError,
    ProviderSubscription,
)
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.repositories.billing import (
    LIVE_SUBSCRIPTION_STATUSES,
    BillingRepository,
)
from app.domains.billing.schemas.billing import (
    BillingInterval,
    BillingPortalSession,
    BillingSubscriptionInfo,
    BillingSubscriptionResponse,
    CheckoutSessionResponse,
    PlanChangePreviewResponse,
)
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.billing_events import apply_subscription_state, aware
from app.domains.billing.services.plan_catalog import PlanSnapshot
from app.domains.billing.services.provider_calls import release_before_provider_call
from app.models.billing import BillingSubscription
from app.models.organization import Organization

_logger = get_logger("billing.subscriptions")
_repo = BillingRepository()
_audit = AuditLogService()

_CHECKOUT_BLOCKING_STATUSES = frozenset({"active", "trialing", "past_due", "unpaid"})
_RESOURCE_TYPE = "billing_subscription"


class BillingCommandError(Exception):
    """A safe, typed failure for the HTTP layer: ``code``, status and message only."""

    def __init__(self, code: str, http_status: int, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status
        self.message = message


def _not_configured() -> BillingCommandError:
    return BillingCommandError("payments_not_configured", 409, "Online payments are not configured")


def provider_error(exc: PaymentProviderError) -> BillingCommandError:
    if exc.code == "payments_not_configured":
        return _not_configured()
    if exc.code == "provider_rate_limited":
        return BillingCommandError(exc.code, 503, "The payment provider is busy; try again")
    if exc.code == "provider_rejected":
        return BillingCommandError(exc.code, 400, "The payment provider rejected the request")
    return BillingCommandError(
        "provider_unavailable", 502, "The payment provider could not be reached"
    )


def _frontend_url(path: str) -> str:
    return f"{str(settings.frontend_base_url).rstrip('/')}{path}"


class SubscriptionService:
    def _provider(self) -> PaymentProvider:
        provider = get_payment_provider()
        if provider.name == "none":
            raise _not_configured()
        return provider

    async def _plan_price(
        self, session: AsyncSession, provider: PaymentProvider, plan_key: str, interval: str
    ) -> tuple[PlanSnapshot, str]:
        plan = await plan_catalog.get_plan(session, plan_key)
        if plan is None:
            raise BillingCommandError("billing_plan_not_found", 404, "Billing plan not found")
        price_id = plan.price_id(provider.name, interval)
        if price_id is None:
            raise BillingCommandError(
                "plan_interval_unavailable", 400, "This plan is not sold for that interval"
            )
        return plan, price_id

    async def _live_subscription(
        self, session: AsyncSession, organization_id: UUID, provider: PaymentProvider
    ) -> BillingSubscription:
        row = await _repo.current_subscription(session, organization_id)
        if (
            row is None
            or row.provider != provider.name
            or row.status not in (LIVE_SUBSCRIPTION_STATUSES)
        ):
            raise BillingCommandError(
                "no_active_subscription", 409, "The organization has no active subscription"
            )
        return row

    async def ensure_customer(
        self, session: AsyncSession, *, organization_id: UUID, provider: PaymentProvider
    ) -> str:
        existing = await _repo.get_customer_for_org(session, organization_id)
        if existing is not None:
            return existing.provider_customer_id
        org_name = (
            await session.execute(
                select(Organization.name).where(Organization.id == organization_id)
            )
        ).scalar_one_or_none()
        await release_before_provider_call(session)
        customer = await provider.create_customer(
            organization_id=str(organization_id), name=org_name, email=None
        )
        row = await _repo.add_customer(
            session,
            organization_id=organization_id,
            provider=provider.name,
            customer_id=customer.customer_id,
        )
        return row.provider_customer_id

    async def current_subscription(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> BillingSubscriptionResponse:
        provider = get_payment_provider()
        enabled = provider.name != "none"
        row = await _repo.current_subscription(session, organization_id) if enabled else None
        info = await self._info(session, row) if row is not None else None
        return BillingSubscriptionResponse(
            provider=provider.name, payments_enabled=enabled, subscription=info
        )

    async def _info(
        self, session: AsyncSession, row: BillingSubscription
    ) -> BillingSubscriptionInfo:
        plan = await plan_catalog.get_plan(session, row.plan_key, include_inactive=True)
        interval = row.billing_interval if row.billing_interval in ("month", "year") else None
        return BillingSubscriptionInfo(
            plan_key=row.plan_key,
            plan_name=plan.display_name if plan is not None else row.plan_key,
            status=row.status,
            interval=BillingInterval(interval) if interval else None,
            current_period_start=aware(row.current_period_start),
            current_period_end=aware(row.current_period_end),
            cancel_at_period_end=bool(row.cancel_at_period_end),
            grace_until=aware(row.grace_until),
        )

    async def start_checkout(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        actor_user_id: UUID | str | None,
        plan_key: str,
        interval: str,
        idempotency_key: str,
    ) -> CheckoutSessionResponse:
        provider = self._provider()
        existing = await _repo.current_subscription(session, organization_id)
        if existing is not None and existing.status in _CHECKOUT_BLOCKING_STATUSES:
            raise BillingCommandError(
                "subscription_exists", 409, "The organization already has a subscription"
            )
        plan, price_id = await self._plan_price(session, provider, plan_key, interval)
        try:
            customer_id = await self.ensure_customer(
                session, organization_id=organization_id, provider=provider
            )
            # Also persists a customer mapping created just now.
            await release_before_provider_call(session)
            checkout = await provider.create_checkout_session(
                CheckoutRequest(
                    organization_id=str(organization_id),
                    customer_id=customer_id,
                    price_id=price_id,
                    plan_key=plan.plan_key,
                    interval="year" if interval == "year" else "month",
                    success_url=_frontend_url(settings.billing_checkout_success_path),
                    cancel_url=_frontend_url(settings.billing_checkout_cancel_path),
                    idempotency_key=f"rudix-checkout-{organization_id}-{idempotency_key}",
                )
            )
        except PaymentProviderError as exc:
            await session.commit()  # keep the customer mapping when one was created
            raise provider_error(exc) from None
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=actor_user_id,
            action="billing.checkout_started",
            resource_type=_RESOURCE_TYPE,
            metadata={"plan_key": plan.plan_key, "interval": interval},
        )
        await session.commit()
        _logger.info(
            "billing.checkout.started",
            organization_id=str(organization_id),
            plan_key=plan.plan_key,
            interval=interval,
        )
        return CheckoutSessionResponse(session_id=checkout.session_id, url=checkout.url)

    async def preview_change(
        self, session: AsyncSession, *, organization_id: UUID, plan_key: str, interval: str
    ) -> PlanChangePreviewResponse:
        provider = self._provider()
        row = await self._live_subscription(session, organization_id, provider)
        plan, price_id = await self._plan_price(session, provider, plan_key, interval)
        await release_before_provider_call(session)
        try:
            preview = await provider.preview_price_change(
                row.provider_subscription_id, price_id=price_id
            )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return PlanChangePreviewResponse(
            plan_key=plan.plan_key,
            interval=BillingInterval(interval),
            currency=preview.currency,
            amount_due_minor=preview.amount_due_minor,
            proration_minor=preview.proration_minor,
            next_billing_at=preview.next_billing_at,
        )

    async def change_plan(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        actor_user_id: UUID | str | None,
        plan_key: str,
        interval: str,
        idempotency_key: str,
    ) -> BillingSubscriptionResponse:
        provider = self._provider()
        row = await self._live_subscription(session, organization_id, provider)
        plan, price_id = await self._plan_price(session, provider, plan_key, interval)
        if row.plan_key == plan.plan_key and row.billing_interval == interval:
            raise BillingCommandError("plan_unchanged", 409, "The subscription is on this plan")
        await release_before_provider_call(session)
        try:
            updated = await provider.change_subscription_price(
                row.provider_subscription_id,
                price_id=price_id,
                idempotency_key=f"rudix-change-{organization_id}-{idempotency_key}",
            )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return await self._apply_and_respond(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            provider=provider,
            subscription=updated,
            action="billing.plan_changed",
            metadata={"from_plan": row.plan_key, "to_plan": plan.plan_key, "interval": interval},
        )

    async def cancel(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        actor_user_id: UUID | str | None,
        at_period_end: bool,
        idempotency_key: str,
    ) -> BillingSubscriptionResponse:
        provider = self._provider()
        row = await self._live_subscription(session, organization_id, provider)
        key = f"rudix-cancel-{organization_id}-{idempotency_key}"
        await release_before_provider_call(session)
        try:
            if at_period_end:
                updated = await provider.set_cancel_at_period_end(
                    row.provider_subscription_id, cancel=True, idempotency_key=key
                )
            else:
                updated = await provider.cancel_subscription_now(
                    row.provider_subscription_id, idempotency_key=key
                )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return await self._apply_and_respond(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            provider=provider,
            subscription=updated,
            action="billing.subscription_canceled",
            metadata={"at_period_end": at_period_end},
            deleted=not at_period_end,
        )

    async def resume(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        actor_user_id: UUID | str | None,
        idempotency_key: str,
    ) -> BillingSubscriptionResponse:
        provider = self._provider()
        row = await self._live_subscription(session, organization_id, provider)
        if not row.cancel_at_period_end:
            raise BillingCommandError(
                "subscription_not_canceling", 409, "The subscription is not set to cancel"
            )
        await release_before_provider_call(session)
        try:
            updated = await provider.set_cancel_at_period_end(
                row.provider_subscription_id,
                cancel=False,
                idempotency_key=f"rudix-resume-{organization_id}-{idempotency_key}",
            )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return await self._apply_and_respond(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            provider=provider,
            subscription=updated,
            action="billing.subscription_resumed",
            metadata={},
        )

    async def portal(self, session: AsyncSession, *, organization_id: UUID) -> BillingPortalSession:
        provider = self._provider()
        customer = await _repo.get_customer_for_org(session, organization_id)
        if customer is None:
            raise BillingCommandError(
                "no_billing_customer", 409, "Subscribe to a plan before opening the portal"
            )
        await release_before_provider_call(session)
        try:
            portal = await provider.create_portal_session(
                customer_id=customer.provider_customer_id,
                return_url=_frontend_url("/settings?tab=billing"),
            )
        except PaymentProviderError as exc:
            raise provider_error(exc) from None
        return BillingPortalSession(url=portal.url, expires_at=None)

    async def _apply_and_respond(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        actor_user_id: UUID | str | None,
        provider: PaymentProvider,
        subscription: ProviderSubscription,
        action: str,
        metadata: dict[str, object],
        deleted: bool = False,
    ) -> BillingSubscriptionResponse:
        event_time = aware(subscription.observed_at) or datetime.now(UTC)
        await apply_subscription_state(
            session,
            provider=provider.name,
            organization_id=organization_id,
            subscription=subscription,
            event_time=event_time,
            deleted=deleted,
        )
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=actor_user_id,
            action=action,
            resource_type=_RESOURCE_TYPE,
            metadata=metadata,
        )
        await session.commit()
        _logger.info(action, organization_id=str(organization_id))
        return await self.current_subscription(session, organization_id=organization_id)
