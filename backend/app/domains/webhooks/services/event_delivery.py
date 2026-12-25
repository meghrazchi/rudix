"""Sends one application event to the organization's webhooks (1.9.0, R19-04).

``enqueue_webhook_event`` writes a pending delivery and an outbox row per subscribed webhook in
the caller's transaction. ``deliver_event`` posts it through the egress guard, records the
outcome, and schedules the next attempt as another outbox row with a backoff.

Payloads hold identifiers and fixed words only. They are NOT signed: only a hash of the
signing secret is stored (F166), so no ``X-Rudix-Signature-256`` can be computed. A receiver
should treat an event as a hint and read the record through the API.

Delivery is at least once: a worker killed between the POST and the commit sends again, with
the same ``X-Rudix-Delivery-ID``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.egress_guard import EgressBlockedError, guarded_post
from app.core.logging import get_logger
from app.db.json_lists import json_list_contains
from app.db.session import SessionLocal
from app.models.webhook import WEBHOOK_EVENT_TYPES, Webhook, WebhookDelivery

DELIVER_TASK = "webhooks.deliver_event"
MAX_WEBHOOKS = 50
MAX_ATTEMPTS = 5
MAX_BACKOFF_SECONDS = 3600
_TIMEOUT_SECONDS = 10.0

_logger = get_logger("events.webhooks")


async def _schedule(
    session: AsyncSession, delivery: WebhookDelivery, attempt: int, delay_seconds: int = 0
) -> None:
    await outbox.enqueue(
        session,
        organization_id=delivery.organization_id,
        task_name=DELIVER_TASK,
        kwargs={
            "organization_id": str(delivery.organization_id),
            "delivery_id": str(delivery.id),
            "attempt": attempt,
        },
        dedupe_key=f"{DELIVER_TASK}:{delivery.id}:{attempt}",
        available_at=datetime.now(UTC) + timedelta(seconds=delay_seconds),
    )


async def enqueue_webhook_event(
    session: AsyncSession,
    *,
    organization_id: UUID,
    event_type: str,
    source_id: UUID,
    data: dict[str, str],
) -> int:
    """Returns the number of webhooks that will get the event. The caller commits."""
    if event_type not in WEBHOOK_EVENT_TYPES:
        raise ValueError(f"unknown webhook event type {event_type!r}")
    rows = await session.execute(
        select(Webhook)
        .where(
            Webhook.organization_id == organization_id,
            Webhook.status == "active",
            json_list_contains(session, Webhook.event_types, event_type),
        )
        .order_by(Webhook.created_at, Webhook.id)
        .limit(MAX_WEBHOOKS + 1)
    )
    subscribed = list(rows.scalars().all())
    if len(subscribed) > MAX_WEBHOOKS:
        subscribed.pop()
        _logger.warning(
            "webhooks.event_subscribers_capped",
            organization_id=str(organization_id),
            event_type=event_type,
            limit=MAX_WEBHOOKS,
        )
    for webhook in subscribed:
        delivery = WebhookDelivery(
            webhook_id=webhook.id,
            organization_id=organization_id,
            event_type=event_type,
            payload={
                "event": event_type,
                "webhook_id": str(webhook.id),
                "organization_id": str(organization_id),
                "source_id": str(source_id),
                "data": data,
            },
            status="pending",
            attempt_count=0,
        )
        session.add(delivery)
        await session.flush()
        await _schedule(session, delivery, 1)
    return len(subscribed)


def _limits(policy: Any) -> tuple[int, int]:
    """``(attempts, backoff seconds)`` of the webhook's retry policy, inside hard limits."""
    values = policy if isinstance(policy, dict) else {}
    attempts, backoff = values.get("max_attempts"), values.get("backoff_seconds")
    return (
        min(max(attempts, 1), MAX_ATTEMPTS) if isinstance(attempts, int) else 1,
        min(max(backoff, 1), MAX_BACKOFF_SECONDS) if isinstance(backoff, int) else 60,
    )


async def _post(url: str, delivery_id: UUID, body: dict[str, Any]) -> tuple[int | None, str | None]:
    """``(HTTP status, safe error)``; the response body is not kept."""
    try:
        response = await guarded_post(
            url,
            target="webhook",
            timeout=_TIMEOUT_SECONDS,
            content=json.dumps(body, separators=(",", ":")).encode(),
            headers={
                "Content-Type": "application/json",
                "X-Rudix-Timestamp": str(int(datetime.now(UTC).timestamp())),
                "X-Rudix-Webhook-ID": str(body["webhook_id"]),
                "X-Rudix-Delivery-ID": str(delivery_id),
                "X-Rudix-Event": str(body["event"]),
            },
        )
        return response.status_code, None
    except EgressBlockedError as exc:
        return None, f"Delivery blocked: {exc}"
    except httpx.TimeoutException:
        return None, "Request timed out"
    except Exception as exc:
        return None, f"Delivery error: {type(exc).__name__}"


async def _load(
    session: AsyncSession, organization_id: UUID, delivery_id: UUID, attempt: int, *, lock: bool
) -> tuple[WebhookDelivery, Webhook] | None:
    """The delivery when this attempt is still due, else ``None`` (redelivered or disabled)."""
    stmt = (
        select(WebhookDelivery, Webhook)
        .join(Webhook, Webhook.id == WebhookDelivery.webhook_id)
        .where(
            WebhookDelivery.id == delivery_id,
            WebhookDelivery.organization_id == organization_id,
            WebhookDelivery.status == "pending",
            WebhookDelivery.attempt_count == attempt - 1,
            Webhook.status == "active",
        )
    )
    if lock:
        stmt = stmt.with_for_update(of=WebhookDelivery)
    row = (await session.execute(stmt)).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def deliver_event(
    organization_id: UUID,
    delivery_id: UUID,
    attempt: int,
    *,
    session_factory: Callable[[], Any] = SessionLocal,
) -> str:
    from app.application.ai_security.activity_sources import emit_webhook_send

    async with session_factory() as session:
        found = await _load(session, organization_id, delivery_id, attempt, lock=False)
        if found is None:
            return "skipped"
        url, body = found[1].url, dict(found[0].payload)
    # No connection is held during the outbound call (R04-01).
    status_code, error = await _post(url, delivery_id, body)
    delivered = status_code is not None and 200 <= status_code < 300
    async with session_factory() as session, session.begin():
        found = await _load(session, organization_id, delivery_id, attempt, lock=True)
        if found is None:
            return "skipped"
        delivery, webhook = found
        attempts, backoff = _limits(webhook.retry_policy)
        final = delivered or attempt >= attempts
        delivery.attempt_count = attempt
        delivery.http_status_code = status_code
        delivery.error_message = error
        delivery.status = "delivered" if delivered else "failed" if final else "pending"
        delivery.next_retry_at = None
        if final:
            await emit_webhook_send(
                session,
                organization_id=organization_id,
                webhook_id=webhook.id,
                delivery_id=delivery.id,
                actor_user_id=None,
                delivered=delivered,
            )
        else:
            delay = min(backoff * 2 ** (attempt - 1), MAX_BACKOFF_SECONDS)
            delivery.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
            await _schedule(session, delivery, attempt + 1, delay)
        outcome = delivery.status
    _logger.info(
        "webhooks.event_delivery",
        organization_id=str(organization_id),
        delivery_id=str(delivery_id),
        attempt=attempt,
        outcome=outcome,
        http_status_code=status_code,
    )
    return outcome
