"""source_regions on document_chunks: page, character range, and boxes of a chunk

Additive and nullable: existing chunks keep NULL until their document is indexed again. A
nullable column without a default does not rewrite the table.

Revision ID: 20261228_0001
Revises: 20261227_0004
Create Date: 2026-12-28 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261228_0001"
down_revision: str | None = "20261227_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("document_chunks", sa.Column("source_regions", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("document_chunks", "source_regions")
