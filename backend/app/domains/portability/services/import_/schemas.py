"""Import plan and validation report stored on the job (``plan`` column, R17-06).

Everything here is safe to show to the organization owner and the operator: counts, table and
column names, codes, and fixed messages. No row content, object keys, document text, secrets,
or data of other organizations. The identity preview lists only addresses that are in the
archive itself, capped, with a flag whether the address already exists on the target.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domains.portability.archive.manifest import EmbeddingInfo

Severity = Literal["error", "warning", "info"]
Route = Literal["archive_v2", "legacy_v1"]
IdMode = Literal["preserve", "remap"]
EmbeddingDecisionKind = Literal["reuse", "re_embed", "none"]
SCHEMA_VERSION = 1


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Issue(_Model):
    code: str = Field(max_length=64)
    severity: Severity
    message: str = Field(max_length=500)
    table: str | None = Field(default=None, max_length=128)
    column: str | None = Field(default=None, max_length=128)
    count: int | None = None


class CheckResult(_Model):
    name: str = Field(max_length=64)
    status: Literal["passed", "warning", "failed", "skipped"]


class TablePlan(_Model):
    table: str
    rows_in_archive: int
    to_create: int
    skipped: int = 0
    reissued_columns: list[str] = Field(default_factory=list)
    status_override: dict[str, Any] = Field(default_factory=dict)
    skipped_columns: list[str] = Field(default_factory=list)
    defaulted_columns: list[str] = Field(default_factory=list)
    upcast_from: str | None = None


class ObjectsPlan(_Model):
    in_archive: int = 0
    bytes: int = 0
    scanned: int = 0
    unscanned: int = 0
    unavailable_references: int = 0


class EmbeddingPlan(_Model):
    decision: EmbeddingDecisionKind
    reason: str = Field(max_length=300)
    archive: EmbeddingInfo | None = None
    target: EmbeddingInfo | None = None
    vector_points: int = 0
    chunks_to_embed: int = 0


class GraphPlan(_Model):
    nodes: int = 0
    relationships: int = 0


class IdentityEntry(_Model):
    email: str = Field(max_length=255)
    status: Literal["matched", "to_create"]


class IdentityPlan(_Model):
    users_in_archive: int = 0
    matched: int = 0
    to_create: int = 0
    id_conflicts: int = 0
    sample: list[IdentityEntry] = Field(default_factory=list)
    sample_truncated: bool = False


class OrganizationPlan(_Model):
    name: str | None = None
    slug: str | None = None
    slug_conflict: bool = False
    suggested_slug: str | None = None
    domains: list[str] = Field(default_factory=list)
    domain_conflicts: list[str] = Field(default_factory=list)
    domain_conflict_count: int = 0


class SkippedRows(_Model):
    table: str
    reason: str = Field(max_length=64)
    count: int


class FollowUp(_Model):
    """An action the owner must take after the import (the importer cannot do it)."""

    code: str = Field(max_length=48)
    message: str = Field(max_length=300)
    count: int | None = None


class ImportPlan(_Model):
    schema_version: int = SCHEMA_VERSION
    format_version: str
    source_alembic_head: str
    target_alembic_head: str
    id_mode: IdMode
    id_collisions: dict[str, int] = Field(default_factory=dict)
    organization: OrganizationPlan = Field(default_factory=OrganizationPlan)
    tables: list[TablePlan] = Field(default_factory=list)
    unknown_tables: list[str] = Field(default_factory=list)
    skipped_rows: list[SkippedRows] = Field(default_factory=list)
    objects: ObjectsPlan = Field(default_factory=ObjectsPlan)
    embedding: EmbeddingPlan
    graph: GraphPlan = Field(default_factory=GraphPlan)
    identity: IdentityPlan = Field(default_factory=IdentityPlan)
    unmapped_user_references: int = 0
    follow_ups: list[FollowUp] = Field(default_factory=list)


class ArchiveSummary(_Model):
    format_version: str | None = None
    source_app_version: str | None = None
    alembic_head: str | None = None
    exported_at: str | None = None
    partial: bool = False
    features: list[str] = Field(default_factory=list)
    total_rows: int = 0
    ciphertext_sha256: str | None = None


class ImportValidationReport(_Model):
    schema_version: int = SCHEMA_VERSION
    ok: bool
    route: Route = "archive_v2"
    archive: ArchiveSummary = Field(default_factory=ArchiveSummary)
    errors: list[Issue] = Field(default_factory=list)
    warnings: list[Issue] = Field(default_factory=list)
    infos: list[Issue] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)
    plan: ImportPlan | None = None
