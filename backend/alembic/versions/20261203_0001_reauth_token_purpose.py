"""Password re-authentication token purpose (1.1.0, R11-09)

Revision ID: 20261203_0001
Revises: 20261202_0001
Create Date: 2026-12-03 00:00:01.000000

Adds the ``reauth`` purpose to ``auth_one_time_tokens.purpose``: the single-use token that
``POST /auth/reauthenticate`` issues after a password check. Setting, rotating, or removing an
organization model key needs it (or an MFA step-up token).

Data-safety notes:
- PostgreSQL only: the CHECK constraint is replaced with ``NOT VALID`` (existing rows are not
  rescanned under ``ACCESS EXCLUSIVE``; every existing purpose stays allowed). Statements run
  after ``SET LOCAL lock_timeout = '5s'``; rerun after a timeout. SQLite databases (tests,
  local development) are created from the models, which carry the new list.

Rollback:
- ``downgrade`` deletes the outstanding ``reauth`` tokens (single-use, at most ten minutes
  old; an owner only has to re-authenticate again) and restores the previous constraint.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261203_0001"
down_revision: str | None = "20261202_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "auth_one_time_tokens"
CONSTRAINT = "ck_auth_one_time_tokens_purpose_allowed"
OLD_PURPOSES: tuple[str, ...] = (
    "email_verification",
    "password_reset",
    "mfa_challenge",
    "mfa_enrolment",
    "step_up",
    "saml_request",
    "saml_assertion",
)
NEW_PURPOSES: tuple[str, ...] = (*OLD_PURPOSES, "reauth")


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _replace_check(values: tuple[str, ...]) -> None:
    allowed = ", ".join(f"'{value}'" for value in values)
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {CONSTRAINT}")
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {CONSTRAINT} CHECK (purpose IN ({allowed})) NOT VALID"
    )


def upgrade() -> None:
    if not _is_postgresql():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _replace_check(NEW_PURPOSES)


def downgrade() -> None:
    if not _is_postgresql():
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"DELETE FROM {TABLE} WHERE purpose = 'reauth'")
    _replace_check(OLD_PURPOSES)
