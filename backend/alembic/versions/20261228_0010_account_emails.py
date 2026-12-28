"""Allow the account emails in the delivery log and the preferences

Revision ID: 20261228_0010
Revises: 20261228_0009
Create Date: 2026-12-28 00:00:10.000000

Widens the email type CHECK constraint of ``email_delivery_logs`` and
``user_notification_preferences`` by the account emails (role changed, account deactivated,
password changed, and others), and makes ``email_delivery_logs.user_id`` nullable: the
confirmation that an account was deleted has no user to point at.

Data-safety notes:
- The new lists contain the old ones, so no existing row can violate them. They are added
  ``NOT VALID`` and not validated: that needs no table scan, and new rows are checked anyway.
- Dropping ``NOT NULL`` changes the catalog only. No row is read or written.
- ``lock_timeout = '5s'`` bounds the short exclusive locks; run it again after a blocker ends.

Rollback:
- ``downgrade`` puts the old lists back, also ``NOT VALID``: rows with the new values stay and
  can be read, new ones are refused.
- ``user_id`` stays nullable, so no delivery log row has to be deleted. The earlier release
  always writes a user and never reads the column as required.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261228_0010"
down_revision: str | None = "20261228_0009"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

# Literal lists: later enum edits must not change what this revision did.
BEFORE: tuple[str, ...] = (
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
    "automation_result",
)
ADDED: tuple[str, ...] = (
    "invitation_accepted",
    "account_welcome",
    "password_changed",
    "role_changed",
    "account_deactivated",
    "account_reactivated",
    "member_removed",
    "account_deleted",
    "account_locked",
    "mfa_changed",
    "email_changed",
    "api_key_created",
)
CONSTRAINTS: tuple[tuple[str, str], ...] = (
    (
        "email_delivery_logs",
        "ck_email_delivery_logs_email_delivery_logs_event_type_allowed",
    ),
    (
        "user_notification_preferences",
        "ck_user_notification_preferences_user_notif_pref_event__ba46",
    ),
)


def _allow(values: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{value}'" for value in values)
    for table, constraint in CONSTRAINTS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {constraint}")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {constraint} "
            f"CHECK (event_type IN ({listed})) NOT VALID"
        )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _allow((*BEFORE, *ADDED))
    op.execute("ALTER TABLE email_delivery_logs ALTER COLUMN user_id DROP NOT NULL")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _allow(BEFORE)
