"""Evaluation question rules: sources, behavior, facts, weight, split (1.8.0, R18-04)

Revision ID: 20261216_0003
Revises: 20261216_0002
Create Date: 2026-12-16 00:00:03.000000

Adds to ``evaluation_questions`` (all nullable, no table rewrite):

- ``expected_sources`` (JSON list of document, page and optional chunk references),
- ``expected_behavior`` (``answer``, ``refuse`` or ``clarify``; CHECK),
- ``required_facts`` and ``forbidden_content`` (JSON lists of short strings),
- ``weight`` (CHECK: positive when set),
- ``split`` (``dev`` or ``test``; CHECK).

Backfill: a question with ``expected_document_id`` gets ``expected_sources`` with one entry
(the same document and page), so the document id survives the ``ON DELETE SET NULL`` of the
foreign key (reference health, run item outcome ``reference_missing``). The DDL commits
first; on PostgreSQL the backfill then runs set-based in committed batches (autocommit), and
it only touches rows whose ``expected_sources`` is NULL, so a rerun is safe.

Data-safety notes:
- Additive and nullable; a NULL field means the legacy behavior (no expected behavior: an
  empty expected answer means the question should be refused; no split: ``test``; no weight:
  1.0). The statements are quick on this small table.
- Dataset version snapshots are JSON and need no migration; versions published before this
  revision hold no questions and fall back to the live questions when a run pins them.

Rollback:
- ``downgrade`` drops the checks and the columns. The new fields are lost; the legacy single
  document and page columns are untouched, so nothing a previous release reads is lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261216_0003"
down_revision: str | None = "20261216_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "evaluation_questions"
BACKFILL_BATCH = 500
COLUMN_NAMES: tuple[str, ...] = (
    "expected_sources",
    "expected_behavior",
    "required_facts",
    "forbidden_content",
    "weight",
    "split",
)
# Full names as the naming convention builds them (ck_<table>_<name>); each is at most 63
# characters, the PostgreSQL identifier limit.
CHECKS: tuple[tuple[str, str], ...] = (
    (
        "ck_evaluation_questions_expected_behavior_allowed",
        "expected_behavior IS NULL OR expected_behavior IN ('answer', 'refuse', 'clarify')",
    ),
    ("ck_evaluation_questions_split_allowed", "split IS NULL OR split IN ('dev', 'test')"),
    ("ck_evaluation_questions_weight_positive", "weight IS NULL OR weight > 0"),
)


def _columns() -> list[sa.Column]:
    return [
        sa.Column("expected_sources", sa.JSON(), nullable=True),
        sa.Column("expected_behavior", sa.String(16), nullable=True),
        sa.Column("required_facts", sa.JSON(), nullable=True),
        sa.Column("forbidden_content", sa.JSON(), nullable=True),
        sa.Column("weight", sa.Float(), nullable=True),
        sa.Column("split", sa.String(8), nullable=True),
    ]


def _backfill_sources() -> None:
    bind = op.get_bind()
    questions = sa.table(
        TABLE,
        sa.column("id", sa.Uuid(as_uuid=True)),
        sa.column("expected_document_id", sa.Uuid(as_uuid=True)),
        sa.column("expected_page_number", sa.Integer()),
        sa.column("expected_sources", sa.JSON()),
    )
    while True:
        rows = bind.execute(
            sa.select(
                questions.c.id, questions.c.expected_document_id, questions.c.expected_page_number
            )
            .where(
                questions.c.expected_document_id.is_not(None),
                questions.c.expected_sources.is_(None),
            )
            .limit(BACKFILL_BATCH)
        ).all()
        if not rows:
            return
        for row in rows:
            entry = {
                "document_id": str(row.expected_document_id),
                "page_number": row.expected_page_number,
                "chunk_id": None,
                "document_version_id": None,
            }
            bind.execute(
                sa.update(questions)
                .where(questions.c.id == row.id)
                .values(expected_sources=[entry])
            )


_BACKFILL_PG = sa.text(
    """
    UPDATE evaluation_questions SET expected_sources = json_build_array(
        json_build_object(
            'document_id', expected_document_id::text,
            'page_number', expected_page_number,
            'chunk_id', NULL,
            'document_version_id', NULL
        )
    )
    WHERE id IN (
        SELECT id FROM evaluation_questions
        WHERE expected_document_id IS NOT NULL AND expected_sources IS NULL
        LIMIT :batch
    )
    """
)


def _backfill_postgresql() -> None:
    """Set-based and committed per batch (autocommit): no long transaction, no held lock."""
    bind = op.get_bind()
    while bind.execute(_BACKFILL_PG, {"batch": BACKFILL_BATCH}).rowcount:
        pass


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        # The DDL is metadata-only (nullable columns); a short lock timeout keeps it from
        # queueing behind a long query and blocking the table.
        op.execute("SET LOCAL lock_timeout = '5s'")
    with op.batch_alter_table(TABLE) as batch:
        for column in _columns():
            batch.add_column(column)
        for name, condition in CHECKS:
            batch.create_check_constraint(op.f(name), condition)
    if not _is_postgresql():
        _backfill_sources()
        return
    # The DDL transaction commits first; the backfill then runs in committed batches.
    with op.get_context().autocommit_block():
        _backfill_postgresql()


def downgrade() -> None:
    with op.batch_alter_table(TABLE) as batch:
        for name, _condition in CHECKS:
            batch.drop_constraint(op.f(name), type_="check")
        for name in reversed(COLUMN_NAMES):
            batch.drop_column(name)
