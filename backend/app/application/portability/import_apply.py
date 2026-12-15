"""Apply job of a full import: create the organization, load, verify, activate (R17-07, R17-08).

Runs in the Celery worker (task ``portability.import.apply``). A job validated with route
``archive_v2`` and ``ok`` starts a NEW organization in state ``importing`` (invisible to logins
and schedulers), loads relational rows, files, vectors and graph under that organization, and
verifies the result. Success activates the organization (``complete_import``); failure leaves it
``import_failed`` and the job ``failed`` with a safe message. A failed or crashed run resumes
from its checkpoint; ``rollback_import`` removes a failed organization and everything in it.

The passphrase arrives as a sealed envelope and is never stored. Imported rows are written
with Core statements only (no ORM flush), so no webhook, email, notification, or usage event
fires for them. Rows keep their own timestamps; audit and usage rows carry ``imported: true``
in their metadata.
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select, update

from app.application.portability import import_apply_identity
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_portability import record_volume, track_job
from app.db.tenant_context import bind_session_tenant
from app.domains.portability.archive import ArchiveError, ArchiveReader
from app.domains.portability.services import job_guard, org_lifecycle
from app.domains.portability.services.apply import followups, rollback
from app.domains.portability.services.apply.env import ApplyEnv, Run
from app.domains.portability.services.apply.identity import (
    IdentityError,
)
from app.domains.portability.services.apply.options import (
    ApplyOptions,
    MappingError,
    options_from_parameters,
)
from app.domains.portability.services.apply.pipeline import (
    load_archive,
    make_context,
    make_transformers,
)
from app.domains.portability.services.apply.progress import (
    ApplyState,
    Control,
    ImportCancelled,
)
from app.domains.portability.services.apply.stream import Walk, prepare
from app.domains.portability.services.apply.verify import verify_import
from app.domains.portability.services.apply.writer import insert_rows
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.schemas import ImportPlan, ImportValidationReport
from app.models.portability import WorkspacePortabilityJob

_logger = get_logger("portability.import")

MESSAGE_CANCELLED: Final[str] = "The import was cancelled. Roll it back or start it again."
MESSAGE_UPLOAD: Final[str] = "The uploaded file changed since it was validated. Upload it again."
MESSAGE_ARCHIVE: Final[str] = "The archive could not be read. Check the passphrase."
MESSAGE_ENVELOPE: Final[str] = "The import request expired before it started. Start it again."
MESSAGE_VERIFY: Final[str] = "The imported data did not pass verification. Roll the import back."
MESSAGE_NO_BYPASS: Final[str] = (
    "The instance has no cross-tenant database role configured, so an import cannot be "
    "applied safely. Ask an operator to set DATABASE_MAINTENANCE_URL."
)
MESSAGE_FAILED: Final[str] = "The import failed. Ask an operator to check the worker logs."
MESSAGE_MAPPING: Final[str] = "The member mapping cannot be applied."
STARTABLE: Final[tuple[str, ...]] = ("validated",)


@dataclass(slots=True)
class Claimed:
    plan: ImportPlan
    options: ApplyOptions
    state: ApplyState
    total: int
    sha256: str | None
    acting_user: UUID | None = None


def organization_id_for(job_id: UUID) -> UUID:
    """The id of the organization an import job creates (stable, so a retry finds it)."""
    return uuid5(job_id, "organization")


def _is_stale(job: WorkspacePortabilityJob) -> bool:
    """A running job whose heartbeat (``updated_at``) is older than the stale window."""
    beat = job.updated_at if job.updated_at.tzinfo else job.updated_at.replace(tzinfo=UTC)
    return (datetime.now(UTC) - beat).total_seconds() > settings.portability_job_stale_seconds


async def _claim(env: ApplyEnv, org: UUID, job_id: UUID) -> tuple[str, Claimed | None]:
    """Move to ``running``. Outcome: started, resumed, busy or skipped.

    The job row is locked while it is read (``FOR UPDATE``, so a second delivery waits and then
    sees the fresh heartbeat) and the move is a compare-and-set on the status, so two deliveries
    of the same task cannot both run it. A ``running`` job is taken over only when its heartbeat
    (``updated_at``, touched by every batch) is stale, i.e. a crashed worker; a live one is left
    alone.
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
        if job is None or job.plan_json is None:
            return "skipped", None
        state = ApplyState.from_json(job.checkpoint_json)
        resumed = state.target_org is not None and (
            job.status == "failed" or (job.status == "running" and _is_stale(job))
        )
        # A worker that died before its first checkpoint left a stale ``running`` job with
        # nothing loaded yet: it restarts from the beginning (the organization id is stable).
        stale_start = job.status == "running" and not resumed and _is_stale(job)
        if job.status not in STARTABLE and not resumed and not stale_start:
            return "skipped", None
        report = ImportValidationReport.model_validate(job.plan_json)
        if not report.ok or report.route != "archive_v2" or report.plan is None:
            return "skipped", None
        if not (resumed or stale_start) and not await _may_start(env):
            return "busy", None
        try:
            options = options_from_parameters(job.parameters_json)
        except MappingError:
            return "skipped", None
        upload_state = dict((job.progress_json or {}).get("upload") or {})
        started = job.started_at if resumed and job.started_at else datetime.now(UTC)
        taken = await session.execute(
            update(WorkspacePortabilityJob)
            .where(
                WorkspacePortabilityJob.id == job_id,
                WorkspacePortabilityJob.status == job.status,
            )
            .values(
                status="running",
                stage="applying",
                started_at=started,
                cancel_requested_at=None,
                error_message=None,
                completed_at=None,
                updated_at=datetime.now(UTC),
            )
        )
        if taken.rowcount != 1:  # type: ignore[attr-defined]
            return "skipped", None
        claimed = Claimed(
            plan=report.plan, options=options, state=state,
            total=int(upload_state.get("total") or 0),
            sha256=report.archive.ciphertext_sha256 or job.archive_sha256,
            acting_user=job.created_by_user_id,
        )  # fmt: skip
        await session.commit()
    return ("resumed" if resumed else "started"), claimed


def _maintenance_bypasses_rls() -> bool:
    from app.application.portability.import_validate import maintenance_bypasses_rls

    return maintenance_bypasses_rls()


async def _may_start(env: ApplyEnv) -> bool:
    async with env.read_factory() as session:
        return await job_guard.may_start(session)


async def _create_organization(
    env: ApplyEnv, run_org: UUID, plan: ImportPlan, row: dict[str, Any]
) -> None:
    """Insert the new organization in state ``importing`` (a retry finds it by its id)."""
    table = env.tables["organizations"]
    async with env.read_factory() as session:
        found = (await session.execute(select(table.c.id).where(table.c.id == run_org))).first()
        if found is not None:
            return
        slug = plan.organization.slug or f"import-{run_org.hex[:8]}"
        candidates = [slug, plan.organization.suggested_slug or f"{slug[:240]}-{uuid4().hex[:6]}"]
        for candidate in candidates:
            clash = select(table.c.id).where(table.c.slug == candidate)
            if (await session.execute(clash)).first() is None:
                slug = candidate
                break
        else:
            slug = f"{slug[:240]}-{uuid4().hex[:6]}"
        values = {
            "id": run_org,
            "name": plan.organization.name or row.get("name") or "Imported organization",
            "slug": slug,
            "lifecycle_state": org_lifecycle.new_import_organization_state(),
            **{
                k: row[k]
                for k in ("sample_docs_enabled", "analytics_enabled", "onboarding_reset_at")
                if k in row
            },
        }
        await insert_rows(session, table, [values])
        await session.commit()


async def _spool_and_verify(
    env: ApplyEnv, org: UUID, job_id: UUID, claimed: Claimed, passphrase: str, path: Path, sink: Any
) -> ArchiveReader:
    sha = await upload.spool_upload(env.storage_client, org, job_id, sink, claimed.total)
    if claimed.sha256 and sha != claimed.sha256:
        raise ChangedUpload
    reader = ArchiveReader(path, passphrase, env.limits)
    await asyncio.to_thread(reader.verify)
    return reader


class ChangedUpload(Exception):
    """The stored upload no longer matches the checksum that was validated."""


@track_job("import_apply")
async def run_apply_job(
    *,
    organization_id: UUID,
    job_id: UUID,
    passphrase: str,
    env: ApplyEnv | None = None,
) -> str:
    """Returns ``completed``, ``failed``, ``busy`` or ``skipped``."""
    if env is None:
        from app.application.portability.import_apply_env import default_env

        env = default_env()
    outcome, claimed = await _claim(env, organization_id, job_id)
    if claimed is None:
        return outcome
    control = Control(env.session_factory, organization_id, job_id)
    check = env.bypass_check or _maintenance_bypasses_rls
    if not check():
        return await _fail(env, control, claimed.state, None, MESSAGE_NO_BYPASS, "failed")
    new_org = organization_id_for(job_id)
    state = claimed.state
    try:
        with tempfile.NamedTemporaryFile(prefix="rxa-apply-", suffix=".tmp") as sink:
            await control.update(stage="verifying")
            reader = await _spool_and_verify(
                env, organization_id, job_id, claimed, passphrase, Path(sink.name), sink
            )
            return await _apply(env, control, claimed, reader, organization_id, job_id, new_org)
    except ImportCancelled:
        return await _fail(env, control, state, new_org, MESSAGE_CANCELLED, "cancelled")
    except (ChangedUpload, upload.UploadError):
        return await _fail(env, control, state, None, MESSAGE_UPLOAD, "failed")
    except ArchiveError:
        return await _fail(env, control, state, None, MESSAGE_ARCHIVE, "failed")
    except IdentityError as exc:
        return await _fail(env, control, state, None, exc.message, "failed")
    except Exception as exc:
        _logger.warning("portability.import.apply_failed", error_type=type(exc).__name__)
        return await _fail(env, control, state, new_org, MESSAGE_FAILED, "failed")


async def _apply(
    env: ApplyEnv,
    control: Control,
    claimed: Claimed,
    reader: ArchiveReader,
    acting_org: UUID,
    job_id: UUID,
    new_org: UUID,
) -> str:
    state, plan = claimed.state, claimed.plan
    prepared = await prepare(
        reader, env.tables, env.schema.chain, env.limits,
        needs_refs="objects" in reader.manifest.features,
    )  # fmt: skip
    identity = await import_apply_identity.plan(env, claimed, prepared, new_org)
    await control.update(stage="creating_organization")
    await _create_organization(env, new_org, plan, prepared.organization)
    state.target_org = new_org
    await _restore_importing(env, new_org)
    await control.update(
        target_organization_id=new_org, checkpoint_json=state.to_json(), stage="loading"
    )
    await import_apply_identity.insert_users(env, new_org, identity, state)
    ctx, ids = make_context(env, new_org, plan.id_mode, identity)
    transformers, deferred = make_transformers(env.tables, ctx)
    run = Run(
        env=env, plan=plan, state=state, control=control, reader=reader,
        walk=Walk(reader, env.limits), new_org=new_org, acting_org=acting_org, job_id=job_id,
        ids=ids, identity=identity, prepared=prepared, transformers=transformers,
        deferred=deferred, refs_by_sha=prepared.refs_by_sha(),
    )  # fmt: skip
    await load_archive(run)
    await control.update(stage="verifying_import")
    verification = await verify_import(run)
    if not verification.ok:
        _logger.warning("portability.import.verification_failed", checks=verification.failures)
        state.counters["verification_failures"] = len(verification.failures)
        return await _fail(
            env, control, state, new_org, MESSAGE_VERIFY, "failed", details=verification.failures
        )
    return await _activate(env, control, run, verification.checked, claimed.options)


async def _restore_importing(env: ApplyEnv, org: UUID) -> None:
    """A resumed run of a failed import puts the organization back into ``importing``."""
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        if await org_lifecycle.get_state(session, org) == org_lifecycle.State.import_failed:
            await org_lifecycle.retry_import(session, org)
            await session.commit()


async def _activate(
    env: ApplyEnv, control: Control, run: Run, checked: dict[str, int], options: ApplyOptions
) -> str:
    async with env.session_factory() as session:
        bind_session_tenant(session, run.new_org)
        await org_lifecycle.complete_import(session, run.new_org)
        await session.commit()
    summary = await _after_activation(env, run, options)
    summary["verified"] = checked
    run.control.timer.finish()
    record_volume("import_apply", rows=sum(summary["rows"].values()))
    await control.update(
        status="completed",
        stage="completed",
        completed_at=datetime.now(UTC),
        progress_json={"result": summary},
        checkpoint_json=run.state.to_json(),
        error_message=None,
    )
    return "completed"


async def _after_activation(env: ApplyEnv, run: Run, options: ApplyOptions) -> dict[str, Any]:
    from app.workers.document_tasks import reindex_document

    queued = 0
    if run.plan.embedding.decision == "re_embed":
        queued = await followups.queue_reembed(env, run.new_org, reindex_document)
    emails = 0
    if options.send_set_password_emails:
        emails = await followups.send_set_password_emails(
            env, run.new_org, run.identity.created_ids
        )
    counters = run.state.counters
    return {
        "organization_id": str(run.new_org),
        "rows": {
            k.removeprefix("table:"): p.kept
            for k, p in run.state.parts.items()
            if k.startswith("table:")
        },
        "members": run.identity.summary(),
        "objects": counters.get("objects", 0),
        "vectors": counters.get("vectors", 0),
        "graph": {
            "nodes": counters.get("graph_nodes", 0),
            "relationships": counters.get("graph_relationships", 0),
            "skipped": env.graph_driver is None and (run.plan.graph.nodes > 0),
        },
        "reembed_queued": queued,
        "set_password_emails_sent": emails,
        "documents_unavailable": counters.get("documents_unavailable", 0),
        "rows_skipped_unlinked": counters.get("fk_skipped", 0),
        "follow_ups": _follow_ups(run),
    }


def _follow_ups(run: Run) -> list[str]:
    codes = [f.code for f in run.plan.follow_ups]
    if run.identity.skipped_existing:
        codes.append("invite_existing_users")
    if run.state.counters.get("documents_unavailable"):
        codes.append("documents_unavailable")
    return codes


async def _fail(
    env: ApplyEnv,
    control: Control,
    state: ApplyState,
    new_org: UUID | None,
    message: str,
    stage: str,
    *,
    details: list[str] | None = None,
) -> str:
    """Leave the organization ``import_failed`` (when it exists) and the job ``failed``."""
    try:
        if new_org is not None and state.target_org is not None:
            async with env.session_factory() as session:
                bind_session_tenant(session, new_org)
                if await org_lifecycle.get_state(session, new_org) == org_lifecycle.State.importing:
                    await org_lifecycle.mark_import_failed(session, new_org)
                    await session.commit()
        await control.update(
            status="failed",
            stage=stage,
            error_message=message,
            completed_at=datetime.now(UTC),
            checkpoint_json=state.to_json() if state.target_org else None,
            validation_errors_json=[{"code": c} for c in details or []],
        )
    except Exception as exc:
        _logger.error("portability.import.fail_update_failed", error_type=type(exc).__name__)
    return "failed"


async def fail_unopened_apply(
    organization_id: UUID, job_id: UUID, *, env: ApplyEnv | None = None
) -> None:
    """The passphrase envelope was invalid or expired: leave a safe note, keep ``validated``."""
    if env is None:
        from app.application.portability.import_apply_env import default_env

        env = default_env()
    await Control(env.session_factory, organization_id, job_id).update(
        error_message=MESSAGE_ENVELOPE
    )


async def rollback_import(
    job: WorkspacePortabilityJob, *, env: ApplyEnv | None = None
) -> dict[str, int]:
    """Delete the organization of a failed import and all its data (the F143 lifecycle).

    Only an organization in ``import_failed`` can be rolled back; an active or importing one
    raises ``OrganizationLifecycleError``. The job keeps its report and records the rollback.
    """
    if env is None:
        from app.application.portability.import_apply_env import default_env

        env = default_env()
    org = job.target_organization_id
    if org is None:
        raise org_lifecycle.OrganizationLifecycleError("the job has no imported organization")
    async with env.session_factory() as session:
        bind_session_tenant(session, org)
        state = await org_lifecycle.get_state(session, org)
    if state != org_lifecycle.State.import_failed:
        raise org_lifecycle.OrganizationLifecycleError("only a failed import can be rolled back")
    removed = await rollback.purge_organization(env, org)
    await Control(env.session_factory, job.organization_id, job.id).update(
        target_organization_id=None,
        checkpoint_json=None,
        stage="rolled_back",
        progress_json={"rollback": removed},
    )
    return removed
