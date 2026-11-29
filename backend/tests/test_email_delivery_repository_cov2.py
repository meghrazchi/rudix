"""Coverage round 2 for EmailDeliveryRepository.increment_attempt (real SQLite session)."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.email.repositories.email_delivery import EmailDeliveryRepository
from app.models import Organization, User
from app.models.email import EmailDeliveryLog
from app.models.enums import EmailDeliveryStatus, EmailEventType


async def test_increment_attempt_counts_retries_for_one_log_only(
    db_session: AsyncSession,
) -> None:
    org = Organization(name="Email Org", slug=f"email-org-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"email-user-{uuid4().hex[:6]}",
        email=f"email-{uuid4().hex[:6]}@example.com",
    )
    db_session.add(user)
    await db_session.flush()

    repo = EmailDeliveryRepository()
    event = next(iter(EmailEventType))
    first = await repo.create_log(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        event_type=event,
        recipient_email="a@example.com",
        subject="s1",
        provider="smtp",
    )
    second = await repo.create_log(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        event_type=event,
        recipient_email="b@example.com",
        subject="s2",
        provider="smtp",
    )

    await repo.increment_attempt(db_session, log_id=first)
    await repo.increment_attempt(db_session, log_id=first)
    await repo.update_status(
        db_session,
        log_id=first,
        status=EmailDeliveryStatus.queued,
        provider_message_id=None,
        error_detail=None,
    )

    rows = {
        row.id: row
        for row in (
            await db_session.execute(
                select(EmailDeliveryLog).execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    }
    assert rows[first].attempt_count == 3
    assert rows[second].attempt_count == 1
