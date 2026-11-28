"""Stateful SAML checks: AuthnRequest correlation and assertion replay (R09-10, 0.9.0).

Both use the single-use token store (S1). A request ID is registered when the browser is sent
to the IdP and consumed once by the response that answers it. An assertion ID is registered
when a response is accepted, until the assertion stops being valid, and a second
registration (``DuplicateToken``) is a replay. Keys are prefixed with the organisation so a
response for organisation A never matches state of organisation B. Nothing here commits.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.auth.schemas.one_time_tokens import OneTimeTokenPurpose
from app.domains.auth.services import one_time_tokens
from app.domains.sso.services.saml_signature import SamlValidationError
from app.domains.sso.services.saml_validation import ValidatedAssertion


def _key(organization_id: UUID, value: str) -> str:
    return f"{organization_id}:{value}"


async def remember_request(db: AsyncSession, *, organization_id: UUID, request_id: str) -> None:
    """Store an AuthnRequest ID for ``sso_saml_request_ttl_seconds``."""
    await one_time_tokens.issue(
        db,
        purpose=OneTimeTokenPurpose.saml_request,
        user_id=None,
        organization_id=organization_id,
        ttl_seconds=settings.sso_saml_request_ttl_seconds,
        raw_token=_key(organization_id, request_id),
    )


async def check_correlation(
    db: AsyncSession, *, organization_id: UUID, assertion: ValidatedAssertion
) -> bool:
    """Consume the request a response answers; return whether it was SP-initiated.

    A response with ``InResponseTo`` must answer a stored, unconsumed request of this
    organisation. Without it the response is IdP-initiated and accepted only when
    ``sso_saml_allow_idp_initiated`` is on.
    """
    if assertion.in_response_to is None:
        if not settings.sso_saml_allow_idp_initiated:
            raise SamlValidationError("saml_idp_initiated_disabled")
        return False
    consumed = await one_time_tokens.consume(
        db,
        purpose=OneTimeTokenPurpose.saml_request,
        raw_token=_key(organization_id, assertion.in_response_to),
    )
    if consumed is None or consumed.organization_id != organization_id:
        raise SamlValidationError("saml_in_response_to_unknown")
    return True


async def register_assertion(
    db: AsyncSession, *, organization_id: UUID, assertion: ValidatedAssertion, now: datetime
) -> None:
    """Register the assertion ID until it expires; a second use is refused as a replay."""
    remaining = (assertion.not_on_or_after - now).total_seconds()
    ttl = max(1, int(remaining) + settings.sso_saml_clock_skew_seconds + 1)
    try:
        await one_time_tokens.issue(
            db,
            purpose=OneTimeTokenPurpose.saml_assertion,
            user_id=None,
            organization_id=organization_id,
            ttl_seconds=min(ttl, one_time_tokens.MAX_TTL_SECONDS),
            raw_token=_key(organization_id, assertion.assertion_id),
        )
    except one_time_tokens.DuplicateToken as exc:
        raise SamlValidationError("saml_replay") from exc


__all__ = ["check_correlation", "register_assertion", "remember_request"]
