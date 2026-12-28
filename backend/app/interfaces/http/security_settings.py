from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.dependencies import get_current_principal, require_roles
from app.auth.models import AuthenticatedPrincipal
from app.auth.passwords import (
    PasswordHashConfig,
    build_password_hasher,
    hash_password,
    verify_password,
)
from app.auth.session_repository import AuthSessionRepository
from app.auth.step_up import require_step_up
from app.core.config import settings
from app.db.session import get_db_session
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.auth.services import password_policy
from app.domains.auth.services.login_policy import (
    LoginPolicySnapshot,
    PolicyUpdateError,
    load_policy,
    update_mfa_policy,
)
from app.domains.auth.services.mfa_service import MfaService
from app.domains.email.account.queue import queue_account_email, send_queued_emails
from app.models.governance import OrganizationGovernancePolicy
from app.models.org_sso_config import OrgSSOConfig
from app.models.usage import AuditLog
from app.models.user import User

router = APIRouter(prefix="/security", tags=["security"])

_AUDIT = AuditLogService()
_SESSION_REPO = AuthSessionRepository()
_MFA = MfaService()

_password_hasher = build_password_hasher(
    PasswordHashConfig(
        memory_cost=settings.app_auth_password_hash_memory_cost_kib,
        time_cost=settings.app_auth_password_hash_time_cost,
        parallelism=settings.app_auth_password_hash_parallelism,
        hash_length=settings.app_auth_password_hash_length,
        salt_length=settings.app_auth_password_salt_length,
    )
)

_ADMIN_ROLES = ("owner", "admin")


# ── Response schemas ──────────────────────────────────────────────────────────


class SecurityPosture(BaseModel):
    prompt_injection_protection: bool | None
    citation_validation: bool | None
    tenant_isolation: bool | None
    output_validation: bool | None
    tool_policy_enforced: bool | None
    last_audit_at: str | None


class LoginPolicy(BaseModel):
    domain_allowlist: list[str]
    session_timeout_hours: int | None
    sso_required: bool
    invite_only: bool
    mfa_required: bool
    # 0.9.0 (R09-02), additive: grace period and when the requirement was switched on.
    mfa_grace_period_days: int = 7
    mfa_required_since: datetime | None = None


class LoginPolicyPatch(BaseModel):
    domain_allowlist: list[str] | None = None
    session_timeout_hours: int | None = None
    sso_required: bool | None = None
    invite_only: bool | None = None
    mfa_required: bool | None = None
    mfa_grace_period_days: int | None = Field(default=None, ge=0, le=90)


class AuditEventItem(BaseModel):
    id: str
    event_type: str
    actor_email: str | None
    created_at: str
    summary: str


class AuditEventList(BaseModel):
    items: list[AuditEventItem]
    total: int


# ── Private helpers ───────────────────────────────────────────────────────────


def _parse_device(user_agent: str | None) -> str:
    if not user_agent:
        return "Unknown device"
    ua = user_agent.lower()
    if "chrome" in ua:
        browser = "Chrome"
    elif "firefox" in ua:
        browser = "Firefox"
    elif "safari" in ua:
        browser = "Safari"
    elif "edge" in ua:
        browser = "Edge"
    else:
        browser = "Browser"
    if "windows" in ua:
        os_name = "Windows"
    elif "mac" in ua:
        os_name = "macOS"
    elif "android" in ua:
        os_name = "Android"
    elif "iphone" in ua or "ipad" in ua:
        os_name = "iOS"
    elif "linux" in ua:
        os_name = "Linux"
    else:
        os_name = "Unknown OS"
    return f"{browser} on {os_name}"


_VERB_MAP = {
    "create": "created",
    "update": "updated",
    "delete": "deleted",
    "read": "accessed",
    "answer": "answered",
    "upload": "uploaded",
    "index": "indexed",
    "login": "signed in",
    "logout": "signed out",
    "revoke": "revoked",
    "invite": "invited",
}


def _audit_summary(action: str, resource_type: str) -> str:
    verb = action.split(".")[-1]
    resource = resource_type.replace("_", " ").title()
    friendly = _VERB_MAP.get(verb.lower(), verb)
    return f"{resource} {friendly}"


async def _load_sso(db: AsyncSession, org_uuid: UUID) -> OrgSSOConfig | None:
    result = await db.execute(select(OrgSSOConfig).where(OrgSSOConfig.organization_id == org_uuid))
    return result.scalar_one_or_none()


def _policy_from_sso(
    sso: OrgSSOConfig | None, mfa: LoginPolicySnapshot | None = None
) -> LoginPolicy:
    domain_allowlist: list[str] = []
    sso_required = False
    if sso and sso.enabled:
        sso_required = True
        if sso.domain:
            domain_allowlist = [sso.domain]
    return LoginPolicy(
        domain_allowlist=domain_allowlist,
        session_timeout_hours=None,
        sso_required=sso_required,
        invite_only=False,
        mfa_required=bool(mfa and mfa.mfa_required),
        mfa_grace_period_days=mfa.mfa_grace_period_days if mfa is not None else 7,
        mfa_required_since=mfa.mfa_required_since if mfa is not None else None,
    )


# ── GET /security/sessions ────────────────────────────────────────────────────


async def _audit_security(
    db: AsyncSession,
    principal: AuthenticatedPrincipal,
    request: Request,
    action: str,
    metadata: dict[str, object],
) -> None:
    if not principal.organization_id:
        return
    await _AUDIT.record(
        db,
        organization_id=UUID(principal.organization_id),
        user_id=UUID(principal.user_id),
        action=action,
        resource_type="auth_session",
        resource_id=principal.user_id,
        request_id=request.headers.get("x-request-id"),
        metadata=metadata,
    )


# ── GET /security/login-policy ────────────────────────────────────────────────


@router.get("/login-policy", response_model=LoginPolicy)
async def get_login_policy(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> LoginPolicy:
    if not principal.organization_id:
        return _policy_from_sso(None)
    org_uuid = UUID(principal.organization_id)
    return _policy_from_sso(await _load_sso(db, org_uuid), await load_policy(db, org_uuid))


# ── PATCH /security/login-policy ─────────────────────────────────────────────


@router.patch(
    "/login-policy",
    response_model=LoginPolicy,
    dependencies=[Depends(require_step_up("security.login_policy.update"))],
)
async def update_login_policy(
    body: LoginPolicyPatch,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> LoginPolicy:
    if not principal.organization_id:
        return _policy_from_sso(None)
    org_uuid = UUID(principal.organization_id)
    sso = await _load_sso(db, org_uuid)
    if sso and body.sso_required is not None:
        sso.enabled = body.sso_required
    actor = UUID(principal.user_id)
    try:
        mfa, changed = await update_mfa_policy(
            db,
            organization_id=org_uuid,
            actor_user_id=actor,
            actor_has_factor=await _MFA.has_active_factor(db, actor),
            mfa_required=body.mfa_required,
            grace_period_days=body.mfa_grace_period_days,
            now=datetime.now(UTC),
        )
    except PolicyUpdateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if changed:
        await _audit_security(
            db,
            principal,
            request,
            "security.login_policy.updated",
            {
                "mfa_required": mfa.mfa_required,
                "mfa_grace_period_days": mfa.mfa_grace_period_days,
            },
        )
    await db.commit()
    if sso is not None:
        await db.refresh(sso)
    return _policy_from_sso(sso, mfa)


# ── GET /security/posture ─────────────────────────────────────────────────────


@router.get("/posture", response_model=SecurityPosture)
async def get_security_posture(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SecurityPosture:
    tool_policy_enforced: bool | None = None
    last_audit_at: str | None = None

    if principal.organization_id:
        org_uuid = UUID(principal.organization_id)

        gov_row = await db.execute(
            select(OrganizationGovernancePolicy).where(
                OrganizationGovernancePolicy.organization_id == org_uuid
            )
        )
        gov = gov_row.scalar_one_or_none()
        if gov is not None:
            tool_policy_enforced = gov.admin_only_model_selection

        last_row = await db.execute(
            select(AuditLog.created_at)
            .where(AuditLog.organization_id == org_uuid)
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
        last_ts = last_row.scalar_one_or_none()
        if last_ts is not None:
            last_audit_at = last_ts.isoformat()

    return SecurityPosture(
        prompt_injection_protection=settings.agent_prompt_injection_guard_enabled,
        citation_validation=True,
        tenant_isolation=True,
        output_validation=True,
        tool_policy_enforced=tool_policy_enforced,
        last_audit_at=last_audit_at,
    )


# ── GET /security/audit-events ────────────────────────────────────────────────


@router.get("/audit-events", response_model=AuditEventList)
async def get_audit_events(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))],
    db: Annotated[AsyncSession, Depends(get_db_session)],
    limit: int = Query(default=5, ge=1, le=50),
) -> AuditEventList:
    if not principal.organization_id:
        return AuditEventList(items=[], total=0)

    org_uuid = UUID(principal.organization_id)

    rows = await db.execute(
        select(AuditLog)
        .options(selectinload(AuditLog.user))
        .where(AuditLog.organization_id == org_uuid)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    )
    logs = rows.scalars().all()

    count_row = await db.execute(
        select(func.count(AuditLog.id)).where(AuditLog.organization_id == org_uuid)
    )
    total: int = count_row.scalar_one() or 0

    items = [
        AuditEventItem(
            id=str(log.id),
            event_type=log.action,
            actor_email=log.user.email if log.user else None,
            created_at=log.created_at.isoformat(),
            summary=_audit_summary(log.action, log.resource_type),
        )
        for log in logs
    ]

    return AuditEventList(items=items, total=total)


# ── POST /security/change-password ───────────────────────────────────────────


class ChangePasswordBody(BaseModel):
    current_password: str
    new_password: str
    confirm_new_password: str


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: ChangePasswordBody,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    if principal.auth_provider != "app":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password change is not available for externally managed accounts.",
        )

    if body.new_password != body.confirm_new_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="New password and confirmation do not match.",
        )
    # 0.9.0 (A1): the shared password policy; the length messages are unchanged.
    violations = password_policy.validate(body.new_password, email=principal.email)
    if "too_short" in violations:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"New password must be at least {settings.auth_password_min_length} characters.",
        )
    if "too_long" in violations:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"New password must not exceed {settings.auth_password_max_length} characters.",
        )

    user_uuid = UUID(principal.user_id)
    row = await db.execute(select(User).where(User.id == user_uuid))
    user = row.scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    violations = password_policy.validate(body.new_password, email=user.email)
    if violations:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "password_policy_failed",
                "message": "New password does not meet the password policy.",
                "violations": violations,
                "policy": password_policy.policy_summary(),
            },
        )

    if not user.hashed_password or user.password_state == "unset":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Password change is not available for your account type.",
        )

    if not verify_password(body.current_password, user.hashed_password, _password_hasher):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )

    user.hashed_password = hash_password(body.new_password, _password_hasher)
    user.password_state = "active"
    user.password_changed_at = datetime.now(UTC)

    # Revoke all refresh sessions so all other devices must re-authenticate.
    await _SESSION_REPO.mark_user_sessions_revoked(
        db,
        user_id=user_uuid,
        revoked_at=datetime.now(UTC),
        reason="password_changed",
    )
    await queue_account_email(
        db,
        "password_changed",
        organization_id=UUID(principal.organization_id) if principal.organization_id else None,
        user_id=user_uuid,
    )

    await db.commit()
    await send_queued_emails(db)

    if principal.organization_id:
        await _AUDIT.record(
            db,
            organization_id=UUID(principal.organization_id),
            user_id=user_uuid,
            action="user.password.changed",
            resource_type="user",
            resource_id=principal.user_id,
        )
