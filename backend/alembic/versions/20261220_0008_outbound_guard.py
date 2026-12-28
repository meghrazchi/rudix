"""Outbound guard and signed webhooks (1.9.0, R19-07)

Revision ID: 20261220_0008
Revises: 20261220_0007
Create Date: 2026-12-20 00:00:08.000000

- ``chat_shares.content_until``: a chat link shows the messages that were checked when it was
  made. NULL for links made while the guard was off: they follow the chat, as before.
- ``webhooks``: the signing secret encrypted under the model credential key ring. NULL for
  webhooks that exist now: they stay unsigned until their secret is rotated.
- Seeds the built-in ``sensitive_output`` policy, disabled, for every organization that already
  has built-in policies. An organization without them gets all of them on first use.

Data-safety notes:
- Every column is nullable without a default: a catalogue change, no row is rewritten. The
  short lock on the two tables is bounded by ``lock_timeout = '5s'``.
- Everything runs in one transaction, so an interrupted upgrade leaves nothing behind.

Rollback:
- ``downgrade`` drops the encrypted secrets, so every webhook is unsigned until its secret is
  rotated after the next upgrade. Chat links show later messages again. It deletes the seeded
  policies.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0008"
down_revision: str | None = "20261220_0007"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "chat_shares", sa.Column("content_until", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("webhooks", sa.Column("encrypted_secret", sa.Text(), nullable=True))
    op.add_column("webhooks", sa.Column("encryption_key_id", sa.String(128), nullable=True))
    op.add_column("webhooks", sa.Column("encryption_algorithm", sa.String(64), nullable=True))
    op.add_column("webhooks", sa.Column("secret_fingerprint", sa.String(64), nullable=True))
    new_id = "gen_random_uuid()" if _is_postgresql() else "lower(hex(randomblob(16)))"
    name = "Sensitive data in output"
    op.execute(
        sa.text(
            "INSERT INTO ai_security_policies (id, organization_id, name, detector, is_builtin, "
            "enabled, severity, thresholds, applies_to, agent_ids, action, version) "
            f"SELECT {new_id}, organization_id, '{name}', 'sensitive_output', "
            "true, false, 'high', '{}', 'all', '[]', 'record', 1 FROM "
            "(SELECT DISTINCT organization_id FROM ai_security_policies WHERE is_builtin) AS known "
            "WHERE NOT EXISTS (SELECT 1 FROM ai_security_policies AS taken WHERE "
            f"taken.organization_id = known.organization_id AND taken.name = '{name}')"
        )
    )


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        sa.text(
            "DELETE FROM ai_security_policies WHERE is_builtin AND detector = 'sensitive_output'"
        )
    )
    op.drop_column("webhooks", "secret_fingerprint")
    op.drop_column("webhooks", "encryption_algorithm")
    op.drop_column("webhooks", "encryption_key_id")
    op.drop_column("webhooks", "encrypted_secret")
    op.drop_column("chat_shares", "content_until")
