"""SSO (SAML) sign-in routes: discovery, initiate, callback, SP metadata (R09-10, 0.9.0).

Moved from ``auth.py`` unchanged in path and operation; the callback now validates the
response fully (``SSOService.validate_callback``), answers one generic error for every
refusal (the reason goes only to the audit log), accepts only a relative ``RelayState`` next
path, and no longer puts the access token in the redirect URL unless
``SSO_CALLBACK_TOKEN_IN_URL`` is on (legacy, deprecated 0.9.0, removal 1.1.0).
"""

from __future__ import annotations

import base64
import binascii
import urllib.parse
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import SsoResult, record_sso_event
from app.db.session import get_db_session
from app.domains.auth.schemas.auth import AuthSessionResponse
from app.domains.auth.services.session_issuer import issue_session, set_refresh_cookie
from app.domains.sso.schemas.sso import SSODiscoverRequest, SSODiscoverResponse
from app.domains.sso.services.saml_signature import SamlValidationError, load_certificates
from app.domains.sso.services.sso_service import SsoIdentity, SSOService
from app.interfaces.http.auth import (
    _build_session_response,
    _display_name_from_email,
    _repository,
    _select_active_membership,
)
from app.interfaces.http.auth_common import (
    _enforce_auth_rate_limit,
    _ip_address_from_request,
    _record_auth_audit,
)
from app.models.enums import OrganizationRole
from app.models.org_sso_config import OrgSSOConfig
from app.models.organization_member import OrganizationMember
from app.models.user import User

router = APIRouter(prefix="/auth", tags=["auth"])

_sso_service = SSOService()
_logger = get_logger("events.auth.sso")

DEFAULT_NEXT_PATH = "/dashboard"
_MAX_NEXT_LENGTH = 2048
INVALID_SAML_RESPONSE = {
    "code": "invalid_saml_response",
    "message": "The sign-in response from your identity provider could not be accepted. "
    "Try again, or ask your administrator to check the SSO configuration.",
}
CERTIFICATE_MISSING = {
    "code": "sso_certificate_missing",
    "message": "Single sign-on is not available: the identity provider certificate is not "
    "configured. Ask your administrator to import the IdP metadata.",
}


def safe_next_path(value: str | None) -> str:
    """Accept only a relative path (``/x``): no ``//``, backslash, scheme, or control char."""
    if not value or len(value) > _MAX_NEXT_LENGTH:
        return DEFAULT_NEXT_PATH
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return DEFAULT_NEXT_PATH
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return DEFAULT_NEXT_PATH
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return DEFAULT_NEXT_PATH
    return value


def _encode_relay_state(organization_id: str, next_path: str) -> str:
    query = urllib.parse.urlencode({"org": organization_id, "next": next_path})
    return base64.urlsafe_b64encode(query.encode()).decode("utf-8")


def next_path_from_relay_state(relay_state: str | None) -> str:
    """The validated ``next`` path inside a RelayState; the default for anything else."""
    if not relay_state:
        return DEFAULT_NEXT_PATH
    try:
        decoded = base64.urlsafe_b64decode(relay_state.encode("utf-8")).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return DEFAULT_NEXT_PATH
    values = urllib.parse.parse_qs(decoded, keep_blank_values=True).get("next") or []
    return safe_next_path(values[0] if values else None)


def _domain_from_email(email: str) -> str | None:
    parts = email.strip().lower().split("@", maxsplit=1)
    if len(parts) == 2 and parts[1]:
        return parts[1]
    return None


async def _audit_failure(
    db_session: AsyncSession,
    request: Request,
    config: OrgSSOConfig,
    *,
    status_code: int,
    reason: str,
    result: SsoResult = "rejected",
    extra: dict[str, object] | None = None,
) -> None:
    record_sso_event(result, reason)
    _logger.warning(
        "auth.sso.callback.failed",
        organization_id=str(config.organization_id),
        reason=reason,
        status_code=status_code,
    )
    metadata: dict[str, object] = {
        "status_code": status_code,
        "result": "failure",
        "severity": "warning",
        "reason": reason,
        "sso_type": config.sso_type,
    }
    metadata.update(extra or {})
    await _record_auth_audit(
        db_session,
        organization_id=config.organization_id,
        user_id=None,
        action="auth.sso.callback.failed",
        request=request,
        metadata=metadata,
    )
    await db_session.commit()


@router.post("/sso/discover", response_model=SSODiscoverResponse)
async def sso_discover(
    payload: SSODiscoverRequest,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SSODiscoverResponse:
    """Return SSO redirect URL for a given email address, or indicate no SSO is configured."""
    domain = _domain_from_email(payload.email)
    if domain is None:
        return SSODiscoverResponse(sso_enabled=False, sso_type=None, redirect_url=None, domain=None)

    config = await _sso_service.get_config_by_domain(db_session, domain=domain)
    if config is None or not config.enabled:
        return SSODiscoverResponse(
            sso_enabled=False, sso_type=None, redirect_url=None, domain=domain
        )

    org_id_str = str(config.organization_id)
    initiate_url = (
        f"{str(settings.api_base_url).rstrip('/')}"
        f"{settings.api_prefix}/auth/sso/{org_id_str}/initiate"
    )
    return SSODiscoverResponse(
        sso_enabled=True,
        sso_type=config.sso_type,
        redirect_url=initiate_url,
        domain=domain,
    )


async def _limit_initiate(action: str, key: str, limit: int, reason: str) -> None:
    """One sliding-window check for ``sso_initiate``; a refusal is counted and logged."""
    try:
        await _enforce_auth_rate_limit(action=action, key_parts=[key], limit=limit)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            record_sso_event("rate_limited", reason)
            _logger.warning("auth.sso.initiate.rate_limited", reason=reason)
        raise


@router.get("/sso/{organization_id}/initiate")
async def sso_initiate(
    organization_id: str,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    next: str = DEFAULT_NEXT_PATH,
) -> RedirectResponse:
    """Redirect the user to the IdP; the AuthnRequest ID is stored for ``InResponseTo``.

    1.0.0 (B1): limited per client IP before the configuration lookup and per organisation
    before the ``saml_request`` token is written, so a flood answers 429 without writes.
    """
    await _limit_initiate(
        "sso_initiate_ip",
        _ip_address_from_request(request) or "unknown",
        settings.sso_initiate_rate_limit_per_ip_per_minute,
        "initiate_ip_limit",
    )
    config = await _sso_service.get_config_by_org_id_str(
        db_session, organization_id=organization_id
    )
    if config is None or not config.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not configured or enabled for this organization.",
        )

    await _limit_initiate(
        "sso_initiate_org",
        str(config.organization_id),
        settings.sso_initiate_rate_limit_per_org_per_minute,
        "initiate_org_limit",
    )
    relay_state = _encode_relay_state(str(config.organization_id), safe_next_path(next))
    redirect_url = await _sso_service.start_authn(db_session, config, relay_state=relay_state)
    if redirect_url is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SSO configuration is incomplete — IdP SSO URL is missing.",
        )
    await db_session.commit()
    return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)


def _certificate_problem(config: OrgSSOConfig) -> str | None:
    """Reason the configured certificate cannot verify signatures, when signatures are required."""
    if not settings.sso_saml_require_signature:
        return None
    try:
        certificates = load_certificates(config.idp_certificate)
    except SamlValidationError:
        return "saml_certificate_invalid"
    return None if certificates else "sso_certificate_missing"


async def _resolve_user(
    db_session: AsyncSession,
    request: Request,
    config: OrgSSOConfig,
    identity: SsoIdentity,
) -> User:
    """Existing user by email, or a provisioned member; email is marked verified either way."""
    now = datetime.now(UTC)
    sso_org_id: UUID = config.organization_id
    user = await _repository.get_user_by_email(db_session, email=identity.email)
    if user is None:
        if not settings.app_auth_auto_provision_users:
            await _audit_failure(
                db_session,
                request,
                config,
                status_code=status.HTTP_403_FORBIDDEN,
                reason="user_not_found",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User not found and auto-provisioning is disabled.",
            )
        user = User(
            organization_id=sso_org_id,
            external_auth_id=str(uuid4()),
            email=identity.email,
            display_name=identity.display_name or _display_name_from_email(identity.email),
            email_verified_at=now,
            # 1.0.0 (B1): just-in-time users are marked as provisioned by SSO, not "manual".
            provisioned_by="sso",
        )
        db_session.add(user)
        await db_session.flush()
        db_session.add(
            OrganizationMember(
                organization_id=sso_org_id,
                user_id=user.id,
                role=OrganizationRole.member.value,
            )
        )
        await db_session.flush()
        hydrated = await _repository.get_user_by_id(db_session, user_id=user.id)
        if hydrated is None:  # pragma: no cover - the row was flushed just above
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="User provisioning failed.",
            )
        return hydrated
    if not user.is_active:
        await _audit_failure(
            db_session,
            request,
            config,
            status_code=status.HTTP_403_FORBIDDEN,
            reason="user_inactive",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "sso_user_inactive", "message": "This account is deactivated."},
        )
    # An existing user's email is marked verified only after the membership check passes
    # (``sso_callback``), so an IdP cannot verify the address of a user it cannot sign in.
    return user


def _redirect_target(
    session_response: AuthSessionResponse, access_token: str, next_path: str
) -> str:
    frontend_base = str(settings.frontend_base_url).rstrip("/")
    params: dict[str, str] = {"next": next_path, "status": "ok"}
    if settings.sso_callback_token_in_url:
        # Legacy (deprecated 0.9.0, removal 1.1.0): the token reaches logs and history.
        params.update(
            {
                "access_token": access_token,
                "user_id": session_response.user_id,
                "email": session_response.email,
                "role": session_response.role,
                "organization_id": session_response.organization_id or "",
                "session_id": session_response.session_id,
            }
        )
        if session_response.organization_name:
            params["organization_name"] = session_response.organization_name
    return f"{frontend_base}/sso/callback?{urllib.parse.urlencode(params)}"


@router.post("/sso/{organization_id}/callback", response_model=None)
async def sso_callback(
    organization_id: str,
    request: Request,
    response: Response,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    SAMLResponse: Annotated[str | None, Form()] = None,
    RelayState: Annotated[str | None, Form()] = None,
) -> AuthSessionResponse | RedirectResponse:
    """Accept a SAML Response POST from the IdP, validate it, and open an SSO session.

    Browsers (form POST) are redirected to the frontend callback page, which reads the
    session through the refresh cookie; API clients get the session as JSON.
    """
    config = await _sso_service.get_config_by_org_id_str(
        db_session, organization_id=organization_id
    )
    if config is None or not config.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SSO is not configured or enabled for this organization.",
        )

    certificate_problem = _certificate_problem(config)
    if certificate_problem is not None:
        await _audit_failure(
            db_session,
            request,
            config,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            reason=certificate_problem,
            result="misconfigured",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=CERTIFICATE_MISSING
        )

    try:
        if not SAMLResponse:
            raise SamlValidationError("saml_missing")
        identity = await _sso_service.validate_callback(
            db_session, saml_response_b64=SAMLResponse, config=config
        )
    except SamlValidationError as exc:
        await _audit_failure(
            db_session,
            request,
            config,
            status_code=status.HTTP_400_BAD_REQUEST,
            reason=exc.code,
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_SAML_RESPONSE
        ) from exc

    user = await _resolve_user(db_session, request, config, identity)
    try:
        membership = _select_active_membership(user, organization_id=str(config.organization_id))
    except HTTPException:
        await _audit_failure(
            db_session,
            request,
            config,
            status_code=status.HTTP_403_FORBIDDEN,
            reason="membership_missing",
        )
        raise
    if user.email_verified_at is None:
        # The IdP vouched for the address of a member it signs in (R09-10): count it verified.
        user.email_verified_at = datetime.now(UTC)
    # 0.9.0 (R09-02): SSO sessions defer MFA to the identity provider (auth_method=sso).
    issued = await issue_session(
        db_session,
        request=request,
        response=response,
        user=user,
        membership=membership,
        auth_method="sso",
        # 1.0.0 (B1): the MFA exemption holds only in the organisation of this configuration.
        sso_organization_id=config.organization_id,
        audit_action="auth.sso.login.succeeded",
        audit_metadata={
            "sso_type": config.sso_type,
            "idp_entity_id": config.idp_entity_id,
            "sp_initiated": identity.sp_initiated,
            "signed": identity.signed,
            "assertion_id": identity.assertion_id,
        },
    )
    await db_session.commit()
    record_sso_event("success", "ok")
    _logger.info(
        "auth.sso.login.succeeded",
        organization_id=str(config.organization_id),
        user_id=str(user.id),
        sp_initiated=identity.sp_initiated,
    )

    session_response = _build_session_response(
        user=user,
        membership=membership,
        access_token=issued.access_token,
        session_id=issued.session_id,
    )
    next_path = next_path_from_relay_state(RelayState)

    accept = request.headers.get("accept", "")
    content_type = request.headers.get("content-type", "")
    is_browser_post = "application/x-www-form-urlencoded" in content_type and "json" not in accept
    if is_browser_post:
        redirect_response = RedirectResponse(
            url=_redirect_target(session_response, issued.access_token, next_path),
            status_code=status.HTTP_302_FOUND,
        )
        set_refresh_cookie(redirect_response, issued.refresh_token)
        return redirect_response

    return session_response


@router.get("/sso/{organization_id}/metadata")
async def sso_sp_metadata(
    organization_id: str,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    """Return SP SAML metadata XML for the given organization."""
    config = await _sso_service.get_config_by_org_id_str(
        db_session, organization_id=organization_id
    )
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No SSO configuration found for this organization.",
        )

    sp_entity_id = config.sp_entity_id
    sp_acs_url = config.sp_acs_url
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<md:EntityDescriptor"
        ' xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata"'
        f' entityID="{sp_entity_id}">'
        "<md:SPSSODescriptor"
        ' AuthnRequestsSigned="false"'
        ' WantAssertionsSigned="true"'
        ' protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
        "<md:AssertionConsumerService"
        ' Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"'
        f' Location="{sp_acs_url}"'
        ' index="1"/>'
        "</md:SPSSODescriptor>"
        "</md:EntityDescriptor>"
    )
    return Response(content=xml, media_type="application/xml")


__all__ = ["next_path_from_relay_state", "router", "safe_next_path"]
