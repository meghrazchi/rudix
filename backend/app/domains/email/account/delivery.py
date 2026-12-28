"""Worker side of the account emails: look up the reader and the names, then send."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.email.account.catalog import MESSAGES
from app.domains.email.account.texts import language_of, language_of_preferences
from app.domains.email.safe_text import frontend_url
from app.domains.email.services.email_service import EmailOutcome, EmailService
from app.domains.team.repositories.invitations import InvitationRepository
from app.domains.team.services.invitation_service import (
    generate_invite_token,
    hash_invite_token,
    is_token_expired,
)
from app.models.api_key import ApiKey
from app.models.custom_role import CustomRole
from app.models.organization import Organization
from app.models.service_account import ServiceAccountToken
from app.models.user import User

INVITATION = "invite"
# These tell someone that they can no longer sign in; all others are for active accounts.
_FOR_INACTIVE = frozenset({"account_deactivated", "member_removed"})
_invitations = InvitationRepository()


@dataclass(frozen=True)
class AccountEmailRequest:
    message_id: UUID
    kind: str
    organization_id: UUID
    user_id: UUID | None
    occurred_at: str
    details: Mapping[str, str]
    # Set only when the address is not stored any more: ``email``, ``name``, ``language``.
    recipient: Mapping[str, str | None] | None = None


@dataclass(frozen=True)
class _Reader:
    email: str
    name: str | None
    language: str | None


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


async def _display_name(session: AsyncSession, value: str | None) -> str | None:
    user_id = _uuid(value)
    if user_id is None:
        return None
    row = await session.execute(select(User.display_name).where(User.id == user_id))
    return row.scalar_one_or_none()


async def _reader(session: AsyncSession, request: AccountEmailRequest) -> _Reader | None:
    if request.recipient is not None:
        email = request.recipient.get("email")
        name, language = request.recipient.get("name"), request.recipient.get("language")
        return _Reader(email, name, language_of(language)) if email else None
    user = await session.get(User, request.user_id) if request.user_id else None
    if user is None or not (user.is_active or request.kind in _FOR_INACTIVE):
        return None
    return _Reader(user.email, user.display_name, language_of_preferences(user.preferences_json))


async def _custom_role_name(
    session: AsyncSession, organization_id: UUID, value: str | None
) -> str | None:
    role_id = _uuid(value)
    if role_id is None:
        return None
    row = await session.execute(
        select(CustomRole.name).where(
            CustomRole.id == role_id, CustomRole.organization_id == organization_id
        )
    )
    return row.scalar_one_or_none()


async def _key_name(session: AsyncSession, request: AccountEmailRequest) -> str | None:
    key_id = _uuid(request.details.get("key_id"))
    if key_id is None:
        return None
    model = ApiKey if request.kind == "api_key_created" else ServiceAccountToken
    row = await session.execute(
        select(model.name).where(
            model.id == key_id, model.organization_id == request.organization_id
        )
    )
    return row.scalar_one_or_none()


async def _context(session: AsyncSession, request: AccountEmailRequest) -> dict[str, object]:
    details, organization_id = request.details, request.organization_id
    organization = await session.execute(
        select(Organization.name).where(Organization.id == organization_id)
    )
    context: dict[str, object] = {
        "org_name": organization.scalar_one_or_none(),
        "actor_name": await _display_name(session, details.get("actor_id")),
        "member_name": await _display_name(session, details.get("member_user_id")),
        "key_name": await _key_name(session, request),
        "occurred_at": request.occurred_at,
    }
    for key in ("role", "old_role", "new_role"):
        custom = await _custom_role_name(session, organization_id, details.get(f"{key}_custom_id"))
        context[key] = custom or details.get(key)
    return context


@dataclass(frozen=True)
class _Invitation:
    context: dict[str, object]
    language: str | None
    attempt_key: str


async def _new_invitation_link(
    session: AsyncSession, request: AccountEmailRequest, reader: _Reader
) -> _Invitation | None:
    """Make the link here, so its token exists only in the message.

    Every attempt makes a new token and replaces the stored hash; the last message sent is the
    one whose link works. None when the invitation was accepted, revoked, or has expired.
    """
    invitation_id = _uuid(request.details.get("invitation_id"))
    invitation = (
        await _invitations.get(
            session, invitation_id=invitation_id, organization_id=request.organization_id
        )
        if invitation_id is not None
        else None
    )
    if (
        invitation is None
        or invitation.status != "pending"
        or invitation.email.lower() != reader.email.lower()
        or is_token_expired(invitation.expires_at)
    ):
        return None
    token = generate_invite_token()
    invitation.token_hash = hash_invite_token(token)
    await session.flush()
    inviter = invitation.invited_by
    expires_at = invitation.expires_at
    left = expires_at.replace(tzinfo=expires_at.tzinfo or UTC) - datetime.now(UTC)
    return _Invitation(
        context={
            "accept_url": frontend_url(f"/accept-invite#token={token}"),
            "inviter_name": inviter.display_name if inviter is not None else None,
            "role": invitation.role,
            # Whole days or hours that are left; the few seconds in the queue do not count.
            "expiry_hours": max(1, round(left.total_seconds() / 3600)),
        },
        language=language_of_preferences(inviter.preferences_json) if inviter else None,
        attempt_key=invitation.token_hash[:12],
    )


async def deliver_account_email(
    session: AsyncSession,
    request: AccountEmailRequest,
    *,
    service: EmailService | None = None,
) -> EmailOutcome | None:
    """Send one account email; None when there is nobody or nothing to tell any more."""
    reader = await _reader(session, request)
    if reader is None:
        return None
    context = await _context(session, request)
    language, attempt_key = reader.language, None
    if request.kind == INVITATION:
        invitation = await _new_invitation_link(session, request, reader)
        if invitation is None:
            return None
        context = {**context, **invitation.context}
        # A new user has no language yet: the language of the person who invites is the best guess.
        language = language or invitation.language
        attempt_key = invitation.attempt_key
    context["recipient_name"] = reader.name
    return await (service or EmailService()).deliver(
        session,
        organization_id=request.organization_id,
        user_id=request.user_id,
        recipient_email=reader.email,
        event_type=MESSAGES[request.kind].event,
        template_name=f"{request.kind}.html",
        template_context=context,
        language=language or "en",
        message_id=request.message_id,
        attempt_key=attempt_key,
    )
