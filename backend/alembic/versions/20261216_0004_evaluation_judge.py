"""Evaluation judge: cache, calibration set, calibrations, item reviews (1.8.0, R18-06)

Revision ID: 20261216_0004
Revises: 20261216_0003
Create Date: 2026-12-16 00:00:04.000000

Adds four new, empty tables:

- ``evaluation_judge_cache``: a judged metric keyed by a digest of rubric version, judge model,
  question, answer and context, per organization. Derived data; old rows are pruned by the
  retention setting ``EVALUATION_JUDGE_CACHE_RETENTION_DAYS``.
- ``evaluation_calibration_examples``: the labelled calibration set of an organization.
- ``evaluation_judge_calibrations``: agreement of a judge configuration with that set.
- ``evaluation_item_reviews``: a reviewer's override of one metric of one run item, stored
  beside the judge score.

Data-safety notes:
- Additive: new tables only, nothing existing is touched, so there is no lock on large tables.
  Statements run after ``SET LOCAL lock_timeout = '5s'``.
- All four tables get the strict tenant policy of ``app.db.rls`` from a literal list
  (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_8_0_JUDGE``);
  ``deploy/sql/force_rls.sql`` was re-rendered.

Rollback:
- ``downgrade`` drops the policies and the tables. Cached verdicts are recomputed by the next
  judged run; calibration labels, calibration results and item review overrides are lost
  (export them first when they matter).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261216_0004"
down_revision: str | None = "20261216_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "evaluation_judge_cache",
    "evaluation_calibration_examples",
    "evaluation_judge_calibrations",
    "evaluation_item_reviews",
)
_UUID = sa.Uuid(as_uuid=True)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "organization_id",
            _UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
    ]


def _stamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def _create_cache() -> None:
    op.create_table(
        "evaluation_judge_cache",
        *_base_columns(),
        sa.Column("cache_digest", sa.String(64), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("rubric_version", sa.String(32), nullable=False),
        sa.Column("judge_model", sa.String(128), nullable=False),
        sa.Column("verdict", sa.JSON(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint(
            "organization_id", "cache_digest", name="uq_evaluation_judge_cache_key"
        ),
    )
    op.create_index("idx_evaluation_judge_cache_created", "evaluation_judge_cache", ["created_at"])


def _create_examples() -> None:
    op.create_table(
        "evaluation_calibration_examples",
        *_base_columns(),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("expected_answer", sa.Text(), nullable=True),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.Column("human_scores", sa.JSON(), nullable=False),
        sa.Column(
            "created_by_id", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        *_stamps(),
    )
    op.create_index(
        "idx_evaluation_calibration_examples_org",
        "evaluation_calibration_examples",
        ["organization_id"],
    )
    op.create_index(
        "idx_evaluation_calibration_examples_created_by",
        "evaluation_calibration_examples",
        ["created_by_id"],
    )


def _create_calibrations() -> None:
    op.create_table(
        "evaluation_judge_calibrations",
        *_base_columns(),
        sa.Column("config_digest", sa.String(64), nullable=False),
        sa.Column("judge_provider", sa.String(64), nullable=False),
        sa.Column("judge_model", sa.String(128), nullable=False),
        sa.Column("prompt_version", sa.String(64), nullable=False),
        sa.Column("example_count", sa.Integer(), nullable=False),
        sa.Column("agreement", sa.JSON(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        *_stamps(),
        sa.UniqueConstraint(
            "organization_id", "config_digest", name="uq_evaluation_judge_calibrations_config"
        ),
    )


def _create_reviews() -> None:
    op.create_table(
        "evaluation_item_reviews",
        *_base_columns(),
        sa.Column(
            "evaluation_run_id",
            _UUID,
            sa.ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_item_id",
            _UUID,
            sa.ForeignKey("evaluation_run_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("judge_score", sa.Float(), nullable=True),
        sa.Column("override_score", sa.Float(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column(
            "reviewer_id", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        *_stamps(),
        sa.UniqueConstraint("run_item_id", "metric", name="uq_evaluation_item_reviews_item_metric"),
        sa.CheckConstraint(
            "override_score >= 0 AND override_score <= 1",
            name="evaluation_item_reviews_score_range",
        ),
    )
    op.create_index(
        "idx_evaluation_item_reviews_run", "evaluation_item_reviews", ["evaluation_run_id"]
    )
    op.create_index(
        "idx_evaluation_item_reviews_org", "evaluation_item_reviews", ["organization_id"]
    )
    op.create_index(
        "idx_evaluation_item_reviews_reviewer", "evaluation_item_reviews", ["reviewer_id"]
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_cache()
    _create_examples()
    _create_calibrations()
    _create_reviews()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    op.drop_table("evaluation_item_reviews")
    op.drop_table("evaluation_judge_calibrations")
    op.drop_index(
        "idx_evaluation_calibration_examples_created_by",
        table_name="evaluation_calibration_examples",
    )
    op.drop_index(
        "idx_evaluation_calibration_examples_org", table_name="evaluation_calibration_examples"
    )
    op.drop_table("evaluation_calibration_examples")
    op.drop_index("idx_evaluation_judge_cache_created", table_name="evaluation_judge_cache")
    op.drop_table("evaluation_judge_cache")
