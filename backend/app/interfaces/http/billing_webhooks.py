"""Payment provider webhooks (0.9.0, R09-03): ``POST /billing/webhooks/{provider}``.

Unauthenticated; the provider's signature is the credential. The raw body (at most 1 MiB)
is verified before it is parsed: ``400 invalid_signature`` / ``stale_timestamp``. A
duplicate answers ``200``. A processing failure rolls back, marks the event ``failed`` and
answers ``500`` so the provider retries; the retry processes it again. Logs carry only the
event id and type, never the payload.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.metrics_billing import observe_webhook_lag, record_webhook_event
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.billing.providers.base import (
    BillingEvent,
    PaymentProviderError,
    WebhookVerificationError,
)
from app.domains.billing.providers.factory import get_payment_provider
from app.domains.billing.services.billing_events import (
    fetch_checkout_subscription,
    mark_failed,
    process_event,
)

router = APIRouter(prefix="/billing/webhooks", tags=["billing"])
_logger = get_logger("billing.webhooks")

MAX_WEBHOOK_BYTES = 1024 * 1024


class BillingWebhookAck(BaseModel):
    received: bool
    status: str


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


async def _read_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_WEBHOOK_BYTES:
        raise _error(413, "payload_too_large", "Webhook body is too large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_WEBHOOK_BYTES:
            raise _error(413, "payload_too_large", "Webhook body is too large")
        chunks.append(chunk)
    return b"".join(chunks)


async def _record_failure(
    db_session: AsyncSession, event: BillingEvent, *, payload_sha256: str, error_code: str
) -> None:
    await db_session.rollback()
    # The failed attempt may have bound its tenant; the event row is a lookup row with no
    # tenant yet, so write it unbound.
    bind_session_tenant(db_session, None)
    try:
        await mark_failed(db_session, event, payload_sha256=payload_sha256, error_code=error_code)
        await db_session.commit()
    except Exception as exc:  # the provider retries either way
        await db_session.rollback()
        _logger.warning(
            "billing.webhook.mark_failed_error",
            event_id=event.event_id,
            error=type(exc).__name__,
        )


@router.post(
    "/{provider}",
    response_model=BillingWebhookAck,
    summary="Receive a signed payment provider event",
    responses={
        400: {"description": "invalid_signature, stale_timestamp, or invalid_payload."},
        404: {"description": "The provider is not the configured one."},
        413: {"description": "Body larger than 1 MiB."},
        500: {"description": "Processing failed; the event is marked failed for a retry."},
    },
)
async def receive_billing_webhook(
    provider: str,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> BillingWebhookAck:
    configured = get_payment_provider()
    if configured.name == "none" or provider != configured.name:
        raise _error(404, "unknown_billing_provider", "No such billing provider")
    body = await _read_body(request)
    received_at = datetime.now(UTC)
    try:
        event = configured.verify_and_parse_webhook(
            payload=body, headers=dict(request.headers), now=received_at
        )
    except WebhookVerificationError as exc:
        record_webhook_event(configured.name, "unknown", exc.code)
        _logger.warning("billing.webhook.rejected", provider=configured.name, reason=exc.code)
        raise _error(status.HTTP_400_BAD_REQUEST, exc.code, "Webhook rejected") from None
    payload_sha256 = hashlib.sha256(body).hexdigest()
    observe_webhook_lag(configured.name, (received_at - event.created_at).total_seconds())
    try:
        # Provider first, database second: no transaction is open during the fetch.
        checkout_subscription = await fetch_checkout_subscription(configured, event)
        outcome = await process_event(
            db_session,
            event,
            payload_sha256=payload_sha256,
            checkout_subscription=checkout_subscription,
        )
        await db_session.commit()
    except Exception as exc:
        error_code = exc.code if isinstance(exc, PaymentProviderError) else "processing_error"
        await _record_failure(
            db_session, event, payload_sha256=payload_sha256, error_code=error_code
        )
        record_webhook_event(configured.name, event.type, "failed")
        _logger.error(
            "billing.webhook.failed",
            event_id=event.event_id,
            event_type=event.raw_type,
            error=type(exc).__name__,
        )
        raise _error(500, "webhook_processing_failed", "Webhook processing failed") from None
    record_webhook_event(configured.name, event.type, outcome.status)
    _logger.info(
        "billing.webhook.handled",
        event_id=event.event_id,
        event_type=event.raw_type,
        result=outcome.status,
    )
    return BillingWebhookAck(received=True, status=outcome.status)
