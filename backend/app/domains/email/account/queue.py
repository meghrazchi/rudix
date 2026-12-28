"""Queue account emails where an account changes.

``queue_account_email`` writes an outbox row in the transaction of the change, so the email
exists only if the change does; ``send_queued_emails`` publishes it right after the commit, and
the relay task publishes what the broker did not take. Neither fails the request.

The arguments are ids and role names: the worker looks up names and addresses when it sends.
Only when the address is gone by then (a deleted account, an old address) does
``send_email_to_address`` pass it, straight to the broker and never through the database.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_email import record_email_message
from app.db.tenant_context import bind_resolved_tenant, get_current_tenant_id
from app.domains.email.account.catalog import MESSAGES
from app.models.user import User

ACCOUNT_EMAIL_TASK = "app.workers.account_email_tasks.send_account_email"

_logger = get_logger("events.account_email")


def _arguments(
    kind: str, organization_id: UUID, details: dict[str, UUID | str | None]
) -> dict[str, object]:
    return {
        "message_id": str(uuid4()),
        "kind": kind,
        "organization_id": str(organization_id),
        "occurred_at": f"{datetime.now(UTC):%Y-%m-%d %H:%M}",
        "details": {key: str(value) for key, value in details.items() if value is not None},
    }


async def queue_account_email(
    session: AsyncSession,
    kind: str,
    *,
    organization_id: UUID | None,
    user_id: UUID,
    dedupe_key: str | None = None,
    later: bool = False,
    **details: UUID | str | None,
) -> bool:
    """Queue ``kind`` for ``user_id`` in the caller's transaction; False when nothing was queued.

    A second call with the same ``dedupe_key`` queues nothing. ``later`` leaves the row to the
    relay task, so the request does not wait for the broker.
    """
    if not settings.email_enabled:
        return False
    if organization_id is None:
        _logger.warning("account_email.no_organization", kind=kind, user_id=str(user_id))
        return False
    queued = await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=ACCOUNT_EMAIL_TASK,
        kwargs={**_arguments(kind, organization_id, details), "user_id": str(user_id)},
        dedupe_key=dedupe_key,
        available_at=datetime.now(UTC) if later else None,
    )
    if queued is None:
        return False
    record_email_message(MESSAGES[kind].event.value, "queued")
    return True


async def send_queued_emails(session: AsyncSession) -> None:
    """Publish what this session queued. Call it after the commit; it never raises."""
    if not settings.email_enabled:
        return
    try:
        await outbox.publish_after_commit(session)
    except Exception as exc:
        # The rows are committed: the relay task publishes them.
        _logger.warning("account_email.publish_failed", error_type=type(exc).__name__)


async def queue_account_locked(session: AsyncSession, user: User) -> None:
    """At most one per user and window, so failed sign-ins cannot fill a mailbox."""
    if not settings.email_enabled:
        return
    window = settings.email_account_locked_cooldown_hours * 3600
    bucket = int(datetime.now(UTC).timestamp()) // window
    # A signed-in user can work in another organization than the home one; the row belongs to
    # the organization of the session. Before the sign-in there is none yet: bind the home one.
    organization_id = session.info.get("organization_id") or get_current_tenant_id()
    if organization_id is None:
        organization_id = await bind_resolved_tenant(
            session, user.organization_id, path="auth_audit"
        )
    await queue_account_email(
        session,
        "account_locked",
        organization_id=organization_id,
        user_id=user.id,
        dedupe_key=f"account_email.locked:{user.id}:{window}:{bucket}",
        later=True,
    )


def _publish(arguments: dict[str, object]) -> None:
    from app.workers.account_email_tasks import send_account_email

    send_account_email.apply_async(kwargs=arguments)


async def send_email_to_address(
    kind: str,
    *,
    organization_id: UUID | None,
    address: str,
    name: str | None,
    language: str | None,
) -> None:
    """Send to an address that is no longer stored. Call it after the commit; never raises."""
    if not settings.email_enabled or organization_id is None:
        return
    arguments = {
        **_arguments(kind, organization_id, {}),
        "user_id": None,
        "recipient": {"email": address, "name": name, "language": language},
    }
    event_type = MESSAGES[kind].event.value
    try:
        await asyncio.to_thread(_publish, arguments)
    except Exception as exc:
        _logger.warning("account_email.dispatch_failed", kind=kind, error_type=type(exc).__name__)
        record_email_message(event_type, "queue_failed")
        return
    record_email_message(event_type, "queued")
