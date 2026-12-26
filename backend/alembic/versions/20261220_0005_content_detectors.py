"""Content detectors, data scan policies, findings, and rescans (1.9.0, R19-05, R19-06)

Revision ID: 20261220_0005
Revises: 20261220_0004
Create Date: 2026-12-20 00:00:05.000000

Adds ``content_detectors``, ``data_scan_policies``, ``content_findings``, and
``data_scan_runs``. The built-in detector row of an organization is created on first use.

Data-safety notes:
- Additive: new tables only. The foreign keys take a brief lock on ``organizations``,
  ``users``, ``documents``, and ``document_versions``, bounded by ``lock_timeout = '5s'``.
- The four tables get the strict tenant policy.

Rollback:
- ``downgrade`` drops the tables with every detector, policy, and finding. Documents and
  ``documents.dlp_scan_result`` stay.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261220_0005"
down_revision: str | None = "20261220_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "content_detectors",
    "data_scan_policies",
    "content_findings",
    "data_scan_runs",
)
_UUID = sa.Uuid(as_uuid=True)
_TIME = sa.DateTime(timezone=True)
_ACTIVE = "status IN ('queued', 'running')"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _id() -> sa.Column:
    return sa.Column("id", _UUID, primary_key=True)


def _ref(name: str, target: str, ondelete: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, _UUID, sa.ForeignKey(f"{target}.id", ondelete=ondelete), nullable=nullable
    )


def _organization() -> sa.Column:
    return _ref("organization_id", "organizations", "CASCADE")


def _user(name: str) -> sa.Column:
    return _ref(name, "users", "SET NULL", nullable=True)


def _times() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TIME, server_default=sa.func.now(), nullable=False),
    )


def _create_detectors() -> None:
    op.create_table(
        "content_detectors",
        _id(),
        _organization(),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("blocks_answers", sa.Boolean(), nullable=False),
        _user("created_by_id"),
        _user("updated_by_id"),
        *_times(),
        sa.UniqueConstraint("organization_id", "name", name="uq_content_detectors_name"),
        sa.CheckConstraint(
            "kind IN ('builtin_pii', 'regex', 'keywords', 'topic')", name="kind_allowed"
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.CheckConstraint("NOT blocks_answers OR kind = 'topic'", name="blocks_answers_is_topic"),
        sa.Index(
            "uq_content_detectors_builtin",
            "organization_id",
            unique=True,
            postgresql_where=sa.text("kind = 'builtin_pii'"),
            sqlite_where=sa.text("kind = 'builtin_pii'"),
        ),
        sa.Index("idx_content_detectors_created_by", "created_by_id"),
        sa.Index("idx_content_detectors_updated_by", "updated_by_id"),
    )


def _create_policies() -> None:
    op.create_table(
        "data_scan_policies",
        _id(),
        _organization(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("detector_ids", sa.JSON(), nullable=False),
        sa.Column("scope", sa.String(24), nullable=False),
        sa.Column("collection_ids", sa.JSON(), nullable=False),
        sa.Column("source_ids", sa.JSON(), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("min_findings", sa.Integer(), nullable=False),
        sa.Column("min_confidence", sa.String(8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        _user("created_by_id"),
        _user("updated_by_id"),
        *_times(),
        sa.UniqueConstraint("organization_id", "name", name="uq_data_scan_policies_name"),
        sa.CheckConstraint(
            "scope IN ('all', 'collections', 'connector_sources')", name="scope_allowed"
        ),
        sa.CheckConstraint(
            "action IN ('allow', 'warn', 'restrict_from_ai', 'quarantine', 'reject')",
            name="action_allowed",
        ),
        sa.CheckConstraint("min_confidence IN ('medium', 'high')", name="min_confidence_allowed"),
        sa.CheckConstraint("min_findings >= 1", name="min_findings_positive"),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.Index("idx_data_scan_policies_created_by", "created_by_id"),
        sa.Index("idx_data_scan_policies_updated_by", "updated_by_id"),
    )


def _create_findings() -> None:
    op.create_table(
        "content_findings",
        _id(),
        _organization(),
        _ref("document_id", "documents", "CASCADE"),
        _ref("document_version_id", "document_versions", "SET NULL", nullable=True),
        _ref("detector_id", "content_detectors", "CASCADE"),
        sa.Column("detector_version", sa.Integer(), nullable=False),
        sa.Column("match_count", sa.Integer(), nullable=False),
        sa.Column("confidence", sa.String(8), nullable=False),
        sa.Column("locations", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("over_shared", sa.Boolean(), nullable=False),
        sa.Column("first_seen_at", _TIME, nullable=False),
        sa.Column("last_seen_at", _TIME, nullable=False),
        _user("reviewed_by_id"),
        sa.Column("reviewed_at", _TIME, nullable=True),
        *_times(),
        sa.UniqueConstraint("document_id", "detector_id", name="uq_content_findings_document"),
        sa.CheckConstraint("confidence IN ('low', 'medium', 'high')", name="confidence_allowed"),
        sa.CheckConstraint("status IN ('open', 'accepted', 'remediated')", name="status_allowed"),
        sa.CheckConstraint("match_count >= 0", name="match_count_not_negative"),
        sa.Index("idx_content_findings_org_seen", "organization_id", "last_seen_at", "id"),
        sa.Index("idx_content_findings_detector", "detector_id"),
        sa.Index("idx_content_findings_version", "document_version_id"),
        sa.Index("idx_content_findings_reviewer", "reviewed_by_id"),
    )


def _create_runs() -> None:
    op.create_table(
        "data_scan_runs",
        _id(),
        _organization(),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(24), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("cursor_document_id", _UUID, nullable=True),
        sa.Column("restart_requested", sa.Boolean(), nullable=False),
        sa.Column("documents_total", sa.Integer(), nullable=False),
        sa.Column("documents_scanned", sa.Integer(), nullable=False),
        sa.Column("documents_failed", sa.Integer(), nullable=False),
        sa.Column("next_batch_at", _TIME, nullable=False),
        sa.Column("finished_at", _TIME, nullable=True),
        _user("requested_by_id"),
        *_times(),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')", name="status_allowed"
        ),
        sa.CheckConstraint(
            "trigger IN ('manual', 'policy_changed', 'detector_changed')", name="trigger_allowed"
        ),
        sa.UniqueConstraint("organization_id", "idempotency_key", name="uq_data_scan_runs_key"),
        sa.Index(
            "uq_data_scan_runs_active",
            "organization_id",
            unique=True,
            postgresql_where=sa.text(_ACTIVE),
            sqlite_where=sa.text(_ACTIVE),
        ),
        sa.Index("idx_data_scan_runs_requested_by", "requested_by_id"),
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_detectors()
    _create_policies()
    _create_findings()
    _create_runs()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(sa.text(statement))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
