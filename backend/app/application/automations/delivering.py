"""Tell the owner that a result is there (AU-05, AU-11).

Owner, role, switches, and read access are checked again: time passed since the run. Notices
within one hour become one; e-mails of 15 minutes become one. Neither holds document text.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.automations.results import visible_parts
from app.application.graph.relation_events import window_end
from app.core.config import settings
from app.core.logging import get_logger
from app.db import session as db_session
from app.db.tenant_context import tenant_context_scope
from app.domains.automations.repositories import automations
from app.domains.automations.services.budget import lock_organization
from app.domains.automations.services.owner import Owner, load_owner
from app.domains.automations.services.switches import stopped_by
from app.domains.email.repositories.notification_preferences import (
    NotificationPreferencesRepository,
)
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.automation import Automation, AutomationOrgSettings
from app.models.automation_result import AutomationResult
from app.models.enums import EmailEventType, NotificationEventType, NotificationSeverity
from app.models.notification import Notification

EMAIL_TASK = "automations.email"
SEND_TASK = "app.workers.email_tasks.send_transactional_email"
EMAIL_WINDOW_SECONDS = 900
_MAX_NAMES = 10
# A delivery that began inside the window may commit a little after its end.
_EMAIL_MARGIN = timedelta(seconds=60)

logger = get_logger("automations.delivering")
_notifications = NotificationRepository()
_preferences = NotificationPreferencesRepository()


async def _claim(
    session: AsyncSession, *, organization_id: UUID, result_id: UUID, now: datetime
) -> bool:
    """A repeated message changes no row and sends nothing."""
    claimed = await session.execute(
        update(AutomationResult)
        .where(
            AutomationResult.organization_id == organization_id,
            AutomationResult.id == result_id,
            AutomationResult.notified_at.is_(None),
        )
        .values(notified_at=now)
        .execution_options(synchronize_session=False)
    )
    return bool(getattr(claimed, "rowcount", 0))


async def _reader(
    session: AsyncSession, *, result: AutomationResult, automation: Automation
) -> tuple[Owner | None, str]:
    """The owner, if they may still see something of the result."""
    if await stopped_by(
        session,
        organization_id=automation.organization_id,
        recipe_key=automation.recipe_key,
    ):
        return None, "stopped"
    owner = await load_owner(
        session, organization_id=automation.organization_id, owner_id=automation.owner_id
    )
    if owner is None or result.owner_id != owner.user_id:
        return None, "owner_gone"
    visible = await visible_parts(
        session, principal=owner.principal, result=result, automation=automation
    )
    if visible.hidden and not visible.parts:
        return None, "nothing_visible"
    return owner, "delivered"


async def _notice(
    session: AsyncSession, *, owner: Owner, result: AutomationResult, name: str, now: datetime
) -> None:
    """A new notice, or one more result in the unread notice of the last hour."""
    since = now - timedelta(minutes=settings.automation_notice_group_minutes)
    open_notice = (
        await session.execute(
            select(Notification)
            .where(
                Notification.organization_id == result.organization_id,
                Notification.user_id == owner.user_id,
                Notification.event_type == NotificationEventType.automation_result.value,
                Notification.is_read.is_(False),
                Notification.created_at > since,
            )
            .order_by(Notification.created_at.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if open_notice is None:
        await _notifications.create_notification(
            session,
            organization_id=result.organization_id,
            user_id=owner.user_id,
            event_type=NotificationEventType.automation_result,
            severity=NotificationSeverity.info,
            title=f"New result: {name}",
            href=f"/automations?result={result.id}",
            source_id="1",
        )
        return
    count = int(open_notice.source_id or "1") + 1
    open_notice.source_id = str(count)
    open_notice.title, open_notice.href = f"{count} new results", "/automations"


async def _wants_email(session: AsyncSession, *, automation: Automation, owner: Owner) -> bool:
    if not (settings.email_enabled and automation.email_enabled and owner.email):
        return False
    allowed = (
        await session.execute(
            select(AutomationOrgSettings.email_allowed).where(
                AutomationOrgSettings.organization_id == automation.organization_id
            )
        )
    ).scalar_one_or_none()
    return allowed is not False and await _preferences.is_email_enabled(
        session,
        organization_id=automation.organization_id,
        user_id=owner.user_id,
        event_type=EmailEventType.automation_result,
    )


async def deliver(
    *,
    result_id: UUID,
    organization_id: UUID,
    now: datetime | None = None,
    session_factory: Callable[[], Any] | None = None,
) -> str:
    current = now or datetime.now(tz=UTC)
    with tenant_context_scope(organization_id):
        async with (session_factory or db_session.SessionLocal)() as session:
            # One delivery per organization at a time, so two results make one notice.
            await lock_organization(session, organization_id=organization_id)
            if not await _claim(
                session, organization_id=organization_id, result_id=result_id, now=current
            ):
                await session.rollback()
                return "already_done"
            result = await session.get(AutomationResult, result_id, populate_existing=True)
            assert result is not None  # just updated
            automation = await automations.get(
                session, organization_id=organization_id, automation_id=result.automation_id
            )
            assert automation is not None
            owner, code = await _reader(session, result=result, automation=automation)
            if owner is not None:
                await _notice(
                    session, owner=owner, result=result, name=automation.name, now=current
                )
                if await _wants_email(session, automation=automation, owner=owner):
                    window, send_at = window_end(current, EMAIL_WINDOW_SECONDS)
                    await outbox.enqueue(
                        session,
                        organization_id=organization_id,
                        task_name=EMAIL_TASK,
                        kwargs={
                            "organization_id": str(organization_id),
                            "user_id": str(owner.user_id),
                            "window": window,
                        },
                        queue=settings.celery_queue_automations,
                        dedupe_key=f"automations:email:{owner.user_id}:{window}",
                        available_at=send_at + _EMAIL_MARGIN,
                    )
            await session.commit()
    logger.info(
        "automations.delivered",
        organization_id=str(organization_id),
        result_id=str(result_id),
        outcome=code,
    )
    return code


async def send_email(
    *,
    organization_id: UUID,
    user_id: UUID,
    window: int,
    session_factory: Callable[[], Any] | None = None,
) -> int:
    """One e-mail with the names of all results told in the window. The e-mail task has its
    own retry; its key stops a second e-mail when this task runs twice."""
    start = datetime.fromtimestamp(window * EMAIL_WINDOW_SECONDS, UTC)
    names: list[str] = []
    with tenant_context_scope(organization_id):
        async with (session_factory or db_session.SessionLocal)() as session:
            rows = await session.execute(
                select(AutomationResult, Automation)
                .join(Automation, Automation.id == AutomationResult.automation_id)
                .where(
                    AutomationResult.organization_id == organization_id,
                    AutomationResult.owner_id == user_id,
                    AutomationResult.notified_at >= start,
                    AutomationResult.notified_at < start + timedelta(seconds=EMAIL_WINDOW_SECONDS),
                    Automation.email_enabled.is_(True),
                )
                .order_by(AutomationResult.notified_at, AutomationResult.id)
            )
            owner: Owner | None = None
            for result, automation in rows.all():
                reader, _ = await _reader(session, result=result, automation=automation)
                if reader is not None and await _wants_email(
                    session, automation=automation, owner=reader
                ):
                    owner = reader
                    names.append(automation.name)
            if owner is None:
                return 0
            base = str(settings.frontend_base_url).rstrip("/")
            subject = f"New result: {names[0]}" if len(names) == 1 else f"{len(names)} new results"
            await outbox.enqueue(
                session,
                organization_id=organization_id,
                task_name=SEND_TASK,
                kwargs={
                    "organization_id": str(organization_id),
                    "user_id": str(owner.user_id),
                    "recipient_email": owner.email,
                    "event_type": EmailEventType.automation_result.value,
                    "template_name": "automation_result.html",
                    "template_context": {
                        "names": names[:_MAX_NAMES],
                        "more": max(0, len(names) - _MAX_NAMES),
                        "results_url": f"{base}/automations",
                        "manage_url": f"{base}/automations?tab=mine",
                    },
                    "subject": subject,
                },
                queue=settings.celery_queue_email,
                dedupe_key=f"automations:email:sent:{owner.user_id}:{window}",
            )
            await session.commit()
            await outbox.publish_after_commit(session)
    return len(names)
