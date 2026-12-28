"""Automations: definitions, runs, results, and organization settings (AU-02)

Revision ID: 20261228_0004
Revises: 20261228_0003
Create Date: 2026-12-28 00:00:04.000000

Data-safety notes:
- Additive: eight new, empty tables with the strict tenant policy. No existing row changes.
- The tables hold content (results) and settings a person typed. Their retention is on by
  default (``AUTOMATION_RESULT_RETENTION_DAYS``, ``AUTOMATION_RUN_RETENTION_DAYS``).

Rollback:
- The first step is the flag ``automations`` or ``AUTOMATIONS_PAUSED``: nothing starts and all
  data stays. ``downgrade`` drops the tables with every automation and result; use it in
  development only.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261228_0004"
down_revision: str | None = "20261228_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "automations",
    "automation_runs",
    "automation_seen_documents",
    "automation_org_settings",
    "automation_results",
    "automation_result_parts",
    "automation_result_sources",
    "automation_result_reads",
)


def _create_automations() -> None:
    op.create_table(
        "automations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("recipe_key", sa.String(length=40), nullable=False),
        sa.Column("recipe_version", sa.Integer(), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("trigger_type", sa.String(length=16), nullable=False),
        sa.Column("schedule", sa.JSON(), nullable=False),
        sa.Column("cron", sa.String(length=100), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("pause_reason", sa.String(length=64), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_news_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_outcome_code", sa.String(length=40), nullable=True),
        sa.Column("last_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("memory", sa.JSON(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("email_enabled", sa.Boolean(), nullable=False),
        sa.Column("notify_when_empty", sa.Boolean(), nullable=False),
        sa.Column("answer_language", sa.String(length=24), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("max_cost_usd", sa.Float(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=80), nullable=True),
        sa.Column("request_hash", sa.String(length=64), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "(status = 'paused') = (pause_reason IS NOT NULL)",
            name=op.f("ck_automations_paused_has_reason"),
        ),
        sa.CheckConstraint(
            "status = 'active' OR next_run_at IS NULL",
            name=op.f("ck_automations_only_active_is_due"),
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'active', 'paused')", name=op.f("ck_automations_status_allowed")
        ),
        sa.CheckConstraint(
            "trigger_type IN ('schedule', 'event', 'manual')",
            name=op.f("ck_automations_trigger_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automations_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_automations_owner_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automations")),
        sa.UniqueConstraint(
            "organization_id", "owner_id", "idempotency_key", name="uq_automations_idempotency"
        ),
    )
    op.create_index(
        "idx_automations_due",
        "automations",
        ["next_run_at"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "idx_automations_org_owner",
        "automations",
        ["organization_id", "owner_id", "status"],
        unique=False,
    )
    op.create_index("idx_automations_owner", "automations", ["owner_id"], unique=False)
    op.create_table(
        "automation_runs",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("automation_id", sa.Uuid(), nullable=False),
        sa.Column("tick_key", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("outcome_code", sa.String(length=40), nullable=True),
        sa.Column("planned_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settings_snapshot", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("recipe_version", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column("documents_checked", sa.Integer(), nullable=False),
        sa.Column("documents_changed", sa.Integer(), nullable=False),
        sa.Column("model_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("cost_reserved_usd", sa.Float(), nullable=False),
        sa.Column("step_log", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('schedule', 'event', 'manual', 'preview')",
            name=op.f("ck_automation_runs_kind_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'finished', 'skipped', 'failed', 'cancelled')",
            name=op.f("ck_automation_runs_status_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["automation_id"],
            ["automations.id"],
            name=op.f("fk_automation_runs_automation_id_automations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_runs_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_runs")),
        sa.UniqueConstraint("automation_id", "tick_key", name="uq_automation_runs_tick"),
    )
    op.create_index(
        "idx_automation_runs_automation",
        "automation_runs",
        ["automation_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_automation_runs_live",
        "automation_runs",
        ["status", "lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
        sqlite_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "idx_automation_runs_org_created",
        "automation_runs",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_automation_runs_org_status",
        "automation_runs",
        ["organization_id", "status"],
        unique=False,
    )
    op.create_table(
        "automation_seen_documents",
        sa.Column("automation_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("marker", sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(
            ["automation_id"],
            ["automations.id"],
            name=op.f("fk_automation_seen_documents_automation_id_automations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_automation_seen_documents_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_seen_documents_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "automation_id", "document_id", name=op.f("pk_automation_seen_documents")
        ),
    )
    op.create_index(
        "idx_automation_seen_documents_document",
        "automation_seen_documents",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "idx_automation_seen_documents_org",
        "automation_seen_documents",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "automation_org_settings",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("monthly_budget_usd", sa.Float(), nullable=True),
        sa.Column("email_allowed", sa.Boolean(), nullable=False),
        sa.Column("budget_month", sa.String(length=7), nullable=True),
        sa.Column("budget_used_usd", sa.Float(), nullable=False),
        sa.Column("budget_warned", sa.String(length=16), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "monthly_budget_usd IS NULL OR monthly_budget_usd >= 0",
            name=op.f("ck_automation_org_settings_budget_not_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_org_settings_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_org_settings")),
        sa.UniqueConstraint("organization_id", name="uq_automation_org_settings_org"),
    )


def _create_results() -> None:
    op.create_table(
        "automation_results",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("automation_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("summary_counts", sa.JSON(), nullable=False),
        sa.Column("late", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('news', 'nothing_new', 'preview')",
            name=op.f("ck_automation_results_kind_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["automation_id"],
            ["automations.id"],
            name=op.f("fk_automation_results_automation_id_automations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_results_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_automation_results_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["automation_runs.id"],
            name=op.f("fk_automation_results_run_id_automation_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_results")),
        sa.UniqueConstraint("run_id", name="uq_automation_results_run"),
    )
    op.create_index(
        "idx_automation_results_automation",
        "automation_results",
        ["automation_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_automation_results_expires", "automation_results", ["expires_at"], unique=False
    )
    op.create_index(
        "idx_automation_results_inbox",
        "automation_results",
        ["organization_id", "owner_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "idx_automation_results_owner", "automation_results", ["owner_id"], unique=False
    )
    op.create_table(
        "automation_result_parts",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=16), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("source_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "type IN ('text', 'list', 'table', 'pairs', 'figures')",
            name=op.f("ck_automation_result_parts_type_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_result_parts_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["result_id"],
            ["automation_results.id"],
            name=op.f("fk_automation_result_parts_result_id_automation_results"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_result_parts")),
        sa.UniqueConstraint("result_id", "position", name="uq_automation_result_parts_position"),
    )
    op.create_index(
        "idx_automation_result_parts_org",
        "automation_result_parts",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "automation_result_sources",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("part_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("cited", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_automation_result_sources_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_result_sources_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["part_id"],
            ["automation_result_parts.id"],
            name=op.f("fk_automation_result_sources_part_id_automation_result_parts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_result_sources")),
        sa.UniqueConstraint("part_id", "document_id", name="uq_automation_result_sources_document"),
    )
    op.create_index(
        "idx_automation_result_sources_document",
        "automation_result_sources",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "idx_automation_result_sources_org",
        "automation_result_sources",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "automation_result_reads",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rating", sa.String(length=16), nullable=True),
        sa.Column("rating_reason", sa.String(length=32), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "rating IS NULL OR rating IN ('useful', 'not_useful')",
            name=op.f("ck_automation_result_reads_rating_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("fk_automation_result_reads_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["result_id"],
            ["automation_results.id"],
            name=op.f("fk_automation_result_reads_result_id_automation_results"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_automation_result_reads_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_automation_result_reads")),
        sa.UniqueConstraint("result_id", "user_id", name="uq_automation_result_reads_user"),
    )
    op.create_index(
        "idx_automation_result_reads_org",
        "automation_result_reads",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "idx_automation_result_reads_user", "automation_result_reads", ["user_id"], unique=False
    )


def upgrade() -> None:
    postgresql = op.get_bind().dialect.name == "postgresql"
    if postgresql:
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_automations()
    _create_results()
    if postgresql:
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
