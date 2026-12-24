"""Scope label routes (1.9.0, R19-01). Reads need ``ai_security:view``, writes ``manage``."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.ai_security.schemas.data_scopes import (
    SCOPE_TYPE_PATTERN,
    CollectionScopeLabelsRequest,
    CollectionScopeLabelsResponse,
    DataScopeCreateRequest,
    DataScopeDetailResponse,
    DataScopeListResponse,
    DataScopeUpdateRequest,
)
from app.domains.ai_security.services.data_scope_service import DataScopeService
from app.interfaces.http.ai_security_common import (
    http_errors,
    organization_uuid,
    request_id,
    user_uuid,
)
from app.models.permissions import PermissionType

router = APIRouter(prefix="/data-scopes", tags=["data-scopes"])
collections_router = APIRouter(prefix="/collections", tags=["data-scopes"])

_service = DataScopeService()

_Viewer = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_view))
]
_Manager = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.ai_security_manage))
]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("", response_model=DataScopeListResponse)
async def list_data_scopes(
    principal: _Viewer,
    session: _Session,
    scope_type: Annotated[str | None, Query(pattern=SCOPE_TYPE_PATTERN)] = None,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> DataScopeListResponse:
    return await _service.list_labels(
        session,
        organization_id=organization_uuid(principal),
        scope_type=scope_type,
        cursor=cursor,
        limit=limit,
    )


@router.post("", response_model=DataScopeDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_data_scope(
    request: Request, payload: DataScopeCreateRequest, principal: _Manager, session: _Session
) -> DataScopeDetailResponse:
    with http_errors():
        response = await _service.create_label(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@router.get("/{label_id}", response_model=DataScopeDetailResponse)
async def get_data_scope(
    label_id: UUID, principal: _Viewer, session: _Session
) -> DataScopeDetailResponse:
    with http_errors():
        return await _service.get_label(
            session, organization_id=organization_uuid(principal), label_id=label_id
        )


@router.put("/{label_id}", response_model=DataScopeDetailResponse)
async def update_data_scope(
    request: Request,
    label_id: UUID,
    payload: DataScopeUpdateRequest,
    principal: _Manager,
    session: _Session,
) -> DataScopeDetailResponse:
    with http_errors():
        response = await _service.update_label(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            label_id=label_id,
            payload=payload,
            request_id=request_id(request),
        )
    await session.commit()
    return response


@collections_router.get(
    "/{collection_id}/scope-labels", response_model=CollectionScopeLabelsResponse
)
async def get_collection_scope_labels(
    collection_id: UUID, principal: _Viewer, session: _Session
) -> CollectionScopeLabelsResponse:
    with http_errors():
        return await _service.get_collection_labels(
            session, organization_id=organization_uuid(principal), collection_id=collection_id
        )


@collections_router.put(
    "/{collection_id}/scope-labels", response_model=CollectionScopeLabelsResponse
)
async def set_collection_scope_labels(
    request: Request,
    collection_id: UUID,
    payload: CollectionScopeLabelsRequest,
    principal: _Manager,
    session: _Session,
) -> CollectionScopeLabelsResponse:
    with http_errors():
        response = await _service.set_collection_labels(
            session,
            organization_id=organization_uuid(principal),
            user_id=user_uuid(principal),
            collection_id=collection_id,
            label_ids=payload.label_ids,
            request_id=request_id(request),
        )
    await session.commit()
    return response
