"""Validation job of a full import: spool, verify, validate, plan (R17-06).

Runs in the Celery worker (task ``portability.import.validate``). Status ``queued`` or an
earlier ``validation_failed``/``validated`` -> ``running`` (stage ``verifying`` then
``validating``) -> ``validated`` with stage ``planned``, or ``validation_failed``/``failed``
with stage ``failed`` and a safe message. The passphrase arrives as an envelope (never stored).
Nothing is written to tenant tables; the plan and report go to ``workspace_portability_jobs.plan``.
The uploaded parts are spooled to a temporary file that is removed at the end.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability.export_progress import JobProgressSink, JobSessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_portability import StageTimer, record_volume, track_job
from app.core.settings.enums import RlsEnforcement
from app.db.base import Base
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.archive import ArchiveLimits
from app.domains.portability.services import job_guard
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.compat import TargetSchema, load_target_schema
from app.domains.portability.services.import_.legacy import LEGACY_FORMAT_LABEL, is_legacy_artifact
from app.domains.portability.services.import_.schemas import (
    ArchiveSummary,
    ImportValidationReport,
)
from app.domains.portability.services.import_.validator import (
    ValidationDeps,
    validate_archive,
)
from app.models.portability import WorkspacePortabilityJob

_logger = get_logger("portability.import")

MESSAGE_CANCELLED: Final[str] = "The validation was cancelled."
MESSAGE_UPLOAD: Final[str] = "The uploaded file is incomplete or damaged. Upload it again."
MESSAGE_ENVELOPE: Final[str] = "The validation request expired before it started. Start it again."
MESSAGE_FAILED: Final[str] = "The validation failed. Ask an operator to check the worker logs."
MESSAGE_NO_BYPASS: Final[str] = (
    "The instance has no cross-tenant database role configured, so an import cannot be "
    "checked safely. Ask an operator to set DATABASE_MAINTENANCE_URL."
)
MESSAGE_INVALID: Final[str] = "The archive did not pass validation."
STARTABLE_STATUSES: Final[tuple[str, ...]] = ("queued", "validation_failed", "validated")


class ImportCancelled(Exception):
    """``cancel_requested_at`` was set on the job."""


class MaintenanceUnavailable(Exception):
    """Strict row-level security is on and no ``BYPASSRLS`` session is configured."""


def maintenance_bypasses_rls() -> bool:
    """Whether cross-tenant checks (id collisions, slug, domains, identities) see every row.

    ``maintenance_session`` falls back to the tenant-bound application role when
    ``DATABASE_MAINTENANCE_URL`` is unset; under strict RLS that session sees no foreign row,
    so the checks would report "no collision" and the apply would fail on a primary key.
    """
    return (
        settings.effective_rls_enforcement != RlsEnforcement.strict
        or settings.database_maintenance_url is not None
    )


@dataclass(slots=True)
class ValidationEnv:
    """Everything the job touches outside the job row; every part is replaceable in tests."""

    session_factory: JobSessionFactory
    read_factory: Callable[[], Any]  # async context manager yielding the cross-tenant session
    storage_client: Any
    limits: ArchiveLimits
    schema: TargetSchema
    bypass_check: Callable[[], bool] = maintenance_bypasses_rls


def default_env() -> ValidationEnv:
    from app.clients.object_storage_client import get_object_storage_client
    from app.db.session import SessionLocal, maintenance_session

    return ValidationEnv(
        session_factory=SessionLocal,
        read_factory=maintenance_session,
        storage_client=get_object_storage_client(),
        limits=ArchiveLimits.from_settings(settings),
        schema=load_target_schema(),
    )


async def _update(env: ValidationEnv, org: UUID, job_id: UUID, **values: Any) -> None:
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        await session.execute(
            update(WorkspacePortabilityJob)
            .where(
                WorkspacePortabilityJob.id == job_id,
                WorkspacePortabilityJob.organization_id == org,
            )
            .values(updated_at=datetime.now(UTC), **values)
        )
        await session.commit()


async def _may_start(env: ValidationEnv) -> bool:
    """The instance-wide cap counts every organization's jobs: not on a tenant-bound session."""
    async with env.read_factory() as session:
        return await job_guard.may_start(cast(AsyncSession, session))


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _startable(job: WorkspacePortabilityJob, now: datetime) -> bool:
    """A job that is waiting, finished, or ``running`` but silent for the stale window.

    A running job whose worker died (no ``updated_at`` write for ``portability_job_stale_seconds``)
    may be taken over; a live one touches ``updated_at`` at every stage and checkpoint.
    """
    if job.status in STARTABLE_STATUSES:
        return True
    stale = now - timedelta(seconds=settings.portability_job_stale_seconds)
    return job.status == "running" and _aware(job.updated_at) <= stale


async def _claim(env: ValidationEnv, org: UUID, job_id: UUID) -> tuple[str, dict[str, Any]]:
    """Returns ``(outcome, upload_state)``: started, busy or skipped.

    The row is locked (``SELECT ... FOR UPDATE``) until the commit, so a second delivery of the
    same task waits, then sees ``running`` with a fresh ``updated_at`` and skips.
    """
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        job = (
            await session.execute(
                select(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.id == job_id,
                    WorkspacePortabilityJob.organization_id == org,
                    WorkspacePortabilityJob.job_type == "import",
                    WorkspacePortabilityJob.kind == job_guard.FULL_KIND,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        state = dict((job.progress_json or {}).get("upload") or {}) if job else {}
        now = datetime.now(UTC)
        if job is None or not _startable(job, now) or not state.get("complete"):
            return "skipped", {}
        if not await _may_start(env):
            return "busy", {}
        job.status = "running"
        job.stage = "verifying"
        job.started_at = now
        job.updated_at = now
        job.cancel_requested_at = None
        job.error_message = None
        job.plan_json = None
        state["sha256"] = job.archive_sha256
        await session.commit()
    return "started", state


def _persist_values(report: ImportValidationReport) -> dict[str, Any]:
    ok = report.ok
    first = report.errors[0].message if report.errors else None
    return {
        "status": "validated" if ok else "validation_failed",
        "stage": "planned" if ok else "failed",
        "plan_json": report.model_dump(mode="json"),
        "warnings_json": [i.model_dump(mode="json") for i in report.warnings],
        "validation_errors_json": [i.model_dump(mode="json") for i in report.errors],
        "error_message": None if ok else (first or MESSAGE_INVALID),
        "format_version": report.archive.format_version,
        "records_processed": report.archive.total_rows,
        "completed_at": datetime.now(UTC),
    }


async def _fail(env: ValidationEnv, org: UUID, job_id: UUID, message: str, stage: str) -> None:
    try:
        await _update(
            env,
            org,
            job_id,
            status="failed" if stage == "cancelled" else "validation_failed",
            stage=stage,
            error_message=message,
            completed_at=datetime.now(UTC),
        )
    except Exception as exc:
        _logger.error("portability.import.fail_update_failed", error_type=type(exc).__name__)


def _legacy_report() -> ImportValidationReport:
    return ImportValidationReport(
        ok=True,
        route="legacy_v1",
        archive=ArchiveSummary(format_version=LEGACY_FORMAT_LABEL),
    )


@track_job("import_validate")
async def run_validation_job(
    *,
    organization_id: UUID,
    job_id: UUID,
    passphrase: str,
    env: ValidationEnv | None = None,
) -> str:
    """Returns ``validated``, ``validation_failed``, ``failed``, ``busy`` or ``skipped``."""
    env = env or default_env()
    outcome, state = await _claim(env, organization_id, job_id)
    if outcome != "started":
        return outcome
    try:
        with tempfile.NamedTemporaryFile(prefix="rxa-import-", suffix=".tmp") as sink:
            sha = await upload.spool_upload(
                env.storage_client,
                organization_id,
                job_id,
                cast(Any, sink),
                int(state.get("total") or 0),
            )
            if state.get("sha256") and sha != state["sha256"]:
                await _fail(env, organization_id, job_id, MESSAGE_UPLOAD, "failed")
                return "validation_failed"
            report = await _validate(env, organization_id, job_id, passphrase, Path(sink.name), sha)
    except ImportCancelled:
        await _fail(env, organization_id, job_id, MESSAGE_CANCELLED, "cancelled")
        return "failed"
    except MaintenanceUnavailable:
        await _fail(env, organization_id, job_id, MESSAGE_NO_BYPASS, "failed")
        return "validation_failed"
    except upload.UploadError:
        await _fail(env, organization_id, job_id, MESSAGE_UPLOAD, "failed")
        return "validation_failed"
    except Exception as exc:
        _logger.warning("portability.import.validate_failed", error_type=type(exc).__name__)
        await _fail(env, organization_id, job_id, MESSAGE_FAILED, "failed")
        return "validation_failed"
    values = _persist_values(report)
    record_volume(
        "import_validate", rows=report.archive.total_rows, nbytes=int(state.get("total") or 0)
    )
    await _update(env, organization_id, job_id, **values)
    return str(values["status"])


async def _validate(
    env: ValidationEnv,
    org: UUID,
    job_id: UUID,
    passphrase: str,
    path: Path,
    ciphertext_sha256: str,
) -> ImportValidationReport:
    if await asyncio.to_thread(is_legacy_artifact, path):
        return _legacy_report()
    if not env.bypass_check():
        raise MaintenanceUnavailable
    bridge = LoopBridge(asyncio.get_running_loop())
    cancel = JobProgressSink(env.session_factory, org, job_id)
    timer = StageTimer("import_validate")

    async def stage(name: str) -> None:
        timer.enter(name)
        await _update(env, org, job_id, stage=name)
        if await cancel.cancel_requested():
            raise ImportCancelled

    def checkpoint(table: str) -> None:
        if bridge.run(cancel.cancel_requested()):
            raise ImportCancelled
        bridge.run(_update(env, org, job_id, checkpoint_json={"table": table}))

    async with env.read_factory() as session:
        deps = ValidationDeps(
            tables=Base.metadata.tables,
            limits=env.limits,
            schema=env.schema,
            session=cast(AsyncSession, session),
            stage=stage,
            checkpoint=checkpoint,
        )
        try:
            return await validate_archive(
                path, passphrase, deps, ciphertext_sha256=ciphertext_sha256
            )
        finally:
            timer.finish()


async def fail_unopened_validation(
    organization_id: UUID, job_id: UUID, *, env: ValidationEnv | None = None
) -> None:
    """The passphrase envelope was invalid or expired: leave a safe note on the job."""
    await _fail(env or default_env(), organization_id, job_id, MESSAGE_ENVELOPE, "failed")
