from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.owner_changes import pause_all_of
from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.auth.passwords import PasswordHashConfig, build_password_hasher
from app.auth.step_up import require_step_up
from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import get_db_session
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.auth.schemas.account import PasswordPolicyErrorResponse
from app.domains.email.account.queue import queue_account_email, send_queued_emails
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.plan_enforcement_service import plan_enforcement_service
from app.domains.team.repositories.invitations import InvitationRepository
from app.domains.team.repositories.team import TeamRepository
from app.domains.team.schemas.team import (
    InviteTeamMemberRequest,
    InviteTeamMemberResponse,
    SetMemberPasswordRequest,
    SetMemberPasswordResponse,
    TeamMemberDetailResponse,
    TeamMemberListResponse,
    TeamMemberRemoveResponse,
    TeamMemberResponse,
    UpdateTeamMemberRoleRequest,
)
from app.domains.team.services.invitation_service import (
    generate_invite_token,
    hash_invite_token,
    invite_expires_at,
)
from app.domains.team.services.member_account import deactivate_member, set_password
from app.domains.team.services.role_grants import ensure_may_act_on, ensure_may_grant
from app.domains.team.services.team_service import TeamService
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.permissions import PermissionType

_ALREADY_MEMBER = (
    "This person is already a member of your organization. "
    "To change the role, use the role action in the list of members."
)

router = APIRouter(prefix="/team", tags=["team"])
team_repository = TeamRepository()
invitation_repository = InvitationRepository()
team_service = TeamService()
audit_log_service = AuditLogService()
team_logger = get_logger("events.team")

_password_hasher = build_password_hasher(
    PasswordHashConfig(
        memory_cost=settings.app_auth_password_hash_memory_cost_kib,
        time_cost=settings.app_auth_password_hash_time_cost,
        parallelism=settings.app_auth_password_hash_parallelism,
        hash_length=settings.app_auth_password_hash_length,
        salt_length=settings.app_auth_password_salt_length,
    )
)


def _organization_id_from_principal(principal: AuthenticatedPrincipal) -> UUID:
    if principal.organization_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No active organization context for principal",
        )
    try:
        return UUID(principal.organization_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Principal organization context is invalid",
        ) from exc


def _user_id_from_principal(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(principal.user_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Principal user context is invalid",
        ) from exc


def _parse_member_id(member_id: str) -> UUID:
    try:
        return UUID(member_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Member not found"
        ) from exc


def _request_id_from_request(request: Request) -> str | None:
    request_id = getattr(request.state, "request_id", None)
    if isinstance(request_id, str) and request_id.strip():
        return request_id
    return request.headers.get("x-request-id")


def _to_member_response(member: OrganizationMember) -> TeamMemberResponse:
    user = member.user
    email = user.email if user is not None else "unknown@example.com"
    return TeamMemberResponse(
        member_id=str(member.id),
        user_id=str(member.user_id),
        name=team_service.resolve_member_name(user),
        email=email,
        role=member.role,
        custom_role_id=str(member.custom_role_id) if member.custom_role_id else None,
        status=team_service.resolve_member_status(member),
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


def _to_member_detail_response(member: OrganizationMember) -> TeamMemberDetailResponse:
    user = member.user
    email = user.email if user is not None else "unknown@example.com"
    return TeamMemberDetailResponse(
        member_id=str(member.id),
        user_id=str(member.user_id),
        name=team_service.resolve_member_name(user),
        email=email,
        role=member.role,
        custom_role_id=str(member.custom_role_id) if member.custom_role_id else None,
        status=team_service.resolve_member_status(member),
        is_active=user.is_active if user is not None else False,
        provisioned_by=user.provisioned_by if user is not None else "manual",
        created_at=member.created_at,
        updated_at=member.updated_at,
    )


async def _revoke_user_sessions(
    session: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID,
    reason: str,
) -> int:
    now = datetime.now(UTC)
    result = await session.execute(
        select(AuthRefreshSession).where(
            AuthRefreshSession.user_id == user_id,
            AuthRefreshSession.organization_id == organization_id,
            AuthRefreshSession.revoked_at.is_(None),
        )
    )
    sessions = list(result.scalars().all())
    for sess in sessions:
        sess.revoked_at = now
        sess.revoked_reason = reason
    await session.flush()
    return len(sessions)


@router.get("/members", response_model=TeamMemberListResponse)
async def list_team_members(
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_view)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    search: Annotated[str | None, Query(max_length=255)] = None,
    role: Annotated[str | None, Query()] = None,
    member_status: Annotated[str | None, Query(alias="status")] = None,
) -> TeamMemberListResponse:
    organization_id = _organization_id_from_principal(principal)

    members = await team_repository.list_members(
        db_session,
        organization_id=organization_id,
        limit=limit,
        offset=offset,
        search=search,
        role=role,
        status=member_status,
    )
    total = await team_repository.count_members(
        db_session,
        organization_id=organization_id,
        search=search,
        role=role,
        status=member_status,
    )

    items = [_to_member_response(member) for member in members]

    team_logger.info(
        "team.members.listed",
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        status_code=status.HTTP_200_OK,
        total=total,
        returned=len(items),
        limit=limit,
        offset=offset,
    )
    return TeamMemberListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/members/{member_id}", response_model=TeamMemberDetailResponse)
async def get_team_member(
    member_id: str,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_view)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberDetailResponse:
    organization_id = _organization_id_from_principal(principal)
    parsed_member_id = _parse_member_id(member_id)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    return _to_member_detail_response(member)


@router.post(
    "/members/invite", response_model=InviteTeamMemberResponse, status_code=status.HTTP_201_CREATED
)
async def invite_team_member(
    request: Request,
    payload: InviteTeamMemberRequest,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_manage)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> InviteTeamMemberResponse:
    organization_id = _organization_id_from_principal(principal)
    actor_user_id = _user_id_from_principal(principal)
    request_id = _request_id_from_request(request)
    normalized_email = team_service.normalize_email(payload.email)
    await ensure_may_grant(
        db_session, principal=principal, organization_id=organization_id, role=payload.role
    )

    user = await team_repository.get_user_by_email(db_session, email=normalized_email)
    invited = False
    existing_member = None
    if user is not None:
        existing_member = await team_repository.get_member_for_user(
            db_session,
            organization_id=organization_id,
            user_id=user.id,
        )
        if existing_member is not None:
            # Only an open invitation with the same role can be sent again from here.
            still_invited = team_service.resolve_member_status(existing_member) == "invited"
            if not still_invited or existing_member.role != payload.role:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "already_member", "message": _ALREADY_MEMBER},
                )

    if existing_member is None:
        current_members = await team_repository.count_members(
            db_session, organization_id=organization_id
        )
        await plan_enforcement_service.ensure_within_limit(
            db_session,
            organization_id=organization_id,
            quota_type=QuotaType.seats,
            requested_amount=1,
            current_value_override=current_members,
            resource="team seats",
            guidance="Remove a member or upgrade your plan.",
        )

    if user is None:
        invited = True
        user = await team_repository.create_user(
            db_session,
            organization_id=organization_id,
            external_auth_id=team_service.invited_external_auth_id(),
            email=normalized_email,
            display_name=payload.name or team_service.display_name_for_email(normalized_email),
        )

    member = existing_member
    if member is None:
        member = await team_repository.create_member(
            db_session,
            organization_id=organization_id,
            user_id=user.id,
            role=payload.role,
        )
        invited = True

    member = await team_repository.get_member(
        db_session,
        member_id=member.id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load invited member",
        )

    # The worker makes the link when it sends the email and stores the hash of its token. Until
    # then the row holds the hash of a token that nobody has.
    token_hash = hash_invite_token(generate_invite_token())
    expires_at = invite_expires_at()

    # Revoke any existing pending invitation for this email
    existing_inv = await invitation_repository.get_pending_by_email(
        db_session,
        organization_id=organization_id,
        email=normalized_email,
    )
    if existing_inv is not None:
        existing_inv.status = "revoked"
        await db_session.flush()

    invitation = await invitation_repository.create(
        db_session,
        organization_id=organization_id,
        email=normalized_email,
        role=payload.role,
        token_hash=token_hash,
        expires_at=expires_at,
        invited_by_user_id=actor_user_id,
        member_id=member.id,
    )

    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.invited",
        resource_type="organization_member",
        resource_id=member.id,
        request_id=request_id,
        metadata={
            "role": payload.role,
            "invited": invited,
            "status_code": status.HTTP_201_CREATED,
        },
    )
    await queue_account_email(
        db_session,
        "invite",
        organization_id=organization_id,
        user_id=user.id,
        invitation_id=invitation.id,
    )
    await db_session.commit()
    await send_queued_emails(db_session)

    team_logger.info(
        "team.member.invited",
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        status_code=status.HTTP_201_CREATED,
        member_id=str(member.id),
        invited=invited,
    )
    return InviteTeamMemberResponse(member=_to_member_response(member), invited=invited)


@router.patch(
    "/members/{member_id}/role",
    response_model=TeamMemberResponse,
    dependencies=[Depends(require_step_up("team.member.role_update"))],
)
async def update_team_member_role(
    request: Request,
    member_id: str,
    payload: UpdateTeamMemberRoleRequest,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_manage)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberResponse:
    organization_id = _organization_id_from_principal(principal)
    actor_user_id = _user_id_from_principal(principal)
    request_id = _request_id_from_request(request)
    parsed_member_id = _parse_member_id(member_id)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await ensure_may_act_on(db_session, principal=principal, member=member)
    if member.role == OrganizationRole.owner.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Owner role cannot be changed",
        )

    if payload.role is None and payload.custom_role_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either role or custom_role_id must be provided",
        )

    previous_role = member.role
    previous_custom_role_id = member.custom_role_id

    custom_role_uuid: UUID | None = None
    if payload.custom_role_id is not None:
        try:
            custom_role_uuid = UUID(payload.custom_role_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="custom_role_id is not a valid UUID",
            ) from exc
    await ensure_may_grant(
        db_session,
        principal=principal,
        organization_id=organization_id,
        role=payload.role,
        custom_role_id=custom_role_uuid,
    )
    if custom_role_uuid is not None:
        member.custom_role_id = custom_role_uuid
        if payload.role:
            member.role = payload.role
    else:
        member.role = payload.role  # type: ignore[assignment]
        member.custom_role_id = None

    await db_session.flush()

    # Revoke sessions if role is being downgraded to a less privileged role
    privileged_roles = {OrganizationRole.owner.value, OrganizationRole.admin.value}
    new_role = payload.role or member.role
    if previous_role in privileged_roles and new_role not in privileged_roles:
        revoked_count = await _revoke_user_sessions(
            db_session,
            user_id=member.user_id,
            organization_id=organization_id,
            reason="role_downgrade",
        )
        team_logger.info(
            "team.member.sessions.revoked",
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            member_id=str(member.id),
            revoked_sessions=revoked_count,
            reason="role_downgrade",
        )

    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.role.updated",
        resource_type="organization_member",
        resource_id=member.id,
        request_id=request_id,
        metadata={
            "previous_role": previous_role,
            "role": payload.role,
            "custom_role_id": payload.custom_role_id,
            "status_code": status.HTTP_200_OK,
        },
    )
    if (previous_role, previous_custom_role_id) != (member.role, member.custom_role_id):
        await queue_account_email(
            db_session,
            "role_changed",
            organization_id=organization_id,
            user_id=member.user_id,
            actor_id=actor_user_id,
            old_role=previous_role,
            old_role_custom_id=previous_custom_role_id,
            new_role=member.role,
            new_role_custom_id=member.custom_role_id,
        )
    await db_session.commit()
    await send_queued_emails(db_session)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    team_logger.info(
        "team.member.role.updated",
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        status_code=status.HTTP_200_OK,
        member_id=str(member.id),
        role=payload.role,
    )
    return _to_member_response(member)


@router.post(
    "/members/{member_id}/deactivate",
    response_model=TeamMemberDetailResponse,
    dependencies=[Depends(require_step_up("team.member.deactivate"))],
)
async def deactivate_team_member(
    request: Request,
    member_id: str,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_manage)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberDetailResponse:
    organization_id = _organization_id_from_principal(principal)
    actor_user_id = _user_id_from_principal(principal)
    request_id = _request_id_from_request(request)
    parsed_member_id = _parse_member_id(member_id)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None or member.user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await ensure_may_act_on(db_session, principal=principal, member=member)
    changed = await deactivate_member(
        db_session,
        member=member,
        user=member.user,
        actor_user_id=actor_user_id,
        request_id=request_id,
    )
    if changed:
        await db_session.commit()
        await send_queued_emails(db_session)
        team_logger.info(
            "team.member.deactivated",
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            status_code=status.HTTP_200_OK,
            member_id=member_id,
        )

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    return _to_member_detail_response(member)


@router.post(
    "/members/{member_id}/set-password",
    response_model=SetMemberPasswordResponse,
    responses={
        # The description is explicit: the default differs between Python versions.
        status.HTTP_422_UNPROCESSABLE_ENTITY: {
            "model": PasswordPolicyErrorResponse,
            "description": "Unprocessable Content",
        },
    },
    dependencies=[Depends(require_step_up("team.member.set_password"))],
)
async def set_member_password(
    request: Request,
    member_id: str,
    payload: SetMemberPasswordRequest,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_manage)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> SetMemberPasswordResponse:
    organization_id = _organization_id_from_principal(principal)
    actor_user_id = _user_id_from_principal(principal)
    request_id = _request_id_from_request(request)
    parsed_member_id = _parse_member_id(member_id)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")

    user = member.user
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User record not found")
    await ensure_may_act_on(db_session, principal=principal, member=member)
    await set_password(
        db_session,
        member=member,
        user=user,
        password=payload.password,
        hasher=_password_hasher,
        actor_user_id=actor_user_id,
        request_id=request_id,
    )
    await db_session.commit()
    await send_queued_emails(db_session)

    team_logger.info(
        "team.member.password_set",
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        member_id=member_id,
    )
    return SetMemberPasswordResponse(member_id=member_id)


@router.delete(
    "/members/{member_id}",
    response_model=TeamMemberRemoveResponse,
    dependencies=[Depends(require_step_up("team.member.remove"))],
)
async def remove_team_member(
    request: Request,
    member_id: str,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(require_permission(PermissionType.team_manage)),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> TeamMemberRemoveResponse:
    organization_id = _organization_id_from_principal(principal)
    actor_user_id = _user_id_from_principal(principal)
    request_id = _request_id_from_request(request)
    parsed_member_id = _parse_member_id(member_id)

    member = await team_repository.get_member(
        db_session,
        member_id=parsed_member_id,
        organization_id=organization_id,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    await ensure_may_act_on(db_session, principal=principal, member=member)
    if member.role == OrganizationRole.owner.value:
        if not await team_repository.has_other_active_owner(
            db_session, organization_id=organization_id, user_id=member.user_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot remove the last owner",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Owner cannot be removed",
        )

    # Revoke sessions before deleting member
    if member.user_id is not None:
        revoked_count = await _revoke_user_sessions(
            db_session,
            user_id=member.user_id,
            organization_id=organization_id,
            reason="member_removed",
        )
        team_logger.info(
            "team.member.sessions.revoked",
            organization_id=principal.organization_id,
            user_id=principal.user_id,
            member_id=str(member.id),
            revoked_sessions=revoked_count,
            reason="member_removed",
        )
        await pause_all_of(
            db_session,
            organization_id=organization_id,
            user_id=member.user_id,
            now=datetime.now(UTC),
        )

    removed_user_id = member.user_id
    await team_repository.delete_member(db_session, member=member)
    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.removed",
        resource_type="organization_member",
        resource_id=parsed_member_id,
        request_id=request_id,
        metadata={"status_code": status.HTTP_200_OK},
    )
    await queue_account_email(
        db_session,
        "member_removed",
        organization_id=organization_id,
        user_id=removed_user_id,
        actor_id=actor_user_id,
    )
    await db_session.commit()
    await send_queued_emails(db_session)

    team_logger.info(
        "team.member.removed",
        organization_id=principal.organization_id,
        user_id=principal.user_id,
        status_code=status.HTTP_200_OK,
        member_id=member_id,
    )
    return TeamMemberRemoveResponse(removed=True)
