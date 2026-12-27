"""Allow notices, emails, and AI Protect events of automations (AU-02)

Revision ID: 20261228_0005
Revises: 20261228_0004
Create Date: 2026-12-28 00:00:05.000000

Widens four CHECK constraints: notice type (``automation_result``, ``automation_paused``),
email type in the delivery log and the preferences (``automation_result``), and the AI Protect
surface (``automation``).

Data-safety notes:
- The new lists contain the old ones, so no existing row can violate them. They are added
  ``NOT VALID`` and not validated: that needs no table scan, and new rows are checked anyway.
- ``lock_timeout = '5s'`` bounds the short exclusive locks; run it again after a blocker ends.

Rollback:
- ``downgrade`` puts the old lists back, also ``NOT VALID``: rows with the new values stay and
  can be read, new ones are refused.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0005"
down_revision: str | None = "20261228_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

# Literal lists: later enum edits must not change what this revision did.
NOTICES: tuple[str, ...] = (
    "upload_indexed",
    "upload_failed",
    "evaluation_complete",
    "evaluation_failed",
    "invite_received",
    "security_warning",
    "quota_warning",
    "connector_sync_issue",
)
EMAILS: tuple[str, ...] = (
    "invite_received",
    "upload_failed",
    "upload_indexed",
    "connector_sync_failed",
    "billing_warning",
    "quota_warning",
    "security_alert",
    "onboarding_reminder",
    "email_verification",
    "password_reset",
)
SURFACES: tuple[str, ...] = ("web", "api", "bot", "mcp")


def _allow(table: str, constraint: str, column: str, values: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{value}'" for value in values)
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {constraint}")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {constraint} CHECK ({column} IN ({listed})) NOT VALID"
    )


def _replace(notices: tuple[str, ...], emails: tuple[str, ...], surfaces: tuple[str, ...]) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _allow(
        "notifications",
        "ck_notifications_notifications_event_type_allowed",
        "event_type",
        notices,
    )
    _allow(
        "email_delivery_logs",
        "ck_email_delivery_logs_email_delivery_logs_event_type_allowed",
        "event_type",
        emails,
    )
    _allow(
        "user_notification_preferences",
        "ck_user_notification_preferences_user_notif_pref_event__ba46",
        "event_type",
        emails,
    )
    _allow("ai_activity_events", "ck_ai_activity_events_surface_allowed", "surface", surfaces)


def upgrade() -> None:
    _replace(
        (*NOTICES, "automation_result", "automation_paused"),
        (*EMAILS, "automation_result"),
        (*SURFACES, "automation"),
    )


def downgrade() -> None:
    _replace(NOTICES, EMAILS, SURFACES)
