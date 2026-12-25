"""AI activity events, engine state and retention settings (1.9.0, R19-02)

Revision ID: 20261220_0002
Revises: 20261220_0001
Create Date: 2026-12-20 00:00:02.000000

Adds three empty tables:

- ``ai_activity_events``: content-free record of assistant and agent actions. On PostgreSQL it
  is range-partitioned by ``occurred_at``: a default partition, this month, and the next two.
- ``ai_security_engine_state``: per-organization sequence, cursor, and dispatch lease.
- ``org_ai_security_settings``: per-organization retention.

And, on PostgreSQL, two functions owned by the schema owner (``SECURITY DEFINER`` with a fixed
``search_path``), because the roles that run the daily maintenance own no table (R04-08):

- ``ai_activity_ensure_partition(date)``: creates one monthly partition with the strict
  tenant policy, after moving rows of that month out of the default partition;
- ``ai_activity_drop_partition(timestamptz)``: drops the oldest monthly partition that ended
  before the cutoff, one per call, so each drop is its own short transaction.

They take no identifier from the caller, only touch partitions of ``ai_activity_events``, and
``EXECUTE`` is revoked from ``PUBLIC`` and granted to ``rudix_maintenance`` when that role
exists (``deploy/sql/provision_roles.sql`` grants it when the role is created later).

``ai_activity_events.organization_id`` has no foreign key on purpose: attaching, detaching, and
dropping a partition would lock ``organizations`` through it and block every query there. The
daily retention deletes the events of organizations that no longer exist.

Data-safety notes:
- Additive: new empty tables and functions; no existing table or row changes. The foreign keys
  take a brief lock on ``organizations`` and ``users``, bounded by ``lock_timeout = '5s'``.
- Every partition carries the strict tenant policy itself, so reading a partition by name
  is filtered like reading the parent.

Rollback:
- ``downgrade`` drops the functions and tables with every stored event. Nothing else reads them.
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261220_0002"
down_revision: str | None = "20261220_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "ai_activity_events",
    "ai_security_engine_state",
    "org_ai_security_settings",
)
MONTHS_AHEAD = 2

_UUID = sa.Uuid(as_uuid=True)
_TIME = sa.DateTime(timezone=True)

# The policy text is the same as on the parent (``build_strict_policy_sql``).
_POLICY_SQL = "\n".join(
    f"    EXECUTE format({part!r}, v_name);"
    for part in (
        "ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON public.%I",
    )
)
_CREATE_POLICY = build_strict_policy_sql("ai_activity_events")[2]
_CREATE_POLICY_HEAD, _CREATE_POLICY_BODY = _CREATE_POLICY.split(" ON ai_activity_events ", 1)

ENSURE_FUNCTION = f"""
CREATE OR REPLACE FUNCTION public.ai_activity_ensure_partition(p_month date)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $fn$
DECLARE
    v_start date := pg_catalog.date_trunc('month', p_month::timestamp)::date;
    v_from timestamptz := v_start::timestamp AT TIME ZONE 'UTC';
    v_to timestamptz := (v_start + interval '1 month') AT TIME ZONE 'UTC';
    v_name text := 'ai_activity_events_p' || pg_catalog.to_char(v_start, 'YYYYMM');
BEGIN
    IF pg_catalog.to_regclass('public.' || v_name) IS NOT NULL THEN
        RETURN false;
    END IF;
    PERFORM pg_catalog.set_config('lock_timeout', '2s', true);
    LOCK TABLE public.ai_activity_events_default IN ACCESS EXCLUSIVE MODE;
    EXECUTE pg_catalog.format(
        'CREATE TABLE public.%I (LIKE public.ai_activity_events INCLUDING ALL)', v_name);
    EXECUTE pg_catalog.format(
        'WITH moved AS (DELETE FROM public.ai_activity_events_default '
        'WHERE occurred_at >= %L AND occurred_at < %L RETURNING *) '
        'INSERT INTO public.%I SELECT * FROM moved', v_from, v_to, v_name);
    EXECUTE pg_catalog.format(
        'ALTER TABLE public.ai_activity_events ATTACH PARTITION public.%I '
        'FOR VALUES FROM (%L) TO (%L)', v_name, v_from, v_to);
{_POLICY_SQL}
    EXECUTE pg_catalog.format($pol${_CREATE_POLICY_HEAD} ON public.%I {_CREATE_POLICY_BODY}$pol$,
        v_name);
    RETURN true;
END
$fn$
"""

DROP_FUNCTION = """
CREATE OR REPLACE FUNCTION public.ai_activity_drop_partition(p_cutoff timestamptz)
RETURNS text LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $fn$
DECLARE
    v_name text;
BEGIN
    SELECT child.relname INTO v_name FROM pg_catalog.pg_inherits i
    JOIN pg_catalog.pg_class child ON child.oid = i.inhrelid
    WHERE i.inhparent = 'public.ai_activity_events'::regclass
      AND child.relname ~ '^ai_activity_events_p[0-9]{6}$'
      AND (pg_catalog.to_date(pg_catalog.right(child.relname, 6), 'YYYYMM')
           + interval '1 month') AT TIME ZONE 'UTC' <= p_cutoff
    ORDER BY child.relname LIMIT 1;
    IF v_name IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM pg_catalog.set_config('lock_timeout', '2s', true);
    EXECUTE pg_catalog.format(
        'ALTER TABLE public.ai_activity_events DETACH PARTITION public.%I', v_name);
    EXECUTE pg_catalog.format('DROP TABLE public.%I', v_name);
    RETURN v_name;
END
$fn$
"""

GRANTS = """
DO $$ BEGIN
    REVOKE ALL ON FUNCTION public.ai_activity_ensure_partition(date) FROM PUBLIC;
    REVOKE ALL ON FUNCTION public.ai_activity_drop_partition(timestamptz) FROM PUBLIC;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rudix_maintenance') THEN
        GRANT EXECUTE ON FUNCTION public.ai_activity_ensure_partition(date) TO rudix_maintenance;
        GRANT EXECUTE ON FUNCTION public.ai_activity_drop_partition(timestamptz)
            TO rudix_maintenance;
    END IF;
END $$
"""


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _organization(*, primary_key: bool = False) -> sa.Column:
    return sa.Column(
        "organization_id",
        _UUID,
        sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=primary_key,
        nullable=False,
    )


def _now(name: str) -> sa.Column:
    return sa.Column(name, _TIME, server_default=sa.func.now(), nullable=False)


def _create_events() -> None:
    op.create_table(
        "ai_activity_events",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("occurred_at", _TIME, primary_key=True),
        # No foreign key, see the notes above.
        sa.Column("organization_id", _UUID, nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("surface", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("actor_user_id", _UUID, nullable=True),
        sa.Column("agent_id", _UUID, nullable=True),
        sa.Column("agent_run_id", _UUID, nullable=True),
        sa.Column("chat_session_id", _UUID, nullable=True),
        sa.Column("chat_message_id", _UUID, nullable=True),
        sa.Column("tool_name", sa.String(120), nullable=True),
        sa.Column("destination_type", sa.String(32), nullable=True),
        sa.Column("destination_id", sa.String(255), nullable=True),
        sa.Column("destination_scope_label_id", _UUID, nullable=True),
        sa.Column("audience_kind", sa.String(16), nullable=True),
        sa.Column("audience_size", sa.Integer(), nullable=True),
        sa.Column("document_ids", sa.JSON(), nullable=False),
        sa.Column("document_count", sa.Integer(), nullable=False),
        sa.Column("collection_ids", sa.JSON(), nullable=False),
        sa.Column("scope_label_ids", sa.JSON(), nullable=False),
        sa.Column("sensitive_finding_count", sa.Integer(), nullable=False),
        sa.Column("restricted_topic_ids", sa.JSON(), nullable=False),
        _now("created_at"),
        sa.UniqueConstraint(
            "organization_id",
            "idempotency_key",
            "occurred_at",
            name="uq_ai_activity_events_idempotency",
        ),
        sa.UniqueConstraint(
            "organization_id", "sequence", "occurred_at", name="uq_ai_activity_events_sequence"
        ),
        sa.CheckConstraint("surface IN ('web', 'api', 'bot', 'mcp')", name="surface_allowed"),
        sa.CheckConstraint(
            "kind IN ('prompt', 'retrieve', 'generate', 'tool_read', 'tool_write', "
            "'tool_delete', 'send', 'share')",
            name="kind_allowed",
        ),
        sa.CheckConstraint("outcome IN ('succeeded', 'failed', 'denied')", name="outcome_allowed"),
        sa.CheckConstraint(
            "destination_type IS NULL OR destination_type IN ('bot_channel', 'answer_share', "
            "'chat_share', 'agent_trace_share', 'webhook', 'mcp_server')",
            name="destination_allowed",
        ),
        sa.CheckConstraint(
            "audience_kind IS NULL OR audience_kind IN ('users', 'organization', 'channel', "
            "'external', 'public')",
            name="audience_allowed",
        ),
        sa.CheckConstraint("document_count >= 0", name="document_count_not_negative"),
        sa.Index("idx_ai_activity_events_org_time", "organization_id", "occurred_at"),
        sa.Index(
            "idx_ai_activity_events_session", "organization_id", "chat_session_id", "occurred_at"
        ),
        sa.Index("idx_ai_activity_events_run", "organization_id", "agent_run_id", "occurred_at"),
        sa.Index("idx_ai_activity_events_actor", "organization_id", "actor_user_id", "occurred_at"),
        postgresql_partition_by="RANGE (occurred_at)",
    )


def _create_state_and_settings() -> None:
    op.create_table(
        "ai_security_engine_state",
        _organization(primary_key=True),
        sa.Column("last_sequence", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("processed_sequence", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("dispatched_at", _TIME, nullable=True),
        sa.Column("purged_at", _TIME, nullable=True),
        _now("updated_at"),
        sa.CheckConstraint("processed_sequence <= last_sequence", name="cursor_not_ahead"),
    )
    op.create_table(
        "org_ai_security_settings",
        sa.Column("id", _UUID, primary_key=True),
        _organization(),
        sa.Column("event_retention_days", sa.Integer(), nullable=True),
        sa.Column("issue_retention_days", sa.Integer(), nullable=True),
        sa.Column(
            "updated_by_id", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        _now("created_at"),
        _now("updated_at"),
        sa.UniqueConstraint("organization_id", name="uq_org_ai_security_settings_org"),
        sa.CheckConstraint(
            "event_retention_days IS NULL OR event_retention_days BETWEEN 7 AND 730",
            name="event_retention_range",
        ),
        sa.CheckConstraint(
            "issue_retention_days IS NULL OR issue_retention_days BETWEEN 30 AND 3650",
            name="issue_retention_range",
        ),
        sa.Index("idx_org_ai_security_settings_updated_by", "updated_by_id"),
    )


def _create_partitions() -> None:
    op.execute("CREATE TABLE ai_activity_events_default PARTITION OF ai_activity_events DEFAULT")
    for statement in build_strict_policy_sql("ai_activity_events_default"):
        op.execute(sa.text(statement))
    today = datetime.now(UTC).date()
    for offset in range(MONTHS_AHEAD + 1):
        index = today.year * 12 + today.month - 1 + offset
        month = f"{index // 12:04d}-{index % 12 + 1:02d}-01"
        op.execute(sa.text(f"SELECT public.ai_activity_ensure_partition(DATE '{month}')"))


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_events()
    _create_state_and_settings()
    if not _is_postgresql():
        return
    for table in STRICT_TABLES:
        for statement in build_strict_policy_sql(table):
            op.execute(sa.text(statement))
    op.get_bind().exec_driver_sql(ENSURE_FUNCTION)
    op.get_bind().exec_driver_sql(DROP_FUNCTION)
    op.get_bind().exec_driver_sql(GRANTS)
    _create_partitions()


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        op.execute("DROP FUNCTION IF EXISTS public.ai_activity_ensure_partition(date)")
        op.execute("DROP FUNCTION IF EXISTS public.ai_activity_drop_partition(timestamptz)")
    # Dropping the partitioned parent drops its partitions and policies.
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
