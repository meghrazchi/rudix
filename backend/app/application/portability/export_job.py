"""Full organization export job: create, run, finish (R17-04, R17-05).

``create_export_job`` runs in the request transaction (it claims the one-job-per-organization
slot and inserts the row; the caller commits and then sends the Celery task with a sealed
passphrase envelope). ``run_export_job`` runs in the worker: status queued -> running ->
completed or failed, progress per stage, the archive written to a temporary file and then
uploaded to private object storage under ``archive_object_key``. With ``freeze`` the
organization is read-only for the duration and released at the end, also on failure.

The job row carries only safe text: fixed messages, never content, keys or the passphrase.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime
from typing import Any, BinaryIO, Final, cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability.export_progress import JobProgressSink, JobSessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_portability import track_job
from app.db.base import Base
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.archive import ArchiveError, ArchiveLimits
from app.domains.portability.services import archive_storage, job_guard, org_lifecycle
from app.domains.portability.services.export.findings import StrictExportError
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.export.progress import ExportCancelled, ProgressTracker
from app.domains.portability.services.export.runner import ExportDeps, ExportResult, build_archive
from app.models.portability import WorkspacePortabilityJob

_logger = get_logger("portability.export")

DepsFactory = Callable[[ExportOptions], ExportDeps]
MaintenanceFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

MESSAGE_CANCELLED: Final[str] = "The export was cancelled."
MESSAGE_STRICT: Final[str] = (
    "The export stopped because stored files, vectors or the graph could not be read completely."
)
MESSAGE_ARCHIVE: Final[str] = "The archive could not be written."
MESSAGE_UPLOAD: Final[str] = "The archive could not be stored."
MESSAGE_ENVELOPE: Final[str] = "The export request expired before it started. Start it again."
MESSAGE_BUSY: Final[str] = (
    "The server was too busy to start the export. Wait a little and start it again."
)
MESSAGE_FAILED: Final[str] = "The export failed. Ask an operator to check the worker logs."


def options_parameters(options: ExportOptions) -> dict[str, Any]:
    """The job ``parameters`` document for ``options`` (JSON, no secrets)."""
    return {
        "strict": options.strict,
        "freeze": options.freeze,
        "include_objects": options.include_objects,
        "include_vectors": options.include_vectors,
        "include_graph": options.include_graph,
        "exclude_evaluation_results": options.exclude_evaluation_results,
        "date_from": options.date_from.isoformat() if options.date_from else None,
        "date_to": options.date_to.isoformat() if options.date_to else None,
        "date_scopes": sorted(options.date_scopes),
    }


async def create_export_job(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    options: ExportOptions,
) -> WorkspacePortabilityJob:
    """Claim the job slot and add a queued job. Raises ``JobAlreadyRunning``; caller commits."""
    await job_guard.claim_job_slot(session, organization_id)
    job = WorkspacePortabilityJob(
        organization_id=organization_id,
        created_by_user_id=user_id,
        job_type="export",
        kind=job_guard.FULL_KIND,
        status="queued",
        requested_sections_json=[],
        parameters_json=options_parameters(options),
        progress_json={},
    )
    session.add(job)
    await session.flush()
    return job


def default_deps(options: ExportOptions) -> ExportDeps:
    from app.clients.object_storage_client import get_object_storage_client
    from app.clients.qdrant_client import get_async_search_client
    from app.domains.portability.services.export.graph import graph_driver

    return ExportDeps(
        tables=Base.metadata.tables,
        limits=ArchiveLimits.from_settings(settings),
        storage_client=get_object_storage_client(),
        qdrant_client=get_async_search_client() if options.include_vectors else None,
        graph_driver=graph_driver() if options.include_graph else None,
        batch_size=settings.portability_export_batch_size,
    )


async def _update(
    factory: JobSessionFactory, organization_id: UUID, job_id: UUID, **values: Any
) -> None:
    async with factory() as session:
        bind_session_tenant(session, organization_id)
        await session.execute(
            update(WorkspacePortabilityJob)
            .where(
                WorkspacePortabilityJob.id == job_id,
                WorkspacePortabilityJob.organization_id == organization_id,
            )
            .values(updated_at=datetime.now(UTC), **values)
        )
        await session.commit()


def _maintenance() -> AbstractAsyncContextManager[AsyncSession]:
    from app.db import session as db_session_module

    return db_session_module.maintenance_session()


async def _may_start(maintenance: MaintenanceFactory) -> bool:
    """The instance-wide cap. Counts every organization's jobs, so it must not be tenant-bound
    (``workspace_portability_jobs`` is row-level secured; a tenant session sees only its own)."""
    async with maintenance() as session:
        return await job_guard.may_start(session)


async def _claim(
    factory: JobSessionFactory,
    organization_id: UUID,
    job_id: UUID,
    maintenance: MaintenanceFactory = _maintenance,
) -> tuple[str, ExportOptions | None]:
    """Move queued -> running. Returns ``(outcome, options)``: started, busy or skipped."""
    from app.domains.portability.services.export.options import options_from_parameters

    async with factory() as session:
        bind_session_tenant(session, organization_id)
        job = (
            await session.execute(
                select(WorkspacePortabilityJob).where(
                    WorkspacePortabilityJob.id == job_id,
                    WorkspacePortabilityJob.organization_id == organization_id,
                )
            )
        ).scalar_one_or_none()
        if job is None or job.status != "queued" or job.kind != job_guard.FULL_KIND:
            return "skipped", None
        if not await _may_start(maintenance):
            return "busy", None
        job.status = "running"
        job.stage = "starting"
        job.started_at = datetime.now(UTC)
        options = options_from_parameters(dict(job.parameters_json or {}))
        await session.commit()
    return "started", options


async def _freeze(factory: JobSessionFactory, organization_id: UUID) -> bool:
    """Set the organization read-only; True when this run did it (and must release it)."""
    async with factory() as session:
        bind_session_tenant(session, organization_id)
        if await org_lifecycle.get_state(session, organization_id) != (org_lifecycle.State.active):
            return False
        await org_lifecycle.set_read_only(session, organization_id)
        await session.commit()
    return True


async def _release(factory: JobSessionFactory, organization_id: UUID) -> None:
    try:
        async with factory() as session:
            bind_session_tenant(session, organization_id)
            await org_lifecycle.release_read_only(session, organization_id)
            await session.commit()
    except Exception as exc:
        _logger.error("portability.export.release_failed", error_type=type(exc).__name__)


def _failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, ExportCancelled):
        return "cancelled", MESSAGE_CANCELLED
    if isinstance(exc, StrictExportError):
        return "strict_failed", MESSAGE_STRICT
    if isinstance(exc, ArchiveError):
        return "archive_failed", MESSAGE_ARCHIVE
    if isinstance(exc, ArchiveUploadError):
        return "upload_failed", MESSAGE_UPLOAD
    return "failed", MESSAGE_FAILED


class ArchiveUploadError(Exception):
    """The finished archive could not be stored (the cause is logged by type only)."""


async def _upload(client: Any, path: str, key: str) -> None:
    if client is None:
        raise ArchiveUploadError("object storage is not available")
    try:
        await asyncio.to_thread(client.upload_file, path, settings.object_storage_bucket, key)
    except Exception as exc:
        raise ArchiveUploadError("upload failed") from exc


@track_job("export")
async def run_export_job(
    *,
    organization_id: UUID,
    job_id: UUID,
    passphrase: str,
    session_factory: JobSessionFactory | None = None,
    deps_factory: DepsFactory = default_deps,
    maintenance_factory: MaintenanceFactory | None = None,
) -> str:
    """Run one export. Returns ``completed``, ``failed``, ``busy`` or ``skipped``."""
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    outcome, options = await _claim(
        session_factory, organization_id, job_id, maintenance_factory or _maintenance
    )
    if options is None:
        return outcome
    frozen = False
    key = archive_storage.archive_object_key(organization_id, job_id)
    uploaded = False
    client: Any = None
    try:
        if options.freeze:
            frozen = await _freeze(session_factory, organization_id)
        deps = deps_factory(options)
        client = deps.storage_client
        tracker = ProgressTracker(JobProgressSink(session_factory, organization_id, job_id))
        await tracker.stage("starting")
        with tempfile.NamedTemporaryFile(prefix="rxa-export-", suffix=".tmp") as sink:
            result = await build_archive(
                cast(BinaryIO, sink), passphrase, organization_id, options, deps, tracker
            )
            sink.flush()
            await tracker.stage("uploading")
            uploaded = True
            await _upload(client, sink.name, key)
        await _complete(session_factory, organization_id, job_id, key, result, tracker)
        return "completed"
    except asyncio.CancelledError:
        # The task was cancelled (worker shutdown or revoke): leave no running job and no archive.
        _logger.warning("portability.export.failed", reason="cancelled", error_type="Cancelled")
        if uploaded and client is not None:
            await _discard(client, key)
        await _fail(session_factory, organization_id, job_id, MESSAGE_CANCELLED, "cancelled")
        raise
    except Exception as exc:
        code, message = _failure(exc)
        _logger.warning("portability.export.failed", reason=code, error_type=type(exc).__name__)
        if uploaded and client is not None:
            await _discard(client, key)
        await _fail(session_factory, organization_id, job_id, message, code)
        return "failed"
    finally:
        if frozen:
            await _release(session_factory, organization_id)


async def _discard(client: Any, key: str) -> None:
    from app.clients import object_storage

    try:
        await object_storage.delete_object(client, Bucket=settings.object_storage_bucket, Key=key)
    except Exception as exc:
        _logger.warning("portability.export.discard_failed", error_type=type(exc).__name__)


async def _complete(
    factory: JobSessionFactory,
    organization_id: UUID,
    job_id: UUID,
    key: str,
    result: ExportResult,
    tracker: ProgressTracker,
) -> None:
    tracker.finish()
    now = datetime.now(UTC)
    await _update(
        factory,
        organization_id,
        job_id,
        status="completed",
        stage="completed",
        completed_at=now,
        expires_at=archive_storage.expiry_from(now),
        archive_object_key=key,
        archive_sha256=result.ciphertext_sha256,
        format_version=result.manifest.format_version,
        artifact_filename=archive_storage.ARCHIVE_NAME,
        artifact_mime_type="application/octet-stream",
        # The column is a 32-bit integer; a bigger archive reports its size by its object.
        artifact_size_bytes=result.ciphertext_size if result.ciphertext_size < 2**31 else None,
        records_processed=tracker.state.rows,
        warnings_json=[{"message": text} for text in result.warnings],
        progress_json=tracker.state.as_json(),
        error_message=None,
    )


async def _fail(
    factory: JobSessionFactory, organization_id: UUID, job_id: UUID, message: str, code: str
) -> None:
    try:
        await _update(
            factory,
            organization_id,
            job_id,
            status="failed",
            stage="cancelled" if code == "cancelled" else "failed",
            completed_at=datetime.now(UTC),
            error_message=message,
        )
    except Exception as exc:
        _logger.error("portability.export.fail_update_failed", error_type=type(exc).__name__)


async def fail_unopened_job(
    organization_id: UUID, job_id: UUID, *, session_factory: JobSessionFactory | None = None
) -> None:
    """The passphrase envelope was invalid or expired: fail the queued job with a safe note."""
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    await _fail(session_factory, organization_id, job_id, MESSAGE_ENVELOPE, "envelope")


async def fail_job(
    organization_id: UUID,
    job_id: UUID,
    message: str,
    code: str,
    *,
    session_factory: JobSessionFactory | None = None,
) -> None:
    """Fail a job that never started (queued) with a fixed safe message."""
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    await _fail(session_factory, organization_id, job_id, message, code)
