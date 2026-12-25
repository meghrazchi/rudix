"""Tells people that an issue was opened (R19-04).

Everything is written in the transaction that opens the issue: in-app notifications, email and
webhook dispatches (outbox rows), and the realtime hint (published after commit). Nothing is
sent when that transaction rolls back, and a redelivery finds the cursor moved. Messages
carry the title template, the severity, and a link; no actor, document, or text.

Who: active owners, admins, and security admins, the roles with ``ai_security:view``. When:
the severity is at least ``AI_SECURITY_NOTIFY_MIN_SEVERITY``, or the policy's action is
``alert``. Email is limited to one per person, detector, and hour, so a burst of issues
cannot flood a mailbox; the issue list shows them all.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.realtime.publisher import record_realtime_event
from app.core.config import settings
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.domains.realtime.events import AI_SECURITY_ISSUE, Audience, RealtimeEvent
from app.domains.webhooks.services.event_delivery import enqueue_webhook_event
from app.models.ai_security import AiSecurityIssue, IssueSeverity, PolicyAction
from app.models.enums import NotificationEventType, NotificationSeverity, OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

WEBHOOK_EVENT = "ai_security.issue_opened"
VIEWER_ROLES = (
    OrganizationRole.owner.value,
    OrganizationRole.admin.value,
    OrganizationRole.security_admin.value,
)
MAX_RECIPIENTS = 50
_EMAIL_TASK = "app.workers.email_tasks.send_transactional_email"
_ORDER = [item.value for item in IssueSeverity]
_notifications = NotificationRepository()


def should_notify(severity: str, action: str) -> bool:
    minimum = settings.ai_security_notify_min_severity
    return action == PolicyAction.alert or _ORDER.index(severity) >= _ORDER.index(minimum)


async def _recipients(session: AsyncSession, organization_id: UUID) -> list[tuple[UUID, str]]:
    rows = await session.execute(
        select(User.id, User.email)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role.in_(VIEWER_ROLES),
            User.is_active.is_(True),
        )
        .order_by(User.id)
        .limit(MAX_RECIPIENTS)
    )
    return [(row[0], row[1]) for row in rows.all()]


def issue_url(issue_id: UUID) -> str:
    return f"/admin/ai-security/issues/{issue_id}"


async def _notify(session: AsyncSession, issue: AiSecurityIssue) -> None:
    now = datetime.now(UTC)
    urgent = issue.severity in {IssueSeverity.high, IssueSeverity.critical}
    for user_id, email in await _recipients(session, issue.organization_id):
        await _notifications.create_notification(
            session,
            organization_id=issue.organization_id,
            user_id=user_id,
            event_type=NotificationEventType.security_warning,
            severity=NotificationSeverity.error if urgent else NotificationSeverity.warning,
            title="AI security issue opened",
            message=f"{issue.title} (severity: {issue.severity})",
            href=issue_url(issue.id),
            source_id=str(issue.id),
        )
        if not settings.email_enabled or not email:
            continue
        await outbox.enqueue(
            session,
            organization_id=issue.organization_id,
            task_name=_EMAIL_TASK,
            dedupe_key=f"ai_security.email:{issue.organization_id}:{user_id}:"
            f"{issue.detector}:{now:%Y%m%d%H}",
            kwargs={
                "organization_id": str(issue.organization_id),
                "user_id": str(user_id),
                "recipient_email": email,
                "event_type": "security_alert",
                "template_name": "security_alert.html",
                "template_context": {
                    "alert_message": f"AI Protect opened an issue: {issue.title}.",
                    "details": f"Severity: {issue.severity}.",
                    "occurred_at": f"{issue.last_seen_at:%Y-%m-%d %H:%M}",
                    "action_url": str(settings.frontend_base_url).rstrip("/") + issue_url(issue.id),
                },
                "subject": "AI security issue opened in your workspace",
            },
        )


def publish_issue_change(session: AsyncSession, issue: AiSecurityIssue) -> None:
    record_realtime_event(
        session,
        RealtimeEvent.build(
            AI_SECURITY_ISSUE,
            organization_id=issue.organization_id,
            payload={"issue_id": issue.id, "status": issue.status},
            audience=Audience.of(roles=VIEWER_ROLES),
        ),
    )


async def announce_issue(session: AsyncSession, issue: AiSecurityIssue, *, action: str) -> None:
    """Called once, when the issue is opened. The caller commits."""
    publish_issue_change(session, issue)
    await enqueue_webhook_event(
        session,
        organization_id=issue.organization_id,
        event_type=WEBHOOK_EVENT,
        source_id=issue.id,
        data={
            "issue_id": str(issue.id),
            "detector": issue.detector,
            "threat_type": issue.threat_type,
            "severity": issue.severity,
            "opened_at": issue.first_seen_at.isoformat(),
        },
    )
    if should_notify(issue.severity, action):
        await _notify(session, issue)
