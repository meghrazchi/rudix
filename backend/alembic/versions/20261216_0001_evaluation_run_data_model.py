"""Evaluation run data model: run items, counters, fingerprint, organization scope (1.8.0, R18-01)

Revision ID: 20261216_0001
Revises: 20261215_0002
Create Date: 2026-12-16 00:00:01.000000

Adds:

- ``evaluation_runs``: ``organization_id`` (backfilled from the dataset), ``dataset_version_id``,
  ``executor``, ``outcome``, ``summary`` (JSON), counters ``items_total`` / ``items_done`` /
  ``items_errored``, token and cost totals, ``error_code``, ``triggered_by``,
  ``idempotency_key`` (unique per organization), ``config_hash``, ``fingerprint`` (JSON),
  ``heartbeat_at``, ``cancel_requested_at`` and ``parent_run_id``. The status CHECK also
  allows ``cancelling`` and ``cancelled``; existing columns and values stay.
- ``evaluation_run_items``: one row per run, target, question and trial.
- ``evaluation_results``: ``organization_id``, ``run_item_id``, ``target_index``, ``trial``,
  token and cost columns and judge fields. The unique constraint on ``run_item_id`` and the
  index on ``organization_id`` are built by the next revision (``20261216_0002``) because the
  table is large and they need ``CREATE INDEX CONCURRENTLY``.
- The strict tenant policy of ``app.db.rls`` on the three tables.

Data-safety notes:
- Additive. Every new column is nullable or has a constant default (no table rewrite on
  PostgreSQL 11+). The foreign keys and CHECK constraints on the large ``evaluation_results``
  table are added ``NOT VALID`` and then validated, which takes no long lock.
- ``organization_id`` stays nullable on runs and results during this release (the previous
  release still inserts rows without it while it rolls out); the NOT NULL is a later contract
  step. The backfill is batched (``app.domains.evaluations.org_backfill``), touches only rows
  that are still NULL and can be run again at any time. It runs before the policies exist.
- The three tables get their strict policy from a literal list
  (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_8_0``);
  ``deploy/sql/force_rls.sql`` was re-rendered. A run or result written by the previous
  release without ``organization_id`` while a tenant is bound is rejected by the policy until
  the rollout finishes; run the backfill again afterwards.
- Existing runs get ``triggered_by = 'user'`` and zero counters. Old runs keep an empty
  fingerprint (no dataset version is recorded for them).

Rollback:
- ``downgrade`` drops the policies, the run item table and everything added here, and puts the
  old status CHECK back. Run items, counters, fingerprints and the new result columns are lost;
  a run in status ``cancelling`` or ``cancelled`` must be moved to ``failed`` first (the
  downgrade does that). Scores in ``evaluation_results`` and ``config.metrics_summary`` stay.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql
from app.domains.evaluations.org_backfill import backfill_organization_ids

revision: str = "20261216_0001"
down_revision: str | None = "20261215_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("evaluation_runs", "evaluation_run_items", "evaluation_results")
RUNS = "evaluation_runs"
ITEMS = "evaluation_run_items"
RESULTS = "evaluation_results"

OLD_STATUS_CHECK = "ck_evaluation_runs_evaluation_runs_status_allowed"
OLD_STATUS_CONDITION = "status IN ('queued', 'running', 'completed', 'failed')"
NEW_STATUS_CONDITION = (
    "status IN ('queued', 'running', 'completed', 'failed', 'cancelling', 'cancelled')"
)
RUN_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "ck_evaluation_runs_evaluation_runs_outcome_allowed",
        "outcome IS NULL OR outcome IN ('passed', 'completed_with_errors', 'failed', "
        "'cancelled', 'budget_exceeded')",
    ),
    (
        "ck_evaluation_runs_evaluation_runs_triggered_by_allowed",
        "triggered_by IN ('user', 'service_account', 'schedule', 'ci')",
    ),
    (
        "ck_evaluation_runs_evaluation_runs_counters_non_negative",
        "items_total >= 0 AND items_done >= 0 AND items_errored >= 0",
    ),
)
RUN_FKS: tuple[tuple[str, str, str, str], ...] = (
    (
        "fk_evaluation_runs_organization_id_organizations",
        "organization_id",
        "organizations",
        "CASCADE",
    ),
    (
        "fk_evaluation_runs_dataset_version_id_evaluation_dataset_versions",
        "dataset_version_id",
        "evaluation_dataset_versions",
        "SET NULL",
    ),
    (
        "fk_evaluation_runs_parent_run_id_evaluation_runs",
        "parent_run_id",
        "evaluation_runs",
        "SET NULL",
    ),
)
RUN_COLUMN_NAMES: tuple[str, ...] = (
    "organization_id",
    "dataset_version_id",
    "executor",
    "outcome",
    "summary",
    "items_total",
    "items_done",
    "items_errored",
    "total_input_tokens",
    "total_output_tokens",
    "total_cost_usd",
    "error_code",
    "triggered_by",
    "idempotency_key",
    "config_hash",
    "fingerprint",
    "heartbeat_at",
    "cancel_requested_at",
    "parent_run_id",
)
RUN_INDEXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("idx_eval_runs_org", ("organization_id", "created_at")),
    ("idx_evaluation_runs_dataset_version", ("dataset_version_id",)),
    ("idx_evaluation_runs_parent", ("parent_run_id",)),
)
RUN_UNIQUE = "uq_evaluation_runs_org_idempotency_key"
RESULT_FKS: tuple[tuple[str, str, str, str], ...] = (
    (
        "fk_evaluation_results_organization_id_organizations",
        "organization_id",
        "organizations",
        "CASCADE",
    ),
    (
        "fk_evaluation_results_run_item_id_evaluation_run_items",
        "run_item_id",
        "evaluation_run_items",
        "SET NULL",
    ),
)
RESULT_COLUMN_NAMES: tuple[str, ...] = (
    "organization_id",
    "run_item_id",
    "target_index",
    "trial",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "judge_model",
    "judge_prompt_version",
    "judge_error_code",
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _uuid() -> sa.Uuid:
    return sa.Uuid(as_uuid=True)


def _run_columns() -> list[sa.Column]:
    zero = sa.text("0")
    return [
        sa.Column("organization_id", _uuid(), nullable=True),
        sa.Column("dataset_version_id", _uuid(), nullable=True),
        sa.Column("executor", sa.String(64), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=True),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("items_total", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("items_done", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("items_errored", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("total_input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("total_cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("triggered_by", sa.String(32), nullable=False, server_default=sa.text("'user'")),
        sa.Column("idempotency_key", sa.String(128), nullable=True),
        sa.Column("config_hash", sa.String(64), nullable=True),
        sa.Column("fingerprint", sa.JSON(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parent_run_id", _uuid(), nullable=True),
    ]


def _result_columns() -> list[sa.Column]:
    zero = sa.text("0")
    return [
        sa.Column("organization_id", _uuid(), nullable=True),
        sa.Column("run_item_id", _uuid(), nullable=True),
        sa.Column("target_index", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("trial", sa.Integer(), nullable=False, server_default=zero),
        sa.Column("input_tokens", sa.BigInteger(), nullable=True),
        sa.Column("output_tokens", sa.BigInteger(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("judge_model", sa.String(128), nullable=True),
        sa.Column("judge_prompt_version", sa.String(64), nullable=True),
        sa.Column("judge_error_code", sa.String(64), nullable=True),
    ]


def _create_items_table() -> None:
    op.create_table(
        ITEMS,
        sa.Column("id", _uuid(), primary_key=True),
        sa.Column(
            "organization_id",
            _uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evaluation_run_id",
            _uuid(),
            sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evaluation_question_id",
            _uuid(),
            sa.ForeignKey("evaluation_questions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_index", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("trial", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("question_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "evaluation_run_id",
            "target_index",
            "evaluation_question_id",
            "trial",
            name="uq_evaluation_run_items_slot",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'scored', 'errored', 'skipped')",
            name="evaluation_run_items_status_allowed",
        ),
        sa.CheckConstraint(
            "target_index >= 0 AND trial >= 0 AND attempt >= 0",
            name="evaluation_run_items_counters_non_negative",
        ),
    )
    op.create_index("idx_evaluation_run_items_run_status", ITEMS, ["evaluation_run_id", "status"])
    op.create_index("idx_evaluation_run_items_org", ITEMS, ["organization_id"])
    op.create_index("idx_evaluation_run_items_question", ITEMS, ["evaluation_question_id"])


def _add_fk_not_valid(table: str, name: str, column: str, target: str, on_delete: str) -> None:
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY ({column}) "
        f"REFERENCES {target} (id) ON DELETE {on_delete} NOT VALID"
    )
    op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {name}")


def _upgrade_postgresql() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for column in _run_columns():
        op.add_column(RUNS, column)
    op.drop_constraint(op.f(OLD_STATUS_CHECK), RUNS, type_="check")
    checks = ((OLD_STATUS_CHECK, NEW_STATUS_CONDITION), *RUN_CHECKS)
    for name, condition in checks:
        op.execute(f"ALTER TABLE {RUNS} ADD CONSTRAINT {name} CHECK ({condition}) NOT VALID")
        op.execute(f"ALTER TABLE {RUNS} VALIDATE CONSTRAINT {name}")
    for name, column, target, on_delete in RUN_FKS:
        _add_fk_not_valid(RUNS, name, column, target, on_delete)
    for name, columns in RUN_INDEXES:
        op.create_index(name, RUNS, list(columns))
    op.create_unique_constraint(op.f(RUN_UNIQUE), RUNS, ["organization_id", "idempotency_key"])
    _create_items_table()
    for column in _result_columns():
        op.add_column(RESULTS, column)
    for name, column, target, on_delete in RESULT_FKS:
        _add_fk_not_valid(RESULTS, name, column, target, on_delete)


def _upgrade_batch() -> None:
    with op.batch_alter_table(RUNS) as batch:
        for column in _run_columns():
            batch.add_column(column)
        batch.drop_constraint(op.f(OLD_STATUS_CHECK), type_="check")
        for name, condition in ((OLD_STATUS_CHECK, NEW_STATUS_CONDITION), *RUN_CHECKS):
            batch.create_check_constraint(op.f(name), condition)
        for name, column, target, on_delete in RUN_FKS:
            batch.create_foreign_key(op.f(name), target, [column], ["id"], ondelete=on_delete)
        for name, columns in RUN_INDEXES:
            batch.create_index(name, list(columns))
        batch.create_unique_constraint(op.f(RUN_UNIQUE), ["organization_id", "idempotency_key"])
    _create_items_table()
    with op.batch_alter_table(RESULTS) as batch:
        for column in _result_columns():
            batch.add_column(column)
        for name, column, target, on_delete in RESULT_FKS:
            batch.create_foreign_key(op.f(name), target, [column], ["id"], ondelete=on_delete)


def upgrade() -> None:
    if _is_postgresql():
        _upgrade_postgresql()
    else:
        _upgrade_batch()
    # Batched and repeatable: only rows that are still NULL are touched.
    backfill_organization_ids(op.get_bind())
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def _downgrade_postgresql() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in STRICT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    for name, _column, _target, _on_delete in RESULT_FKS:
        op.drop_constraint(name, RESULTS, type_="foreignkey")
    for name in reversed(RESULT_COLUMN_NAMES):
        op.drop_column(RESULTS, name)
    op.drop_table(ITEMS)
    op.drop_constraint(op.f(RUN_UNIQUE), RUNS, type_="unique")
    for name, _columns in RUN_INDEXES:
        op.drop_index(name, table_name=RUNS)
    for name, _column, _target, _on_delete in RUN_FKS:
        op.drop_constraint(name, RUNS, type_="foreignkey")
    for name, _condition in RUN_CHECKS:
        op.drop_constraint(op.f(name), RUNS, type_="check")
    op.drop_constraint(op.f(OLD_STATUS_CHECK), RUNS, type_="check")
    for name in reversed(RUN_COLUMN_NAMES):
        op.drop_column(RUNS, name)
    op.execute(
        f"ALTER TABLE {RUNS} ADD CONSTRAINT {OLD_STATUS_CHECK} "
        f"CHECK ({OLD_STATUS_CONDITION}) NOT VALID"
    )
    op.execute(f"ALTER TABLE {RUNS} VALIDATE CONSTRAINT {OLD_STATUS_CHECK}")


def _downgrade_batch() -> None:
    with op.batch_alter_table(RESULTS) as batch:
        for name, _column, _target, _on_delete in RESULT_FKS:
            batch.drop_constraint(name, type_="foreignkey")
        for name in reversed(RESULT_COLUMN_NAMES):
            batch.drop_column(name)
    op.drop_table(ITEMS)
    with op.batch_alter_table(RUNS) as batch:
        batch.drop_constraint(op.f(RUN_UNIQUE), type_="unique")
        for name, _columns in RUN_INDEXES:
            batch.drop_index(name)
        for name, _column, _target, _on_delete in RUN_FKS:
            batch.drop_constraint(name, type_="foreignkey")
        for name, _condition in RUN_CHECKS:
            batch.drop_constraint(op.f(name), type_="check")
        batch.drop_constraint(op.f(OLD_STATUS_CHECK), type_="check")
        for name in reversed(RUN_COLUMN_NAMES):
            batch.drop_column(name)
        batch.create_check_constraint(op.f(OLD_STATUS_CHECK), OLD_STATUS_CONDITION)


def downgrade() -> None:
    # The old CHECK does not know the new statuses.
    op.execute(f"UPDATE {RUNS} SET status = 'failed' WHERE status IN ('cancelling', 'cancelled')")
    if _is_postgresql():
        _downgrade_postgresql()
    else:
        _downgrade_batch()
