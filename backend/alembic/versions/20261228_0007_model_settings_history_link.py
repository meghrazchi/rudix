"""Link from the history of AI model settings to the settings

Revision ID: 20261228_0007
Revises: 20261228_0006
Create Date: 2026-12-28 00:00:07.000000

The model of ``org_model_provider_change_log`` has had ``org_model_provider_settings_id`` since
its first version, but no migration created the column. On PostgreSQL every read of the history
and every save of the settings failed.

Data-safety notes:
- Additive: one nullable column. Existing rows, if any, keep it empty.
  ``lock_timeout = '5s'`` bounds the locks.

Rollback:
- ``downgrade`` drops the column with its constraint; saving model settings fails again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261228_0007"
down_revision: str | None = "20261228_0006"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_TABLE = "org_model_provider_change_log"
_COLUMN = "org_model_provider_settings_id"


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    settings = sa.ForeignKey(
        "org_model_provider_settings.id",
        name="fk_org_model_provider_change_log_settings",
        ondelete="SET NULL",
    )
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Uuid(as_uuid=True), settings, nullable=True))


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(_TABLE, _COLUMN)
