"""Full organization export download, owner import API and job cancel (1.7.0, R17-09).

Additive routes under ``/admin/portability`` (the F186 routes keep their shapes):

- GET  ``/exports/{id}/download``      proxied archive download with ``Range`` (200, 206, 416)
- POST ``/jobs/{id}/cancel``           ask a queued or running job to stop
- POST ``/imports/uploads``            start a resumable upload (declare ``total_size``)
- PUT or POST ``/imports/{id}/chunks?offset=N``   append one part (409 names the expected offset)
- POST ``/imports/{id}/finalize``      close the upload (``total_size`` and ``sha256``)
- POST ``/imports/{id}/validate``      verify and plan (passphrase in the body)
- GET  ``/imports/{id}``               status, upload state and the owner view of the report
- POST ``/imports/{id}/apply``         create the new organization (passphrase, mapping, emails)

All owner only (``organization_data:export`` or ``:import``; API keys, service accounts and
custom roles are refused). The import routes answer 404 unless ``ORG_IMPORT_API_ENABLED``.
Passphrases are in request bodies only (``SecretStr``), never logged or audited.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from app.application.portability import org_data_api, org_data_audit
from app.application.portability import org_data_import_api as import_api
from app.application.portability.org_data_api import PortabilityApiError
from app.auth.owner_permissions import require_owner_permission
from app.clients.object_storage_client import get_object_storage_client
from app.core.config import settings
from app.domains.portability.schemas.api import (
    ImportApplyRequest,
    ImportJobResponse,
    ImportUploadCreateRequest,
    ImportUploadFinalizeRequest,
    ImportUploadStatusResponse,
    ImportValidateRequest,
    JobAcceptedResponse,
)
from app.domains.portability.services import archive_storage
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.job_view import job_response
from app.interfaces.http import portability_access as access
from app.interfaces.http.portability_access import (
    CurrentPrincipal,
    DbSession,
    OwnerExport,
    OwnerImport,
)
from app.models.portability import WorkspacePortabilityJob
from app.rate_limit import RateLimitScope, enforce_rate_limit
from app.workers.portability_import_tasks import enqueue_import_apply, enqueue_import_validation

router = APIRouter(prefix="/admin/portability", tags=["admin-portability"])
imports_router = APIRouter(
    prefix="/admin/portability/imports",
    tags=["admin-portability"],
    dependencies=[Depends(access.import_api_enabled)],
)

_AdminLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
_UploadLimit = Annotated[None, Depends(access.import_upload_limit)]
_ChunkLimit = Annotated[None, Depends(access.import_chunk_limit)]
_OCTET_STREAM = {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}


def _storage() -> Any:
    client = get_object_storage_client()
    if client is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "storage_unavailable", "message": "File storage is not available."},
        )
    return client


async def _read_chunk(request: Request) -> bytes:
    """The request body, refused once it is larger than one allowed part."""
    limit = settings.portability_upload_max_chunk_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise PortabilityApiError(413, "upload_too_large", "The chunk is too large.")
    received = bytearray()
    async for part in request.stream():
        received.extend(part)
        if len(received) > limit:
            raise PortabilityApiError(413, "upload_too_large", "The chunk is too large.")
    return bytes(received)


# ---- export download ---------------------------------------------------------------------


@router.get("/exports/{job_id}/download", response_class=StreamingResponse)
async def download_full_export(
    job_id: UUID,
    request: Request,
    principal: OwnerExport,
    _: _AdminLimit,
    db_session: DbSession,
) -> StreamingResponse:
    organization_id = access.organization_id(principal)
    range_header = request.headers.get("range")
    try:
        job = await org_data_api.load_job(db_session, organization_id, job_id, job_type="export")
        key = org_data_api.downloadable_key(job)
        opened = await archive_storage.open_download(_storage(), key, range_header)
        await org_data_audit.record(
            db_session,
            organization_id=organization_id,
            actor_user_id=access.user_id(principal),
            action=org_data_audit.EXPORT_DOWNLOADED,
            job=job,
            request_id=access.request_id(request),
            extra={"ranged": range_header is not None},
        )
        await db_session.commit()
    except PortabilityApiError as exc:
        access.raise_api(exc)
    except archive_storage.ArchiveNotFound:
        access.raise_api(org_data_api.not_found())
    except archive_storage.RangeNotSatisfiable as exc:
        raise HTTPException(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            detail={"code": "range_not_satisfiable", "message": "The range is not satisfiable."},
            headers={"Content-Range": f"bytes */{exc.size}"},
        ) from None
    return StreamingResponse(
        _chunks(opened), status_code=opened.status_code, headers=opened.headers
    )


async def _chunks(opened: archive_storage.ArchiveDownload) -> AsyncIterator[bytes]:
    async for chunk in opened.chunks:
        yield chunk


# ---- cancel ------------------------------------------------------------------------------


@router.post("/jobs/{job_id}/cancel", response_model=JobAcceptedResponse, status_code=202)
async def cancel_portability_job(
    job_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    _: _AdminLimit,
    db_session: DbSession,
) -> JobAcceptedResponse:
    organization_id = access.organization_id(principal)
    await require_owner_permission(access.EXPORT_PERMISSION)(request, principal, db_session)
    try:
        job = await org_data_api.load_job(db_session, organization_id, job_id)
        if job.job_type == "import":
            if not settings.org_import_api_enabled:
                raise org_data_api.not_found()
            await require_owner_permission(access.IMPORT_PERMISSION)(request, principal, db_session)
        job = await org_data_api.request_cancel(
            db_session,
            organization_id=organization_id,
            actor_user_id=access.user_id(principal),
            job_id=job_id,
            request_id=access.request_id(request),
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return JobAcceptedResponse(job=job_response(job))


# ---- imports -----------------------------------------------------------------------------


@imports_router.post("/uploads", response_model=ImportUploadStatusResponse, status_code=201)
async def create_import_upload(
    body: ImportUploadCreateRequest,
    request: Request,
    principal: OwnerImport,
    _: _UploadLimit,
    db_session: DbSession,
) -> ImportUploadStatusResponse:
    try:
        state = await import_api.create_upload(
            db_session,
            organization_id=access.organization_id(principal),
            actor_user_id=access.user_id(principal),
            total_size=body.total_size,
            request_id=access.request_id(request),
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return import_api.status_view(state)


_CHUNK_ROUTE: dict[str, Any] = {
    "response_model": ImportUploadStatusResponse,
    "openapi_extra": {"requestBody": {"required": True, "content": _OCTET_STREAM}},
}


@imports_router.post("/{job_id}/chunks", operation_id="append_import_chunk_post", **_CHUNK_ROUTE)
@imports_router.put("/{job_id}/chunks", operation_id="append_import_chunk_put", **_CHUNK_ROUTE)
async def append_import_chunk(
    job_id: UUID,
    request: Request,
    principal: OwnerImport,
    _: _ChunkLimit,
    db_session: DbSession,
    offset: Annotated[int, Query(ge=0, description="Byte offset of this chunk in the archive")],
) -> ImportUploadStatusResponse:
    try:
        data = await _read_chunk(request)
        state = await import_api.append_chunk(
            db_session,
            _storage(),
            organization_id=access.organization_id(principal),
            job_id=job_id,
            offset=offset,
            data=data,
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return import_api.status_view(state)


@imports_router.post("/{job_id}/finalize", response_model=ImportUploadStatusResponse)
async def finalize_import_upload(
    job_id: UUID,
    body: ImportUploadFinalizeRequest,
    request: Request,
    principal: OwnerImport,
    _: _AdminLimit,
    db_session: DbSession,
) -> ImportUploadStatusResponse:
    try:
        state = await import_api.finalize(
            db_session,
            _storage(),
            organization_id=access.organization_id(principal),
            actor_user_id=access.user_id(principal),
            job_id=job_id,
            total_size=body.total_size,
            sha256=body.sha256,
            request_id=access.request_id(request),
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return import_api.status_view(state)


@imports_router.post("/{job_id}/validate", response_model=JobAcceptedResponse, status_code=202)
async def validate_import(
    job_id: UUID,
    body: ImportValidateRequest,
    request: Request,
    principal: OwnerImport,
    _: _AdminLimit,
    db_session: DbSession,
) -> JobAcceptedResponse:
    organization_id = access.organization_id(principal)
    try:
        job = await import_api.prepare_validation(
            db_session,
            organization_id=organization_id,
            actor_user_id=access.user_id(principal),
            job_id=job_id,
            request_id=access.request_id(request),
        )
        await _enqueue(
            db_session,
            job,
            principal=principal,
            request=request,
            send=lambda: enqueue_import_validation(
                organization_id=organization_id,
                job_id=job_id,
                passphrase=body.passphrase.get_secret_value(),
            ),
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return JobAcceptedResponse(job=job_response(job))


@imports_router.get("/{job_id}", response_model=ImportJobResponse)
async def get_import(
    job_id: UUID, principal: OwnerImport, _: _AdminLimit, db_session: DbSession
) -> ImportJobResponse:
    organization_id = access.organization_id(principal)
    try:
        job = await org_data_api.load_job(db_session, organization_id, job_id, job_type="import")
    except PortabilityApiError as exc:
        access.raise_api(exc)
    state: ImportUploadStatusResponse | None = None
    if (job.progress_json or {}).get("upload"):
        state = import_api.status_view(await upload.get_status(db_session, organization_id, job_id))
    return ImportJobResponse(
        job=job_response(job), upload=state, report=import_api.owner_report(job)
    )


@imports_router.post("/{job_id}/apply", response_model=JobAcceptedResponse, status_code=202)
async def apply_import(
    job_id: UUID,
    body: ImportApplyRequest,
    request: Request,
    principal: OwnerImport,
    _: _AdminLimit,
    db_session: DbSession,
) -> JobAcceptedResponse:
    organization_id = access.organization_id(principal)
    try:
        job = await import_api.prepare_apply(
            db_session,
            organization_id=organization_id,
            actor_user_id=access.user_id(principal),
            job_id=job_id,
            mapping=body.mapping,
            allow_existing=body.allow_existing,
            send_set_password_emails=body.send_set_password_emails,
            request_id=access.request_id(request),
        )
        await _enqueue(
            db_session,
            job,
            principal=principal,
            request=request,
            send=lambda: enqueue_import_apply(
                organization_id=organization_id,
                job_id=job_id,
                passphrase=body.passphrase.get_secret_value(),
            ),
        )
    except PortabilityApiError as exc:
        access.raise_api(exc)
    return JobAcceptedResponse(job=job_response(job))


async def _enqueue(
    db_session: DbSession,
    job: WorkspacePortabilityJob,
    *,
    principal: Any,
    request: Request,
    send: Any,
) -> None:
    """Send the task after the commit; a broker or envelope failure is reported safely."""
    try:
        send()
    except Exception as exc:
        raise await org_data_api.fail_enqueue(
            db_session,
            job,
            organization_id=access.organization_id(principal),
            actor_user_id=access.user_id(principal),
            request_id=access.request_id(request),
            error_type=type(exc).__name__,
            terminal=False,
        ) from None
