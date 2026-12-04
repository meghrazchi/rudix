"""Organization keys for the hosted rerank API (1.2.0, R12-03)

Revision ID: 20261203_0003
Revises: 20261203_0002
Create Date: 2026-12-03 00:00:03.000000

Changes:

- ``org_provider_credentials.provider`` accepts ``rerank`` (the hosted rerank endpoint of
  the dedicated reranker) besides ``openai``, ``anthropic``, and ``gemini``: the CHECK
  constraint ``ck_org_provider_credentials_provider_allowed`` is replaced. The name is the
  one 20261201_0001 created (``provider_allowed`` under the
  ``ck_%(table_name)s_%(constraint_name)s`` naming convention of ``Base.metadata``; a test
  renders that migration's DDL to pin it). It is dropped without ``IF EXISTS``: a wrong name
  fails the migration (and rolls it back) instead of leaving the old constraint in place.

Data-safety notes:
- Constraint-only change on PostgreSQL, run after ``SET LOCAL lock_timeout = '5s'``. The new
  constraint is added ``NOT VALID`` and then validated in a separate statement, which is the
  form the migration-safety check requires. Both run in the migration's one transaction, so
  the ``ACCESS EXCLUSIVE`` lock taken by the ``DROP``/``ADD`` is still held while
  ``VALIDATE`` scans the rows; the scan is short on this small table. (Running ``VALIDATE``
  in its own transaction would be needed to scan under the weaker lock only.) The new
  constraint is a superset of the old one, so validating it cannot fail. No table rewrite.
- No row changes on upgrade. The table keeps its strict tenant policy (R11-02).
- SQLite (tests) builds the table from the model, which already lists ``rerank``; the
  migration is a no-op there.

Rollback:
- ``downgrade`` deletes the organizations' ``rerank`` keys (their events cascade) and
  restores the three-provider constraint. Chat answers then use the platform rerank key or
  the default listwise reranker; owners enter their rerank keys again after a re-upgrade.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "20261203_0003"
down_revision: str | None = "20261203_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "org_provider_credentials"
CONSTRAINT = "ck_org_provider_credentials_provider_allowed"
OLD_PROVIDERS = "'openai', 'anthropic', 'gemini'"
NEW_PROVIDERS = "'openai', 'anthropic', 'gemini', 'rerank'"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _replace_constraint(providers: str) -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT {CONSTRAINT}")
    # NOT VALID, then VALIDATE (the migration-safety check's form). In this one transaction the
    # ACCESS EXCLUSIVE lock of the DROP/ADD is still held during the scan; the table is small.
    op.execute(
        f"ALTER TABLE {TABLE} ADD CONSTRAINT {CONSTRAINT} "
        f"CHECK (provider IN ({providers})) NOT VALID"
    )
    op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {CONSTRAINT}")


def upgrade() -> None:
    if _is_postgresql():
        _replace_constraint(NEW_PROVIDERS)


def downgrade() -> None:
    if _is_postgresql():
        op.execute(f"DELETE FROM {TABLE} WHERE provider = 'rerank'")
        _replace_constraint(OLD_PROVIDERS)
