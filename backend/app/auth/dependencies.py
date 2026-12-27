from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.authorization_service import AuthorizationService
from app.auth.errors import AuthenticationError, AuthorizationError, CodedAuthorizationError
from app.auth.factory import get_auth_provider
from app.auth.models import AuthenticatedPrincipal
from app.auth.permission_service import PermissionService
from app.auth.policy_engine import Action
from app.auth.principal_snapshot import request_snapshot
from app.auth.resource_context_builder import (
    build_document_resource_context,
    get_subject_accessible_collection_ids,
)
from app.auth.usage_touch import UsageTouch, UsageTouchKind, record_touches
from app.core.config import RlsEnforcement, settings
from app.core.logging import log_authorization_event
from app.db.replica import reporting_session
from app.db.session import get_db_session
from app.db.tenant_context import apply_tenant_context, bind_session_tenant
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.portability.services import org_lifecycle as lifecycle
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.document import Document
from app.models.enums import ConnectorConnectionStatus, OrganizationRole
from app.models.organization_member import OrganizationMember

_permission_service = PermissionService()
_document_repository = DocumentRepository()
_authorization_service = AuthorizationService()

_ADMIN_ROLES: frozenset[str] = frozenset(
    {OrganizationRole.owner.value, OrganizationRole.admin.value}
)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _active_organization_id(principal: AuthenticatedPrincipal) -> UUID:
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


def _parse_document_id(document_id: str) -> UUID:
    try:
        return UUID(document_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        ) from exc


_API_KEY_PREFIX = "rudix_"
_SERVICE_ACCOUNT_TOKEN_PREFIX = "svc_"


async def _authenticate_api_key(
    request: Request,
    raw_key: str,
    db_session: AsyncSession,
) -> AuthenticatedPrincipal:
    """Authenticate a request using a scoped API key bearer token."""
    from app.domains.api_keys.repositories.api_keys import ApiKeysRepository
    from app.domains.api_keys.services.api_keys_service import ApiKeysService

    key_hash = ApiKeysService.hash_key(raw_key)
    repo = ApiKeysRepository()
    api_key = await repo.get_active_key_by_hash(db_session, key_hash=key_hash)

    if api_key is None:
        raise AuthenticationError("Invalid or revoked API key")

    if ApiKeysService.is_expired(api_key):
        raise AuthenticationError("API key has expired")

    client_ip: str | None = None
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif request.client:
        client_ip = request.client.host

    # R04-06: buffered in Redis and flushed by ``usage.touch.flush``; no write on this path.
    await record_touches(
        [
            UsageTouch(
                kind=UsageTouchKind.api_key,
                credential_id=api_key.id,
                used_at=datetime.now(tz=UTC),
                ip_address=client_ip,
            )
        ]
    )

    scopes = api_key.scopes if isinstance(api_key.scopes, list) else []
    permissions = ApiKeysService.scopes_to_permissions(scopes)

    return AuthenticatedPrincipal(
        user_id=str(api_key.created_by_id) if api_key.created_by_id else str(api_key.id),
        organization_id=str(api_key.organization_id),
        roles=[],
        auth_provider="api_key",
        api_key_id=str(api_key.id),
        api_key_permissions=permissions,
    )


async def _authenticate_service_account_token(
    request: Request,
    raw_token: str,
    db_session: AsyncSession,
) -> AuthenticatedPrincipal:
    """Authenticate a request using a service account bearer token."""
    from app.domains.service_accounts.repositories.service_accounts import ServiceAccountsRepository
    from app.domains.service_accounts.services.service_accounts_service import (
        ServiceAccountsService,
    )

    token_hash = ServiceAccountsService.hash_token(raw_token)
    repo = ServiceAccountsRepository()
    token = await repo.get_active_token_by_hash(db_session, token_hash=token_hash)

    if token is None:
        raise AuthenticationError("Invalid or revoked service account token")

    if ServiceAccountsService.is_expired(token):
        raise AuthenticationError("Service account token has expired")

    # Verify the owning service account is still active.
    from sqlalchemy import select

    from app.models.service_account import ServiceAccount

    result = await db_session.execute(
        select(ServiceAccount).where(ServiceAccount.id == token.service_account_id)
    )
    account = result.scalar_one_or_none()
    if account is None or not account.is_active:
        raise AuthenticationError("Service account is inactive or does not exist")

    client_ip: str | None = None
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        client_ip = forwarded_for.split(",")[0].strip()
    elif request.client:
        client_ip = request.client.host

    # R04-06: one Redis round trip for the token and its account; no write on this path.
    now = datetime.now(tz=UTC)
    await record_touches(
        [
            UsageTouch(
                kind=UsageTouchKind.service_account_token,
                credential_id=token.id,
                used_at=now,
                ip_address=client_ip,
            ),
            UsageTouch(
                kind=UsageTouchKind.service_account,
                credential_id=account.id,
                used_at=now,
            ),
        ]
    )

    scopes = account.scopes if isinstance(account.scopes, list) else []
    permissions = ServiceAccountsService.scopes_to_permissions(scopes)

    return AuthenticatedPrincipal(
        user_id=str(account.id),
        organization_id=str(account.organization_id),
        roles=[],
        auth_provider="service_account",
        api_key_id=str(token.id),
        api_key_permissions=permissions,
    )


async def authenticate_bearer_request(
    request: Request,
    db_session: AsyncSession,
) -> AuthenticatedPrincipal:
    """Authenticate the request's ``Authorization`` header without HTTP error mapping.

    Tries service-account tokens (``svc_``), then API keys (``rudix_``), then the
    configured auth provider. Raises ``AuthenticationError`` / ``AuthorizationError``.
    Shared by ``get_current_principal`` and the WebSocket handshake.
    """
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    raw = token.strip()
    if scheme.lower() == "bearer" and raw.startswith(_SERVICE_ACCOUNT_TOKEN_PREFIX):
        return await _authenticate_service_account_token(request, raw, db_session)
    if scheme.lower() == "bearer" and raw.startswith(_API_KEY_PREFIX):
        return await _authenticate_api_key(request, raw, db_session)
    provider = get_auth_provider()
    return await provider.authenticate(request, db_session)


async def get_current_principal(
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AuthenticatedPrincipal:
    try:
        principal = await authenticate_bearer_request(request, db_session)
    except AuthenticationError as exc:
        raise _unauthorized(str(exc)) from exc
    except CodedAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    except AuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    bind_session_tenant(
        db_session,
        principal.organization_id,
        enforce_guard=settings.effective_rls_enforcement == RlsEnforcement.strict,
    )
    await apply_tenant_context(db_session)
    await _enforce_organization_lifecycle(request, principal, db_session)
    request.state.auth_principal = principal
    return principal


async def _enforce_organization_lifecycle(
    request: Request,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
) -> None:
    """Refuse writes in an organization that is read-only or being imported (1.7.0, R17-03).

    Reads and ``active`` organizations are untouched; the lookup runs only for writes.
    """
    if principal.organization_id is None or request.method.upper() in lifecycle.SAFE_METHODS:
        return
    try:
        organization_id = UUID(principal.organization_id)
    except ValueError:
        return
    blocked = await lifecycle.enforce_request(
        db_session, organization_id, method=request.method, path=request.url.path
    )
    if blocked is not None:
        raise HTTPException(
            status_code=blocked.status_code,
            detail={"code": blocked.code, "message": blocked.message},
        )


async def get_reporting_db_session(
    _principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> AsyncIterator[AsyncSession]:
    """Session for staleness-tolerant reporting reads (0.8.0, R08-04; contract 5.2.11).

    A read-only replica session bound to the same tenant as the request's primary session
    when ``DATABASE_REPLICA_URL`` is set and the sampled lag is within the limit; otherwise
    the primary session object itself. Authorization dependencies keep the primary session.
    """
    async with reporting_session(db_session) as session:
        yield session


def require_roles(
    *allowed_roles: str,
) -> Callable[[AuthenticatedPrincipal], Awaitable[AuthenticatedPrincipal]]:
    normalized_allowed_roles: set[str] = set()
    for role in allowed_roles:
        if isinstance(role, (list, tuple, set, frozenset)):
            role_values = role
        else:
            role_values = (role,)
        for value in role_values:
            normalized_value = getattr(value, "value", value)
            if not isinstance(normalized_value, str):
                continue
            stripped = normalized_value.strip()
            if stripped:
                normalized_allowed_roles.add(stripped)

    async def dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        if not normalized_allowed_roles:
            return principal

        principal_roles = {role.strip() for role in principal.roles if role.strip()}
        if principal_roles.intersection(normalized_allowed_roles):
            return principal

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient role for requested operation",
        )

    return dependency


def require_feature(
    flag_name: str,
) -> Callable[[AuthenticatedPrincipal, AsyncSession], Awaitable[None]]:
    """FastAPI dependency that blocks a request when a feature flag is disabled for the org.

    Resolves the org-level override from the DB; falls back to the env default.
    Raises 403 when the resolved flag is False so callers cannot bypass a disabled flag.
    """

    async def dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> None:
        from app.domains.admin.services.feature_flag_service import FeatureFlagService

        org_id_str = principal.organization_id
        if org_id_str is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No active organization context for principal",
            )
        try:
            org_uuid = UUID(org_id_str)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Principal organization context is invalid",
            ) from exc

        service = FeatureFlagService()
        enabled = await service.is_enabled(
            db_session, organization_id=org_uuid, flag_name=flag_name
        )
        if not enabled:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Feature '{flag_name}' is not enabled for this organization",
            )

    return dependency


def require_permission(
    *required_permissions: str,
) -> Callable[[Request, AuthenticatedPrincipal, AsyncSession], Awaitable[AuthenticatedPrincipal]]:
    """FastAPI dependency that checks the caller has ALL of the given permissions.

    Resolves custom role permissions from the database when the member has a
    custom_role_id assigned. Falls back to the built-in ROLE_PERMISSIONS map for
    standard roles.
    """
    normalized_perms = frozenset(p.strip() for p in required_permissions if p.strip())

    async def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> AuthenticatedPrincipal:
        if not normalized_perms:
            return principal

        # API key principals carry their own pre-resolved permission set.
        if principal.api_key_permissions is not None:
            if not normalized_perms.issubset(principal.api_key_permissions):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="API key does not have the required scopes",
                )
            return principal

        custom_role_id: UUID | None = None
        org_uuid: UUID | None = None
        if principal.organization_id:
            try:
                org_uuid = UUID(principal.organization_id)
                user_uuid = UUID(principal.user_id)
            except ValueError:
                org_uuid = None
                user_uuid = None

            snapshot = request_snapshot(request, user_id=principal.user_id)
            if org_uuid and snapshot is not None:
                # R04-05: the membership came from the (cached) principal snapshot.
                custom_role_id = snapshot.custom_role_id_for(principal.organization_id)
            elif org_uuid and user_uuid:
                result = await db_session.execute(
                    select(OrganizationMember.custom_role_id).where(
                        OrganizationMember.organization_id == org_uuid,
                        OrganizationMember.user_id == user_uuid,
                    )
                )
                row = result.scalar_one_or_none()
                if row is not None:
                    custom_role_id = row

        user_perms = await _permission_service.get_user_permissions(
            db_session,
            roles=principal.roles,
            custom_role_id=custom_role_id,
            organization_id=org_uuid,
        )
        if not normalized_perms.issubset(user_perms):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for requested operation",
            )
        return principal

    return dependency


async def ensure_document_ids_access(
    *,
    document_ids: Iterable[str],
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
) -> list[UUID]:
    parsed_ids: list[UUID] = []
    seen: set[UUID] = set()
    for document_id in document_ids:
        parsed_id = _parse_document_id(document_id)
        if parsed_id in seen:
            continue
        seen.add(parsed_id)
        parsed_ids.append(parsed_id)

    if not parsed_ids:
        return []

    organization_id = _active_organization_id(principal)
    # One query for the documents and one for their connector items (R04-03): any missing
    # document, missing/deleted connector item, or inactive connection is still a 404.
    documents = await _document_repository.get_documents_by_ids(
        db_session,
        document_ids=parsed_ids,
        organization_id=organization_id,
    )
    documents_by_id = {document.id: document for document in documents}
    if any(parsed_id not in documents_by_id for parsed_id in parsed_ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

    external_item_ids = {
        document.connector_external_item_id
        for document in documents
        if document.connector_external_item_id is not None
    }
    if external_item_ids:
        result = await db_session.execute(
            select(ExternalItem.id, ExternalItem.deleted_at, ConnectorConnection.status)
            .join(
                ConnectorConnection,
                ConnectorConnection.id == ExternalItem.connection_id,
            )
            .where(
                ExternalItem.id.in_(external_item_ids),
                ExternalItem.organization_id == organization_id,
            )
        )
        usable_item_ids = {
            item_id
            for item_id, deleted_at, connection_status in result.all()
            if deleted_at is None and connection_status == ConnectorConnectionStatus.active.value
        }
        if not external_item_ids <= usable_item_ids:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Document not found",
            )

    return parsed_ids


async def require_document_access(
    document_id: str,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Document:
    organization_id = _active_organization_id(principal)
    parsed_document_id = _parse_document_id(document_id)
    document = await _document_repository.get_document(
        db_session,
        document_id=parsed_document_id,
        organization_id=organization_id,
    )
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


def require_document_policy_access(
    action: Action,
) -> Callable[..., Awaitable[Document]]:
    """FastAPI dependency factory — fetches the document AND runs the policy engine.

    Raises 404 on both missing documents and unauthorized access so callers
    cannot probe existence of documents they cannot see.
    """

    async def dependency(
        document_id: str,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> Document:
        organization_id = _active_organization_id(principal)
        parsed_document_id = _parse_document_id(document_id)

        document = await _document_repository.get_document(
            db_session,
            document_id=parsed_document_id,
            organization_id=organization_id,
        )
        if document is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")

        # Skip full policy evaluation for admins — rule 5 always grants them access.
        if principal.roles and _ADMIN_ROLES.intersection(principal.roles):
            log_authorization_event(
                event="authorization_granted",
                organization_id=str(organization_id),
                user_id=principal.user_id,
                resource_type="document",
                resource_id=str(parsed_document_id),
                action=action.value,
                decision="allow",
                matched_rule="owner_admin_override",
            )
            return document

        user_roles = list(principal.roles or [])
        try:
            user_id = UUID(principal.user_id)
        except ValueError:
            user_id = None

        if user_id is not None:
            accessible_collection_ids = await get_subject_accessible_collection_ids(
                db_session,
                organization_id=organization_id,
                user_id=user_id,
                user_roles=user_roles,
            )
        else:
            accessible_collection_ids = []
        resource_ctx = await build_document_resource_context(
            db_session,
            document=document,
            organization_id=organization_id,
            subject_accessible_collection_ids=accessible_collection_ids,
        )
        result = await _authorization_service.authorize(
            principal,
            action,
            resource_ctx,
            db_session,
        )
        log_authorization_event(
            event="authorization_denied"
            if result.result.value == "deny"
            else "authorization_granted",
            organization_id=str(organization_id),
            user_id=principal.user_id,
            resource_type="document",
            resource_id=str(parsed_document_id),
            action=action.value,
            decision=result.result.value,
            deny_reason=result.deny_reason.value if result.deny_reason else None,
            matched_rule=result.matched_rule,
            request_id=result.request_id,
        )
        if result.result.value == "deny":
            # A source's own permissions are never only logged: the document is private there.
            if (
                settings.feature_enable_authorization_enforcement
                or result.matched_rule == "source_access"
            ):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Document not found",
                )
            # Soft/canary mode: log but allow access through
        return document

    return dependency
