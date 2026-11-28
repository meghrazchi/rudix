"""Scope of SSO sessions for identities that belong to another organisation (1.0.0, B2).

A Rudix identity is global: one user (keyed by email) can be a member of several
organisations, and ``users.organization_id`` is the organisation that owns the identity (its
home). An organisation's SAML identity provider vouches for that organisation's sign-ins.
When it signs in a user whose home is another organisation (a member it invited), the session
is *foreign*: the IdP is not the identity's authority, so with
``SSO_RESTRICT_FOREIGN_IDENTITY_SESSIONS`` (default true) such a session

- serves only the organisation whose SSO configuration opened it (choosing another one with
  ``x-organization-id`` or the token claim answers 403 ``sso_session_scope``), and
- cannot change the identity itself (second-factor enrolment and removal, recovery codes,
  account deletion; 403 ``sso_session_scope``).

Sessions opened by the identity's home organisation's IdP, password sessions, API keys and
service accounts are unchanged. ``false`` keeps the 0.9.0 behaviour.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from app.auth.errors import CodedAuthorizationError
from app.auth.principal_snapshot import PrincipalSnapshot, SessionSnapshot
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import record_sso_session_scope_refusal

SSO_SESSION_SCOPE = "sso_session_scope"
_ORGANIZATION_MESSAGE = (
    "This sign-in is valid only in the organization whose single sign-on opened it. "
    "Sign in again to use another organization."
)
IDENTITY_MESSAGE = (
    "Account security settings can only be changed after signing in with your own account "
    "or your organization's single sign-on."
)

_logger = get_logger("events.auth.sso_scope")


def sso_organization_of(session: SessionSnapshot) -> UUID | None:
    """The organisation whose SSO opened ``session``; ``None`` for non-SSO sessions.

    A row without ``sso_organization_id`` (written by 0.9.0) falls back to its own
    organisation, which is the SSO organisation for an SSO row (see ``sso_exempts``).
    """
    if session.auth_method != "sso":
        return None
    return session.sso_organization_id or session.organization_id


def is_foreign_identity_session(snapshot: PrincipalSnapshot) -> bool:
    """True for an SSO session opened by an organisation that is not the identity's home."""
    sso_org = sso_organization_of(snapshot.session)
    if sso_org is None:
        return False
    home = snapshot.default_organization_id
    return home is None or str(home) != str(sso_org)


def refuse(
    surface: Literal["organization", "identity"], snapshot: PrincipalSnapshot, **fields: str
) -> None:
    record_sso_session_scope_refusal(surface)
    _logger.warning(
        "auth.sso.session_scope_refused",
        surface=surface,
        user_id=str(snapshot.user_id),
        sso_organization_id=str(sso_organization_of(snapshot.session)),
        **fields,
    )


def enforce_sso_session_organization(snapshot: PrincipalSnapshot, active_org: str) -> None:
    """Raise :class:`CodedAuthorizationError` when a foreign session leaves its organisation."""
    if not settings.sso_restrict_foreign_identity_sessions:
        return
    if not is_foreign_identity_session(snapshot):
        return
    if str(sso_organization_of(snapshot.session)) == active_org:
        return
    refuse("organization", snapshot, organization_id=active_org)
    raise CodedAuthorizationError(SSO_SESSION_SCOPE, _ORGANIZATION_MESSAGE)


__all__ = [
    "IDENTITY_MESSAGE",
    "SSO_SESSION_SCOPE",
    "enforce_sso_session_organization",
    "is_foreign_identity_session",
    "refuse",
    "sso_organization_of",
]
