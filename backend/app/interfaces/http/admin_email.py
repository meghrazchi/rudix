"""Admin endpoints for email status, templates, test-send, delivery logs, and preferences."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import get_db_session
from app.domains.email.account.catalog import MESSAGES, message_name
from app.domains.email.repositories.email_delivery import (
    EmailDeliveryLogFilters,
    EmailDeliveryRepository,
)
from app.domains.email.repositories.notification_preferences import (
    NotificationPreferencesRepository,
)
from app.domains.email.samples import sample_context
from app.domains.email.schemas.admin_email import (
    EmailDeliveryCounts,
    EmailDeliveryLogItem,
    EmailDeliveryLogListResponse,
    EmailStatusResponse,
    EmailTemplateItem,
    EmailTemplateListResponse,
)
from app.domains.email.services.template_service import (
    EMAIL_TEMPLATE_ALLOWLIST,
    RenderedEmail,
    is_allowlisted_template,
    render_email,
)
from app.models.enums import EmailDeliveryStatus, EmailEventType, OrganizationRole
from app.models.user import User
from app.rate_limit.dependencies import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/email", tags=["admin-email"])
_delivery_repo = EmailDeliveryRepository()
_prefs_repo = NotificationPreferencesRepository()
_logger = get_logger("events.admin_email")

_ADMIN_ROLES = [OrganizationRole.owner, OrganizationRole.admin]
_MAX_LOG_LIMIT = 200
EmailLanguage = Literal["en", "de", "es", "fr", "ar", "fa"]


class EmailPreviewRequest(BaseModel):
    template_name: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9_]+\.html$",
    )
    context: dict[str, Any] = Field(default_factory=dict)
    # Account emails exist in six languages; other templates are English only.
    language: EmailLanguage = "en"


class EmailPreviewResponse(BaseModel):
    html: str
    subject: str | None = None
    text: str | None = None
    template_name: str


class TestSendRequest(BaseModel):
    recipient_email: str = Field(
        min_length=5, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    )
    event_type: EmailEventType
    template_name: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[a-z0-9_]+\.html$",
    )
    subject: str = Field(min_length=1, max_length=512, default="[Test] Rudix Email Preview")
    context: dict[str, Any] = Field(default_factory=dict)
    language: EmailLanguage = "en"


class TestSendResponse(BaseModel):
    sent: bool
    provider: str
    detail: str | None = None


class NotificationPreferenceItem(BaseModel):
    event_type: str
    email_enabled: bool
    # v090-C1: mandatory types (invites, security alerts) cannot be turned off.
    mandatory: bool = False


class NotificationPreferencesResponse(BaseModel):
    items: list[NotificationPreferenceItem]


class UpdatePreferenceRequest(BaseModel):
    event_type: EmailEventType
    email_enabled: bool


def _unknown_template() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"code": "unknown_template", "message": "Unknown email template"},
    )


def _render_or_422(
    template_name: str,
    context: dict[str, Any],
    *,
    language: str,
    subject: str | None = None,
) -> RenderedEmail:
    """Render with sample values; what the caller sends in ``context`` replaces them."""
    if not is_allowlisted_template(template_name):
        raise _unknown_template()
    try:
        return render_email(
            template_name,
            {**sample_context(template_name), **context},
            subject=subject,
            language=language,
        )
    except Exception as exc:
        _logger.warning(
            "admin.email.template_render_failed",
            template_name=template_name,
            error_type=exc.__class__.__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "template_render_failed",
                "message": "The template could not be rendered with that context.",
            },
        ) from exc


def _provider_configured() -> bool:
    provider = settings.email_provider
    if provider == "resend":
        return settings.resend_api_key is not None
    if provider == "postmark":
        return settings.postmark_server_token is not None
    if provider == "smtp":
        return bool(settings.smtp_host)
    return True


@router.get(
    "/status",
    response_model=EmailStatusResponse,
    summary="Email provider status and last-24h delivery counts (admin only)",
)
async def get_email_status(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(*_ADMIN_ROLES)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> EmailStatusResponse:
    organization_id = UUID(principal.organization_id)  # type: ignore[arg-type]
    counts = await _delivery_repo.count_by_status_since(
        db_session,
        organization_id=organization_id,
        since=datetime.now(UTC) - timedelta(hours=24),
    )
    return EmailStatusResponse(
        enabled=settings.email_enabled,
        provider=settings.email_provider,
        from_address=settings.email_from_address,
        from_name=settings.email_from_name,
        reply_to_set=bool(settings.email_reply_to),
        provider_configured=_provider_configured(),
        test_send_restricted_to_self=settings.is_production,
        deliveries_24h=EmailDeliveryCounts(
            sent=counts.get(EmailDeliveryStatus.sent.value, 0),
            failed=counts.get(EmailDeliveryStatus.failed.value, 0),
            queued=counts.get(EmailDeliveryStatus.queued.value, 0),
        ),
    )


@router.get(
    "/templates",
    response_model=EmailTemplateListResponse,
    summary="List the email templates admins may preview or test-send (admin only)",
)
async def list_email_templates(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(*_ADMIN_ROLES)),
    ],
) -> EmailTemplateListResponse:
    return EmailTemplateListResponse(
        items=[EmailTemplateItem(name=name) for name in EMAIL_TEMPLATE_ALLOWLIST]
    )


@router.post(
    "/preview",
    response_model=EmailPreviewResponse,
    summary="Render an email template to HTML (admin only)",
)
async def preview_email_template(
    payload: EmailPreviewRequest,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(*_ADMIN_ROLES)),
    ],
) -> EmailPreviewResponse:
    rendered = _render_or_422(payload.template_name, payload.context, language=payload.language)
    return EmailPreviewResponse(
        html=rendered.html,
        subject=rendered.subject,
        text=rendered.text,
        template_name=payload.template_name,
    )


async def _ensure_production_recipient(
    db_session: AsyncSession, *, user_id: UUID, recipient: str
) -> None:
    """In production a test email may only go to the caller's own address."""
    user = await db_session.get(User, user_id)
    own_email = (user.email if user is not None else "") or ""
    if not own_email or own_email.strip().lower() != recipient.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "test_send_recipient_restricted",
                "message": "In production a test email can only be sent to your own address.",
            },
        )


@router.post(
    "/test-send",
    response_model=TestSendResponse,
    summary="Send a test email (admin only; in production only to the caller's own address)",
    dependencies=[Depends(enforce_rate_limit(RateLimitScope.admin))],
)
async def test_send_email(
    payload: TestSendRequest,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(*_ADMIN_ROLES)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TestSendResponse:
    from app.domains.email.providers.base import EmailMessage
    from app.domains.email.providers.factory import build_email_provider

    organization_id = UUID(principal.organization_id)  # type: ignore[arg-type]
    user_id = UUID(principal.user_id)
    if settings.is_production:
        await _ensure_production_recipient(
            db_session, user_id=user_id, recipient=payload.recipient_email
        )

    rendered = _render_or_422(
        payload.template_name,
        payload.context,
        language=payload.language,
        subject=payload.subject,
    )
    # An account template says itself which event it belongs to.
    account_message = message_name(payload.template_name)
    event_type = MESSAGES[account_message].event if account_message else payload.event_type

    provider = build_email_provider()
    message = EmailMessage(
        to_address=str(payload.recipient_email),
        subject=rendered.subject,
        html_body=rendered.html,
        text_body=rendered.text,
        from_address=settings.email_from_address,
        from_name=settings.email_from_name,
        reply_to=settings.email_reply_to,
    )
    result = await provider.send(message)

    log_id = await _delivery_repo.create_log(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        event_type=event_type,
        recipient_email=str(payload.recipient_email),
        subject=rendered.subject,
        provider=provider.provider_name,
    )
    await _delivery_repo.update_status(
        db_session,
        log_id=log_id,
        status=EmailDeliveryStatus.sent if result.success else EmailDeliveryStatus.failed,
        provider_message_id=result.provider_message_id,
        error_detail=result.error_detail,
    )
    await db_session.commit()

    _logger.info(
        "admin.email.test_send",
        sent=result.success,
        provider=provider.provider_name,
        template_name=payload.template_name,
        user_id=principal.user_id,
        organization_id=principal.organization_id,
    )

    return TestSendResponse(
        sent=result.success,
        provider=provider.provider_name,
        detail=result.error_detail,
    )


@router.get(
    "/delivery-logs",
    response_model=EmailDeliveryLogListResponse,
    summary="List email delivery logs with filters (admin only)",
)
async def list_delivery_logs(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_roles(*_ADMIN_ROLES)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    status_filter: Annotated[EmailDeliveryStatus | None, Query(alias="status")] = None,
    event_type: EmailEventType | None = None,
    recipient: Annotated[str | None, Query(max_length=255)] = None,
    created_from: Annotated[datetime | None, Query(alias="from")] = None,
    created_to: Annotated[datetime | None, Query(alias="to")] = None,
) -> EmailDeliveryLogListResponse:
    organization_id = UUID(principal.organization_id)  # type: ignore[arg-type]
    # Larger values are clamped (not refused) so existing callers keep working.
    effective_limit = min(limit, _MAX_LOG_LIMIT)
    filters = EmailDeliveryLogFilters(
        status=status_filter,
        event_type=event_type,
        recipient=recipient.strip() if recipient and recipient.strip() else None,
        created_from=created_from,
        created_to=created_to,
    )
    logs = await _delivery_repo.list_logs(
        db_session,
        organization_id=organization_id,
        limit=effective_limit,
        offset=offset,
        filters=filters,
    )
    total = await _delivery_repo.count_logs(
        db_session, organization_id=organization_id, filters=filters
    )
    return EmailDeliveryLogListResponse(
        items=[
            EmailDeliveryLogItem(
                id=str(log.id),
                event_type=log.event_type,
                recipient_email=log.recipient_email,
                subject=log.subject,
                provider=log.provider,
                status=log.status,
                attempt_count=log.attempt_count,
                provider_message_id=log.provider_message_id,
                created_at=log.created_at,
            )
            for log in logs
        ],
        total=total,
        limit=effective_limit,
        offset=offset,
    )


@router.get(
    "/preferences/me",
    response_model=NotificationPreferencesResponse,
    summary="Get current user's email notification preferences",
)
async def get_my_preferences(
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_roles(*[r for r in OrganizationRole]))
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> NotificationPreferencesResponse:
    from app.domains.email.services.email_service import _MANDATORY_EVENT_TYPES

    organization_id = UUID(principal.organization_id)  # type: ignore[arg-type]
    user_id = UUID(principal.user_id)
    prefs = await _prefs_repo.get_preferences(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
    )
    saved = {p.event_type: p.email_enabled for p in prefs}
    items = [
        NotificationPreferenceItem(
            event_type=event_type.value,
            email_enabled=(
                True if event_type in _MANDATORY_EVENT_TYPES else saved.get(event_type.value, True)
            ),
            mandatory=event_type in _MANDATORY_EVENT_TYPES,
        )
        for event_type in EmailEventType
    ]
    return NotificationPreferencesResponse(items=items)


@router.put(
    "/preferences/me",
    response_model=NotificationPreferenceItem,
    summary="Update a single email notification preference",
)
async def update_my_preference(
    payload: UpdatePreferenceRequest,
    principal: Annotated[
        AuthenticatedPrincipal, Depends(require_roles(*[r for r in OrganizationRole]))
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> NotificationPreferenceItem:
    from app.domains.email.services.email_service import _MANDATORY_EVENT_TYPES

    if payload.event_type in _MANDATORY_EVENT_TYPES and not payload.email_enabled:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Cannot opt out of mandatory event type: {payload.event_type.value}",
        )

    organization_id = UUID(principal.organization_id)  # type: ignore[arg-type]
    user_id = UUID(principal.user_id)
    pref = await _prefs_repo.upsert_preference(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        event_type=payload.event_type,
        email_enabled=payload.email_enabled,
    )
    await db_session.commit()
    return NotificationPreferenceItem(
        event_type=pref.event_type,
        email_enabled=pref.email_enabled,
        mandatory=payload.event_type in _MANDATORY_EVENT_TYPES,
    )
