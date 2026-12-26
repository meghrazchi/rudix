"""Token profile of an organization (token efficiency)

Revision ID: 20261224_0001
Revises: 20261215_0002
Create Date: 2026-12-24 00:00:01.000000

Adds ``org_model_provider_settings.token_profile`` (nullable): ``standard``, ``balanced``, or
``economy``; NULL inherits the deployment's ``TOKEN_PROFILE``.

Data-safety notes:
- Additive and nullable, no default and no rewrite. Existing rows keep NULL, so no
  organization changes behaviour. The table has at most one row per organization, so
  validating the check constraint is immediate; ``lock_timeout`` bounds the wait for locks.

Rollback:
- ``downgrade`` drops the column; the organizations' choices are lost and every organization
  uses the deployment's profile again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261224_0001"
down_revision: str | None = "20261215_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

CHECK = "ck_org_model_provider_settings_token_profile_known"
CONDITION = "token_profile IS NULL OR token_profile IN ('standard', 'balanced', 'economy')"


def upgrade() -> None:
    postgresql = op.get_bind().dialect.name == "postgresql"
    if postgresql:
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "org_model_provider_settings",
        sa.Column("token_profile", sa.String(length=16), nullable=True),
    )
    if postgresql:
        op.execute(
            "ALTER TABLE org_model_provider_settings "
            f"ADD CONSTRAINT {CHECK} CHECK ({CONDITION}) NOT VALID"
        )
        op.execute(f"ALTER TABLE org_model_provider_settings VALIDATE CONSTRAINT {CHECK}")
        return
    with op.batch_alter_table("org_model_provider_settings") as batch:
        batch.create_check_constraint(op.f(CHECK), CONDITION)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
        op.drop_constraint(op.f(CHECK), "org_model_provider_settings", type_="check")
        op.drop_column("org_model_provider_settings", "token_profile")
        return
    with op.batch_alter_table("org_model_provider_settings") as batch:
        batch.drop_constraint(op.f(CHECK), type_="check")
        batch.drop_column("token_profile")
