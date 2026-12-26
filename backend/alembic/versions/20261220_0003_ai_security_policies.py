"""AI Protect detection policies, issues, and their evidence links (1.9.0, R19-03)

Revision ID: 20261220_0003
Revises: 20261220_0002
Create Date: 2026-12-20 00:00:03.000000

Adds ``ai_security_policies``, ``ai_security_issues``, and ``ai_security_issue_events``, and
seeds the four built-in policies, disabled, for every organization that exists now (one row
per organization and detector). Organizations created later get them enabled in ``record``
mode on first use (``policy_service.organization_policies``).

Data-safety notes:
- Additive: new tables only. The foreign keys take a brief lock on ``organizations`` and
  ``users``, bounded by ``lock_timeout = '5s'``. The seed reads ``organizations`` once.
- The three tables get the strict tenant policy.

Rollback:
- ``downgrade`` drops the tables with every policy and issue. The activity events stay.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261220_0003"
down_revision: str | None = "20261220_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "ai_security_policies",
    "ai_security_issues",
    "ai_security_issue_events",
)
# (detector, name, severity), as in ``app/domains/ai_security/detectors/builtin.py``.
BUILTIN: tuple[tuple[str, str, str], ...] = (
    ("cross_scope_exposure", "Cross-scope exposure", "high"),
    ("mass_destructive_writes", "Mass destructive writes", "high"),
    ("data_harvesting", "Data harvesting", "medium"),
    ("broad_sharing", "Broad sharing", "high"),
)
UNRESOLVED = "status IN ('open', 'acknowledged')"

_UUID = sa.Uuid(as_uuid=True)
_TIME = sa.DateTime(timezone=True)
_DETECTORS = (
    "detector IN ('cross_scope_exposure', 'mass_destructive_writes', 'data_harvesting', "
    "'broad_sharing', 'restricted_topic', 'sensitive_output')"
)
_SEVERITIES = "severity IN ('low', 'medium', 'high', 'critical')"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _id() -> sa.Column:
    return sa.Column("id", _UUID, primary_key=True)


def _organization() -> sa.Column:
    return sa.Column(
        "organization_id",
        _UUID,
        sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )


def _user(name: str) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def _now(name: str) -> sa.Column:
    return sa.Column(name, _TIME, server_default=sa.func.now(), nullable=False)


def _create_policies() -> None:
    op.create_table(
        "ai_security_policies",
        _id(),
        _organization(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("detector", sa.String(32), nullable=False),
        sa.Column("is_builtin", sa.Boolean(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("thresholds", sa.JSON(), nullable=False),
        sa.Column("applies_to", sa.String(16), nullable=False),
        sa.Column("agent_ids", sa.JSON(), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        _user("created_by_id"),
        _user("updated_by_id"),
        _now("created_at"),
        _now("updated_at"),
        sa.UniqueConstraint("organization_id", "name", name="uq_ai_security_policies_name"),
        sa.CheckConstraint(_DETECTORS, name="detector_allowed"),
        sa.CheckConstraint(_SEVERITIES, name="severity_allowed"),
        sa.CheckConstraint(
            "action IN ('record', 'alert', 'require_approval', 'block')", name="action_allowed"
        ),
        sa.CheckConstraint(
            "applies_to IN ('all', 'agents', 'assistant', 'listed')", name="applies_to_allowed"
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
        sa.Index(
            "uq_ai_security_policies_builtin",
            "organization_id",
            "detector",
            unique=True,
            postgresql_where=sa.text("is_builtin"),
            sqlite_where=sa.text("is_builtin"),
        ),
        sa.Index("idx_ai_security_policies_created_by", "created_by_id"),
        sa.Index("idx_ai_security_policies_updated_by", "updated_by_id"),
    )


def _create_issues() -> None:
    op.create_table(
        "ai_security_issues",
        _id(),
        _organization(),
        sa.Column(
            "policy_id",
            _UUID,
            sa.ForeignKey("ai_security_policies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("detector", sa.String(32), nullable=False),
        sa.Column("threat_type", sa.String(48), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("severity_is_manual", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("correlation_key", sa.String(80), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        _user("assignee_user_id"),
        _user("actor_user_id"),
        sa.Column("agent_id", _UUID, nullable=True),
        sa.Column("agent_run_id", _UUID, nullable=True),
        sa.Column("chat_session_id", _UUID, nullable=True),
        sa.Column("first_seen_at", _TIME, nullable=False),
        sa.Column("last_seen_at", _TIME, nullable=False),
        sa.Column("last_event_sequence", sa.BigInteger(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column("resource_count", sa.Integer(), nullable=False),
        sa.Column("out_of_scope_resource_count", sa.Integer(), nullable=False),
        sa.Column("resource_ids", sa.JSON(), nullable=False),
        sa.Column("out_of_scope_resource_ids", sa.JSON(), nullable=False),
        sa.Column("resolution_note", sa.String(2000), nullable=True),
        sa.Column("resolved_at", _TIME, nullable=True),
        _now("created_at"),
        _now("updated_at"),
        sa.CheckConstraint(_DETECTORS, name="detector_allowed"),
        sa.CheckConstraint(
            "threat_type IN ('sensitive_data_exfiltration', 'mass_destructive_writes', "
            "'data_harvesting', 'broad_sharing', 'restricted_topic', 'sensitive_data_in_output')",
            name="threat_type_allowed",
        ),
        sa.CheckConstraint(_SEVERITIES, name="severity_allowed"),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved', 'false_positive')",
            name="status_allowed",
        ),
        sa.Index(
            "uq_ai_security_issues_unresolved",
            "organization_id",
            "policy_id",
            "correlation_key",
            unique=True,
            postgresql_where=sa.text(UNRESOLVED),
            sqlite_where=sa.text(UNRESOLVED),
        ),
        sa.Index("idx_ai_security_issues_org_seen", "organization_id", "last_seen_at", "id"),
        sa.Index("idx_ai_security_issues_key", "organization_id", "policy_id", "correlation_key"),
        sa.Index("idx_ai_security_issues_policy", "policy_id"),
        sa.Index("idx_ai_security_issues_actor", "actor_user_id"),
        sa.Index("idx_ai_security_issues_assignee", "assignee_user_id"),
    )
    op.create_table(
        "ai_security_issue_events",
        _id(),
        _organization(),
        sa.Column(
            "issue_id",
            _UUID,
            sa.ForeignKey("ai_security_issues.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_id", _UUID, nullable=False),
        sa.Column("event_sequence", sa.BigInteger(), nullable=False),
        sa.Column("event_occurred_at", _TIME, nullable=False),
        sa.UniqueConstraint("issue_id", "event_id", name="uq_ai_security_issue_events"),
        sa.Index("idx_ai_security_issue_events_order", "issue_id", "event_sequence"),
        sa.Index("idx_ai_security_issue_events_org", "organization_id"),
    )


def _seed_policies() -> None:
    new_id = "gen_random_uuid()" if _is_postgresql() else "lower(hex(randomblob(16)))"
    for detector, name, severity in BUILTIN:
        op.execute(
            sa.text(
                "INSERT INTO ai_security_policies (id, organization_id, name, detector, "
                "is_builtin, enabled, severity, thresholds, applies_to, agent_ids, action, version) "
                f"SELECT {new_id}, id, '{name}', '{detector}', true, false, '{severity}', "
                "'{}', 'all', '[]', 'record', 1 FROM organizations"
            )
        )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_policies()
    _create_issues()
    _seed_policies()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(sa.text(statement))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
