"""Billing reconcile attempts and the webhook event retention index (1.0.0, B1)

Revision ID: 20261130_0002
Revises: 20261130_0001
Create Date: 2026-11-30 00:00:01.000000

Adds:

- ``billing_subscriptions.reconcile_attempted_at`` (timestamptz, nullable): when the
  reconcile task last tried the subscription. A failed fetch never moves ``last_synced_at``,
  so before 1.0.0 more than one batch (200) of failing subscriptions starved the rest. The
  due query now skips rows attempted within the interval and orders by
  ``coalesce(reconcile_attempted_at, last_synced_at)``.
- ``idx_billing_webhook_events_received`` on ``billing_webhook_events (received_at)``: the
  ``billing.purge_webhook_events`` retention scan (``BILLING_WEBHOOK_EVENT_RETENTION_DAYS``).

Data-safety notes:
- Additive: one nullable column without a default (metadata only, no rewrite) and one index.
  No row changes; NULL means "never attempted", which sorts first as before.
- ``billing_webhook_events`` grows with webhook traffic, so on PostgreSQL the index is built
  with ``CREATE INDEX CONCURRENTLY`` in an autocommit block (the ``20261128_0003`` pattern,
  ``lock_timeout = '10s'``, ``statement_timeout = 0``); a failed build's INVALID index is
  dropped and rebuilt on the next upgrade. The column is added first, in the migration
  transaction, after ``SET LOCAL lock_timeout = '5s'``.

Rollback:
- ``downgrade`` drops the index (concurrently) and the column. The reconcile task then
  reverts to the 0.9.0 ordering by ``last_synced_at`` (run it with the 0.9.0 code only), and
  the purge scan loses its index.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261130_0002"
down_revision: str | None = "20261130_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

INDEX = "idx_billing_webhook_events_received"
EVENTS = "billing_webhook_events"
SUBSCRIPTIONS = "billing_subscriptions"
COLUMN = "reconcile_attempted_at"

_INDEX_VALID_SQL = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgresql():
        op.add_column(SUBSCRIPTIONS, sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True))
        op.create_index(INDEX, EVENTS, ["received_at"])
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(SUBSCRIPTIONS, sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True))
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            if op.get_bind().execute(_INDEX_VALID_SQL, {"name": INDEX}).scalar() is False:
                op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')
            op.create_index(
                INDEX,
                EVENTS,
                ["received_at"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if not _is_postgresql():
        op.drop_index(INDEX, table_name=EVENTS)
        op.drop_column(SUBSCRIPTIONS, COLUMN)
        return
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        try:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')
        finally:
            op.execute("RESET lock_timeout")
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(SUBSCRIPTIONS, COLUMN)
