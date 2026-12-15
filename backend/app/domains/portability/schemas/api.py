"""Pydantic contracts of the full-archive export and import API (R17-09).

Passphrases are ``SecretStr``: a validation error or a log line never echoes them. The job
view extends the F186 response additively (new optional fields only).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.domains.admin.schemas.portability import WorkspacePortabilityJobResponse
from app.domains.portability.schemas.export_options import ExportKind
from app.domains.portability.services.import_.schemas import ImportValidationReport

Passphrase = Annotated[SecretStr, Field(min_length=1, max_length=1024)]
Sha256Hex = Annotated[str, Field(pattern=r"^[A-Fa-f0-9]{64}$")]


class PortabilityJobResponse(WorkspacePortabilityJobResponse):
    """The F186 job view plus the full-archive fields (empty for metadata jobs)."""

    kind: ExportKind = "metadata_v1"
    stage: str | None = None
    progress: dict[str, Any] | None = None
    cancel_requested_at: datetime | None = None
    archive_sha256: str | None = None
    format_version: str | None = None
    target_organization_id: str | None = None


class PortabilityJobListResponse(BaseModel):
    items: list[PortabilityJobResponse]
    total: int
    limit: int
    offset: int


class ImportUploadCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_size: int = Field(ge=1, le=2**50)


class ImportUploadFinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_size: int = Field(ge=1, le=2**50)
    sha256: Sha256Hex


class ImportUploadStatusResponse(BaseModel):
    job_id: str
    received: int
    total: int | None
    complete: bool
    sha256: str | None
    max_chunk_bytes: int
    min_part_bytes: int


class ImportValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passphrase: Passphrase


class ImportApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passphrase: Passphrase
    # {"members": {email: new_email | null}, "reassign_to": email}; validated on request.
    mapping: dict[str, Any] | None = None
    # Existing platform users the import may enrol (never as owner); merged into the mapping.
    allow_existing: list[str] = Field(default_factory=list, max_length=5000)
    send_set_password_emails: bool = False


class ImportJobResponse(BaseModel):
    """An import job for its owner: status, upload state and the owner view of the report."""

    job: PortabilityJobResponse
    upload: ImportUploadStatusResponse | None = None
    report: ImportValidationReport | None = None


class JobAcceptedResponse(BaseModel):
    job: PortabilityJobResponse
