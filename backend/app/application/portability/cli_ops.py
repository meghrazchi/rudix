"""Operator operations behind ``scripts/org_export.py`` and ``scripts/org_import.py`` (R17-09).

They use the same services as the API and the workers, in this process, so they work when the
API is disabled or the instances cannot reach each other. Reports use the ``operator``
audience (the full report). Every operation writes audit events with ``surface: cli`` and no
actor; the passphrase is a parameter, never stored, logged or audited.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import org_data_audit as audit
from app.application.portability.cli_support import CliError
from app.application.portability.export_job import create_export_job
from app.core.config import settings
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.services import archive_storage, job_guard, org_lifecycle
from app.domains.portability.services.apply.options import (
    ApplyOptions,
    MappingError,
    attach_options,
    options_from_parameters,
    parse_mapping,
)
from app.domains.portability.services.export.options import ExportOptions
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.report_view import report_view
from app.domains.portability.services.import_.schemas import ImportValidationReport
from app.models.organization import Organization
from app.models.portability import WorkspacePortabilityJob

OPERATOR_AUDIENCE: Final[str] = "operator"
CLI_SURFACE: Final[str] = "cli"
READ_BYTES: Final[int] = 8 * 1024 * 1024
RESUMABLE_STATUSES: Final[tuple[str, ...]] = ("running", "failed")

Runner = Callable[..., Awaitable[str]]


@dataclass
class CliEnv:
    """The collaborators of one CLI run (replaced by fakes in tests)."""

    session_factory: Callable[[], AsyncSession]
    storage: Any
    run_export: Runner
    run_validation: Runner
    run_apply: Runner
    rollback: Callable[[WorkspacePortabilityJob], Awaitable[dict[str, int]]]


def default_env() -> CliEnv:
    from app.application.portability.export_job import run_export_job
    from app.application.portability.import_apply import rollback_import, run_apply_job
    from app.application.portability.import_validate import run_validation_job
    from app.clients.object_storage_client import get_object_storage_client
    from app.db.session import SessionLocal

    storage = get_object_storage_client()
    if storage is None:
        raise CliError("File storage is not configured.")
    return CliEnv(
        session_factory=SessionLocal,
        storage=storage,
        run_export=run_export_job,
        run_validation=run_validation_job,
        run_apply=run_apply_job,
        rollback=rollback_import,
    )


def part_size() -> int:
    """Bytes per uploaded part: at most 16 MiB, within the instance's part limits."""
    wanted = min(settings.portability_upload_max_chunk_bytes, 16 * 1024**2)
    return max(wanted, min(settings.portability_upload_min_part_bytes, wanted))


def _scoped(env: CliEnv, organization_id: UUID) -> AsyncSession:
    session = env.session_factory()
    bind_session_tenant(session, organization_id)
    return session


async def _require_organization(session: AsyncSession, organization_id: UUID) -> None:
    found = await session.execute(select(Organization.id).where(Organization.id == organization_id))
    if found.scalar_one_or_none() is None:
        raise CliError("The organization was not found.")


async def _load(
    session: AsyncSession, organization_id: UUID, job_id: UUID, job_type: str
) -> WorkspacePortabilityJob:
    job = (
        await session.execute(
            select(WorkspacePortabilityJob).where(
                WorkspacePortabilityJob.id == job_id,
                WorkspacePortabilityJob.organization_id == organization_id,
                WorkspacePortabilityJob.job_type == job_type,
                WorkspacePortabilityJob.kind == job_guard.FULL_KIND,
            )
        )
    ).scalar_one_or_none()
    if job is None:
        raise CliError("The job was not found.")
    return job


async def _note(
    env: CliEnv,
    organization_id: UUID,
    job_id: UUID,
    job_type: str,
    action: str,
    extra: dict[str, Any] | None = None,
) -> None:
    async with _scoped(env, organization_id) as session:
        job = await _load(session, organization_id, job_id, job_type)
        await audit.record(
            session,
            organization_id=organization_id,
            actor_user_id=None,
            action=action,
            job=job,
            request_id=None,
            surface=CLI_SURFACE,
            extra=extra,
        )
        await session.commit()


# ---- export ------------------------------------------------------------------------------


async def _write_archive(storage: Any, key: str, output: Path) -> tuple[str, int]:
    opened = await archive_storage.open_download(storage, key, None)
    digest = hashlib.sha256()
    size = 0
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as sink:
            async for chunk in opened.chunks:
                digest.update(chunk)
                size += len(chunk)
                sink.write(chunk)
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return digest.hexdigest(), size


async def export_organization(
    env: CliEnv,
    *,
    organization_id: UUID,
    output: Path,
    options: ExportOptions,
    passphrase: str,
) -> dict[str, Any]:
    """Export the organization to ``output`` (a new file, mode 0600); returns a summary."""
    if output.exists():
        raise CliError("The output file already exists.")
    async with _scoped(env, organization_id) as session:
        await _require_organization(session, organization_id)
        try:
            job = await create_export_job(
                session, organization_id=organization_id, user_id=None, options=options
            )
        except job_guard.JobAlreadyRunning as exc:
            raise CliError("A portability job is already running for this organization.") from exc
        await audit.record(
            session,
            organization_id=organization_id,
            actor_user_id=None,
            action=audit.EXPORT_REQUESTED,
            job=job,
            request_id=None,
            surface=CLI_SURFACE,
            extra={"strict": options.strict, "freeze": options.freeze, "partial": options.partial},
        )
        await session.commit()
        job_id = job.id
    outcome = await env.run_export(
        organization_id=organization_id, job_id=job_id, passphrase=passphrase
    )
    async with _scoped(env, organization_id) as session:
        job = await _load(session, organization_id, job_id, "export")
        key, expected, message = job.archive_object_key, job.archive_sha256, job.error_message
    if outcome != "completed" or key is None:
        await _note(env, organization_id, job_id, "export", audit.JOB_FAILED, {"outcome": outcome})
        raise CliError(f"The export did not complete ({outcome}). {message or ''}".strip())
    digest, size = await _write_archive(env.storage, key, output)
    if expected is not None and digest != expected:
        output.unlink()
        raise CliError("The downloaded archive does not match its checksum.")
    await _note(
        env, organization_id, job_id, "export", audit.EXPORT_DOWNLOADED, {"size_bytes": size}
    )
    return {"job_id": str(job_id), "sha256": digest, "size_bytes": size, "output": str(output)}


# ---- import ------------------------------------------------------------------------------


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(READ_BYTES):
            digest.update(block)
    return digest.hexdigest()


async def _upload_file(env: CliEnv, organization_id: UUID, archive: Path, size: int) -> UUID:
    sha256 = _file_digest(archive)
    try:
        async with _scoped(env, organization_id) as session:
            await _require_organization(session, organization_id)
            job = await upload.create_import_job(
                session, organization_id=organization_id, user_id=None, total_size=size
            )
            await audit.record(
                session,
                organization_id=organization_id,
                actor_user_id=None,
                action=audit.IMPORT_UPLOAD_STARTED,
                job=job,
                request_id=None,
                surface=CLI_SURFACE,
                extra={"declared_size_bytes": size},
            )
            await session.commit()
            job_id = job.id
        offset = 0
        with archive.open("rb") as source:
            while data := source.read(part_size()):
                async with _scoped(env, organization_id) as session:
                    await upload.append_chunk(
                        session,
                        env.storage,
                        organization_id=organization_id,
                        job_id=job_id,
                        offset=offset,
                        data=data,
                    )
                    await session.commit()
                offset += len(data)
        async with _scoped(env, organization_id) as session:
            await upload.finalize_upload(
                session,
                env.storage,
                organization_id=organization_id,
                job_id=job_id,
                total_size=size,
                sha256=sha256,
            )
            await session.commit()
    except job_guard.JobAlreadyRunning as exc:
        raise CliError("A portability job is already running for this organization.") from exc
    except upload.UploadError as exc:
        raise CliError(exc.message) from exc
    await _note(
        env, organization_id, job_id, "import", audit.IMPORT_UPLOAD_FINALIZED, {"size_bytes": size}
    )
    return job_id


async def validate_archive(
    env: CliEnv, *, organization_id: UUID, archive: Path, passphrase: str
) -> dict[str, Any]:
    """Upload ``archive`` as an import job under ``organization_id`` and validate it."""
    try:
        size = archive.stat().st_size
    except OSError as exc:
        raise CliError("The archive file could not be read.") from exc
    job_id = await _upload_file(env, organization_id, archive, size)
    await _note(env, organization_id, job_id, "import", audit.IMPORT_VALIDATE_REQUESTED)
    outcome = await env.run_validation(
        organization_id=organization_id, job_id=job_id, passphrase=passphrase
    )
    return {"outcome": outcome, **await import_status(env, organization_id, job_id)}


def _mapping_options(
    path: Path | None, send_emails: bool, owner_email: str | None, current: ApplyOptions
) -> ApplyOptions:
    """Operator options: the mapping file (or the stored mapping), the audience and the owner."""
    if path is None:
        mapping = current.mapping
    else:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            mapping = parse_mapping(document if isinstance(document, dict) else {"members": None})
        except (OSError, ValueError, MappingError) as exc:
            raise CliError("The mapping file is not valid.") from exc
    try:
        return ApplyOptions(
            mapping=mapping,
            send_set_password_emails=send_emails,
            audience="operator",
            owner_email=owner_email,
        ).normalized()
    except MappingError as exc:
        raise CliError(str(exc)) from exc


async def apply_import(
    env: CliEnv,
    *,
    organization_id: UUID,
    job_id: UUID,
    passphrase: str,
    mapping_file: Path | None = None,
    send_set_password_emails: bool = False,
    owner_email: str | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Apply a validated import (or, with ``resume``, continue a failed or interrupted one)."""
    async with _scoped(env, organization_id) as session:
        job = await _load(session, organization_id, job_id, "import")
        report = ImportValidationReport.model_validate(job.plan_json) if job.plan_json else None
        if report is None or not report.ok or report.route != "archive_v2":
            raise CliError("The import has no valid validation report.")
        if resume and job.status not in RESUMABLE_STATUSES:
            raise CliError("Only a failed or interrupted apply can be resumed.")
        if not resume and job.status != "validated":
            raise CliError("The import must be validated before it is applied.")
        if not resume:
            options = _mapping_options(
                mapping_file,
                send_set_password_emails,
                owner_email,
                options_from_parameters(job.parameters_json),
            )
            job.parameters_json = attach_options(job.parameters_json, options)
        await audit.record(
            session,
            organization_id=organization_id,
            actor_user_id=None,
            action=audit.IMPORT_APPLY_REQUESTED,
            job=job,
            request_id=None,
            surface=CLI_SURFACE,
            extra={"resume": resume},
        )
        await session.commit()
    outcome = await env.run_apply(
        organization_id=organization_id, job_id=job_id, passphrase=passphrase
    )
    if outcome == "failed":
        await _note(env, organization_id, job_id, "import", audit.JOB_FAILED, {"outcome": outcome})
    return {"outcome": outcome, **await import_status(env, organization_id, job_id)}


async def rollback_import(env: CliEnv, *, organization_id: UUID, job_id: UUID) -> dict[str, Any]:
    """Delete the organization a failed import left behind (only when it is ``import_failed``)."""
    async with _scoped(env, organization_id) as session:
        job = await _load(session, organization_id, job_id, "import")
        try:
            removed = await env.rollback(job)
        except org_lifecycle.OrganizationLifecycleError as exc:
            raise CliError(str(exc)) from exc
    await _note(
        env, organization_id, job_id, "import", audit.IMPORT_ROLLED_BACK, {"removed": removed}
    )
    return {"job_id": str(job_id), "removed": removed}


async def import_status(env: CliEnv, organization_id: UUID, job_id: UUID) -> dict[str, Any]:
    """Job state and the operator (full) view of the validation report."""
    async with _scoped(env, organization_id) as session:
        job = await _load(session, organization_id, job_id, "import")
        report = None
        if job.plan_json:
            full = ImportValidationReport.model_validate(job.plan_json)
            report = report_view(full, OPERATOR_AUDIENCE).model_dump(mode="json")
        return {
            "job_id": str(job.id),
            "status": job.status,
            "stage": job.stage,
            "error_message": job.error_message,
            "progress": job.progress_json,
            "archive_sha256": job.archive_sha256,
            "target_organization_id": (
                str(job.target_organization_id) if job.target_organization_id else None
            ),
            "report": report,
        }
