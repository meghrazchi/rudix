"""The API view of a portability job: the F186 shape plus the full-archive fields (R17-09)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.domains.admin.services.portability_service import WorkspacePortabilityService
from app.domains.portability.schemas.api import PortabilityJobResponse
from app.domains.portability.services.apply.options import PARAMETERS_KEY
from app.models.portability import WorkspacePortabilityJob

_service = WorkspacePortabilityService()
# Progress keys that belong to the worker, not to a client.
_HIDDEN_PROGRESS: frozenset[str] = frozenset({"checkpoint"})


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _archive_downloadable(job: WorkspacePortabilityJob, now: datetime) -> bool:
    return (
        job.job_type == "export"
        and job.kind == "full"
        and job.status == "completed"
        and job.archive_object_key is not None
        and (job.expires_at is None or _aware(job.expires_at) > now)
    )


def _public_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """The job parameters without the member mapping (it holds email addresses)."""
    shown = {k: v for k, v in parameters.items() if k != PARAMETERS_KEY}
    applied = parameters.get(PARAMETERS_KEY)
    if isinstance(applied, dict):
        mapping = applied.get("mapping") or {}
        shown[PARAMETERS_KEY] = {
            "send_set_password_emails": bool(applied.get("send_set_password_emails")),
            "mapped_members": len(mapping.get("members") or {}),
        }
    return shown


def job_response(job: WorkspacePortabilityJob) -> PortabilityJobResponse:
    base = _service.to_response(job)
    data = base.model_dump()
    data["parameters"] = _public_parameters(data["parameters"])
    if job.kind == "full":
        data["download_available"] = _archive_downloadable(job, datetime.now(UTC))
    progress = {k: v for k, v in (job.progress_json or {}).items() if k not in _HIDDEN_PROGRESS}
    return PortabilityJobResponse(
        **data,
        kind=job.kind,  # type: ignore[arg-type]
        stage=job.stage,
        progress=progress or None,
        cancel_requested_at=job.cancel_requested_at,
        archive_sha256=job.archive_sha256,
        format_version=job.format_version,
        target_organization_id=(
            str(job.target_organization_id) if job.target_organization_id else None
        ),
    )
