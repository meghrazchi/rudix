"""SSO session organisation: the MFA exemption follows the SSO organisation only (1.0.0, B1)

Revision ID: 20261130_0001
Revises: 20261129_0003
Create Date: 2026-11-30 00:00:00.000000

Adds ``auth_refresh_sessions.sso_organization_id`` (UUID, nullable): the organisation whose SSO
configuration opened the session. An SSO session satisfies an organisation's MFA requirement
only in that organisation; in 0.9.0 any ``auth_method = 'sso'`` session was exempt in every
organisation it switched to.

Data step: live SSO sessions (not revoked, not expired) get
``sso_organization_id = organization_id``. Refresh never changes a session's organisation, so
for a live session that is the organisation whose IdP signed the user in; it keeps that
organisation's exemption for sessions opened before the upgrade, and only the exemption in
other organisations ends. Revoked and expired rows are never read again and stay NULL.

Data-safety notes:
- Additive: one nullable column without a default on ``auth_refresh_sessions`` (a large
  table): metadata only in PostgreSQL, no rewrite. The DDL runs after
  ``SET LOCAL lock_timeout = '5s'``; the autocommit steps below use ``lock_timeout = '10s'``.
- The foreign key to ``organizations.id`` (``ON DELETE SET NULL``) is added ``NOT VALID``
  (``foreign-key-validating`` rule): it is enforced on every insert and update and its
  ``ON DELETE`` action applies to every row; validating it inside this transaction would scan
  the table under the ``ACCESS EXCLUSIVE`` lock ``ADD COLUMN`` holds. The backfilled values
  copy ``organization_id``, which already references ``organizations`` (``ON DELETE CASCADE``),
  so every existing value is valid; a later migration may validate it in an autocommit block.
- The data step touches only live SSO session rows (a small subset: sessions expire with the
  refresh token TTL), by the ``auth_method`` and ``expires_at`` predicates. It runs in its own
  autocommit statement after the ``ADD COLUMN`` transaction commits, so the scan never holds
  the table's ``ACCESS EXCLUSIVE`` lock. A row written between the two (or by a 0.9.0
  process later in a rolling deploy) that stays NULL is still exempt only in its own
  organisation: the application falls back to ``organization_id`` for SSO rows without the
  column (``sso_exempts``), which is the value the data step writes.
- ``idx_auth_refresh_sessions_sso_org`` backs the foreign key (``ON DELETE SET NULL`` on an
  organisation delete; the FK index guard). It is built with ``CREATE INDEX CONCURRENTLY``
  in an autocommit block (the ``20261128_0003`` pattern), after the column, constraint, and
  data step; those steps are rerun-safe (``ADD COLUMN IF NOT EXISTS``, the
  constraint only when missing, the update only where the column is NULL), and an INVALID
  index left by a failed build is dropped and rebuilt.

Rollback:
- ``downgrade`` drops the index (concurrently), the constraint, and the column. The
  application then reads the 0.9.0 rule again (any SSO session satisfies MFA in every
  organisation); run it together with the 0.9.0 code only.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261130_0001"
down_revision: str | None = "20261129_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "auth_refresh_sessions"
COLUMN = "sso_organization_id"
FOREIGN_KEY = "fk_auth_refresh_sessions_sso_organization_id_organizations"
INDEX = "idx_auth_refresh_sessions_sso_org"
# Live SSO sessions only: revoked and expired rows are never read again.
_BACKFILL_SQL = (
    f"UPDATE {TABLE} SET {COLUMN} = organization_id WHERE auth_method = 'sso' "
    f"AND {COLUMN} IS NULL AND revoked_at IS NULL AND expires_at > CURRENT_TIMESTAMP"
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


_INDEX_VALID_SQL = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)
_CONSTRAINT_EXISTS_SQL = sa.text(
    "SELECT 1 FROM pg_constraint c "
    "JOIN pg_namespace n ON n.oid = c.connamespace "
    "WHERE c.conname = :name AND n.nspname = current_schema()"
)


def upgrade() -> None:
    if not _is_postgresql():
        op.add_column(TABLE, sa.Column(COLUMN, sa.Uuid(as_uuid=True), nullable=True))
        op.execute(_BACKFILL_SQL)
        op.create_index(INDEX, TABLE, [COLUMN])
        return
    # Rerun-safe: the index build below commits this transaction first, so a failed build
    # leaves the column and constraint in place for the next attempt.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} UUID")
    if op.get_bind().execute(_CONSTRAINT_EXISTS_SQL, {"name": FOREIGN_KEY}).scalar() is None:
        op.create_foreign_key(
            FOREIGN_KEY,
            TABLE,
            "organizations",
            [COLUMN],
            ["id"],
            ondelete="SET NULL",
            postgresql_not_valid=True,
        )
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            # After the ADD COLUMN commit: the scan holds row locks only, not the table's
            # ACCESS EXCLUSIVE lock. Rerun-safe (only rows where the column is still NULL).
            op.execute(_BACKFILL_SQL)
            if op.get_bind().execute(_INDEX_VALID_SQL, {"name": INDEX}).scalar() is False:
                op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')
            op.create_index(
                INDEX, TABLE, [COLUMN], postgresql_concurrently=True, if_not_exists=True
            )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if not _is_postgresql():
        op.drop_index(INDEX, table_name=TABLE)
        op.drop_column(TABLE, COLUMN)
        return
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        try:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')
        finally:
            op.execute("RESET lock_timeout")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {FOREIGN_KEY}")
    op.drop_column(TABLE, COLUMN)
