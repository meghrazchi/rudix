"""Plans and subscriptions (0.9.0, R09-03): catalogue, checkout, plan change, cancel, resume.

Viewing needs ``billing:view``; every command needs ``billing:manage``. With
``BILLING_PROVIDER=none`` the commands answer ``409 {"code": "payments_not_configured"}``
(never 501); the catalogue and subscription reads still answer.
"""

from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.schemas import (
    BillingCatalogPlan,
    BillingInterval,
    BillingPlanPrice,
    BillingPlansResponse,
    BillingSubscriptionResponse,
    CancelSubscriptionRequest,
    CheckoutSessionRequest,
    CheckoutSessionResponse,
    PlanChangePreviewResponse,
    PlanChangeRequest,
)
from app.domains.billing.services import plan_catalog
from app.domains.billing.services.subscription_service import (
    BillingCommandError,
    SubscriptionService,
)

router = APIRouter(prefix="/billing", tags=["billing"])

_service = SubscriptionService()
_BILLING_VIEW = "billing:view"
_BILLING_MANAGE = "billing:manage"
_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")
_COMMAND_ERRORS: dict[int | str, dict[str, str]] = {
    400: {"description": "Missing or invalid Idempotency-Key, or a plan/interval not sold."},
    403: {"description": "The caller lacks billing:manage."},
    409: {"description": "payments_not_configured, subscription_exists, or no subscription."},
    502: {"description": "The payment provider could not be reached."},
}

ViewPrincipal = Annotated[AuthenticatedPrincipal, Depends(require_permission(_BILLING_VIEW))]
ManagePrincipal = Annotated[AuthenticatedPrincipal, Depends(require_permission(_BILLING_MANAGE))]
Session = Annotated[AsyncSession, Depends(get_db_session)]


def org_id_of(principal: AuthenticatedPrincipal) -> UUID:
    if principal.organization_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Organization required")
    return UUID(principal.organization_id)


def actor_of(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


def to_http(exc: BillingCommandError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status, detail={"code": exc.code, "message": exc.message}
    )


def _required_key(value: str | None) -> str:
    if value is None or not value.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "idempotency_key_required",
                "message": "Send an Idempotency-Key header",
            },
        )
    return _checked_key(value)


def _checked_key(value: str) -> str:
    key = value.strip()
    if not _IDEMPOTENCY_KEY.fullmatch(key):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "invalid_idempotency_key",
                "message": "Idempotency-Key must be 8-128 letters, digits, or _ . : -",
            },
        )
    return key


IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.get("/plans", response_model=BillingPlansResponse)
async def list_billing_plans(principal: ViewPrincipal, db_session: Session) -> BillingPlansResponse:
    """Active catalogue plans; read from the database, never from the provider."""
    provider = get_payment_provider()
    plans = await plan_catalog.list_active_plans(db_session)
    return BillingPlansResponse(
        provider=provider.name,
        payments_enabled=provider.name != "none",
        plans=[
            BillingCatalogPlan(
                plan_key=plan.plan_key,
                display_name=plan.display_name,
                prices=[
                    BillingPlanPrice(
                        interval=BillingInterval(interval),
                        amount_minor=int(price.get("amount_minor", 0)),
                        currency=str(price.get("currency", "usd")),
                    )
                    for interval, price in sorted(plan.display_prices.items())
                    if interval in ("month", "year")
                ],
                purchasable_intervals=[
                    BillingInterval(interval)
                    for interval in ("month", "year")
                    if plan.price_id(provider.name, interval) is not None
                ],
                quota_limits=plan.quota_limits,
                stage_limits=plan.stage_limits,
            )
            for plan in plans
        ],
    )


@router.get("/subscription", response_model=BillingSubscriptionResponse)
async def get_billing_subscription(
    principal: ViewPrincipal, db_session: Session
) -> BillingSubscriptionResponse:
    return await _service.current_subscription(db_session, organization_id=org_id_of(principal))


@router.post("/checkout-session", response_model=CheckoutSessionResponse, responses=_COMMAND_ERRORS)
async def create_checkout_session(
    payload: CheckoutSessionRequest,
    principal: ManagePrincipal,
    db_session: Session,
    idempotency_key: IdempotencyHeader = None,
) -> CheckoutSessionResponse:
    """Start hosted Checkout; the client redirects to the returned ``https`` URL."""
    key = _required_key(idempotency_key)
    try:
        return await _service.start_checkout(
            db_session,
            organization_id=org_id_of(principal),
            actor_user_id=actor_of(principal),
            plan_key=payload.plan_key,
            interval=payload.interval.value,
            idempotency_key=key,
        )
    except BillingCommandError as exc:
        raise to_http(exc) from None


@router.post(
    "/subscription/preview-change",
    response_model=PlanChangePreviewResponse,
    responses=_COMMAND_ERRORS,
)
async def preview_plan_change(
    payload: PlanChangeRequest, principal: ManagePrincipal, db_session: Session
) -> PlanChangePreviewResponse:
    try:
        return await _service.preview_change(
            db_session,
            organization_id=org_id_of(principal),
            plan_key=payload.plan_key,
            interval=payload.interval.value,
        )
    except BillingCommandError as exc:
        raise to_http(exc) from None


@router.post(
    "/subscription/change", response_model=BillingSubscriptionResponse, responses=_COMMAND_ERRORS
)
async def change_plan(
    payload: PlanChangeRequest,
    principal: ManagePrincipal,
    db_session: Session,
    idempotency_key: IdempotencyHeader = None,
) -> BillingSubscriptionResponse:
    key = _required_key(idempotency_key)
    try:
        return await _service.change_plan(
            db_session,
            organization_id=org_id_of(principal),
            actor_user_id=actor_of(principal),
            plan_key=payload.plan_key,
            interval=payload.interval.value,
            idempotency_key=key,
        )
    except BillingCommandError as exc:
        raise to_http(exc) from None


@router.post(
    "/subscription/cancel", response_model=BillingSubscriptionResponse, responses=_COMMAND_ERRORS
)
async def cancel_subscription(
    principal: ManagePrincipal,
    db_session: Session,
    payload: CancelSubscriptionRequest | None = None,
    idempotency_key: IdempotencyHeader = None,
) -> BillingSubscriptionResponse:
    """Cancel at the end of the period (default) or at once (``at_period_end: false``)."""
    key = _checked_key(idempotency_key) if idempotency_key else uuid4().hex
    try:
        return await _service.cancel(
            db_session,
            organization_id=org_id_of(principal),
            actor_user_id=actor_of(principal),
            at_period_end=payload.at_period_end if payload is not None else True,
            idempotency_key=key,
        )
    except BillingCommandError as exc:
        raise to_http(exc) from None


@router.post(
    "/subscription/resume", response_model=BillingSubscriptionResponse, responses=_COMMAND_ERRORS
)
async def resume_subscription(
    principal: ManagePrincipal,
    db_session: Session,
    idempotency_key: IdempotencyHeader = None,
) -> BillingSubscriptionResponse:
    key = _checked_key(idempotency_key) if idempotency_key else uuid4().hex
    try:
        return await _service.resume(
            db_session,
            organization_id=org_id_of(principal),
            actor_user_id=actor_of(principal),
            idempotency_key=key,
        )
    except BillingCommandError as exc:
        raise to_http(exc) from None
