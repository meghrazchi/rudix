"""Work queued after activation: re-embedding and set-password emails (R17-07, R17-08).

Both only run once the organization is active. Re-embedding goes through the normal
``documents.reindex`` task (the ingestion stages), one task per indexed document. Set-password
emails use the account recovery token and the transactional email service; they are sent only
when the operator asked for them, and only to users the import created.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import get_logger
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.services.apply.env import ApplyEnv
from app.models.enums import DocumentStatus

_logger = get_logger("portability.import")
SUBJECT = "Set your Rudix password"


async def queue_reembed(env: ApplyEnv, org: UUID, task: Any) -> int:
    """Queue every indexed document of the new organization; returns how many."""
    if env.enqueue is None:
        return 0
    documents = env.tables["documents"]
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        rows = (
            await session.execute(
                select(documents.c.id, documents.c.uploaded_by_user_id)
                .where(
                    documents.c.organization_id == org,
                    documents.c.status == DocumentStatus.indexed.value,
                )
                .order_by(documents.c.id)
            )
        ).all()
    for document_id, uploader in rows:
        await env.enqueue(
            task,
            str(document_id),
            organization_id=str(org),
            user_id=str(uploader),
            force=False,
        )
    return len(rows)


async def send_set_password_emails(env: ApplyEnv, org: UUID, user_ids: Sequence[UUID]) -> int:
    """One reset-token email per created user; a failure is counted, never raised."""
    from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
    from app.domains.auth.services import one_time_tokens
    from app.domains.email.services.email_service import EmailService
    from app.models.enums import EmailEventType
    from app.models.user import User

    service = env.email_service or EmailService()
    sent = 0
    for user_id in user_ids:
        async with env.session_factory() as session:
            bind_session_tenant(session, org)
            user = await session.get(User, user_id)
            if user is None or not user.is_active:
                continue
            try:
                ttl = settings.auth_password_reset_token_ttl_seconds
                raw = await one_time_tokens.issue(
                    session,
                    purpose=OneTimeTokenPurpose.password_reset,
                    user_id=user.id,
                    organization_id=org,
                    ttl_seconds=ttl,
                    created_ip=None,
                )
                url = str(settings.frontend_base_url).rstrip("/") + f"/reset-password#token={raw}"
                ok = await service.send_email(
                    session,
                    organization_id=org,
                    user_id=user.id,
                    recipient_email=user.email,
                    event_type=EmailEventType.password_reset,
                    template_name="password_reset.html",
                    template_context={
                        "action_url": url,
                        "recipient_name": user.display_name,
                        "expiry_minutes": ttl // 60,
                        "expiry_hours": max(1, ttl // 3600),
                    },
                    subject=SUBJECT,
                )
                await session.commit()
            except Exception as exc:
                _logger.warning("portability.import.email_failed", error_type=type(exc).__name__)
                continue
            sent += 1 if ok else 0
    return sent
