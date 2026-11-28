"""1.0.0 migrations round trip on PostgreSQL (B1): columns, constraint, index, data step.

``20261130_0001`` adds ``auth_refresh_sessions.sso_organization_id`` (FK ``NOT VALID``,
``ON DELETE SET NULL``) and copies ``organization_id`` into it for live SSO sessions;
``20261130_0002`` adds ``billing_subscriptions.reconcile_attempted_at`` and the
``billing_webhook_events (received_at)`` index (built concurrently).

Needs ``TEST_MIGRATIONS_DATABASE_URL``: a database that is safe to downgrade (never the one
``TEST_DATABASE_URL`` names, which other tests share).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.requires_postgres

BACKEND_DIR = Path(__file__).resolve().parent.parent
BASE_REVISION = "20261129_0003"
HEAD = "20261130_0002"
FOREIGN_KEY = "fk_auth_refresh_sessions_sso_organization_id_organizations"
INDEX = "idx_billing_webhook_events_received"
SESSION_INDEX = "idx_auth_refresh_sessions_sso_org"
NEW_COLUMNS = (
    ("auth_refresh_sessions", "sso_organization_id"),
    ("billing_subscriptions", "reconcile_attempted_at"),
)


def _url() -> str:
    url = os.environ.get("TEST_MIGRATIONS_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("TEST_MIGRATIONS_DATABASE_URL is not set (a database safe to downgrade)")
    return url


def _alembic(url: str, *args: str) -> str:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env={**os.environ, "DATABASE_URL": url},
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (result.stderr or result.stdout)[-4000:]
    return result.stdout


async def _state(url: str) -> dict[str, object]:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            columns = {
                (row[0], row[1])
                for row in await conn.execute(
                    text(
                        "SELECT table_name, column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public'"
                    )
                )
            }
            foreign_key = (
                await conn.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid), convalidated FROM pg_constraint "
                        "WHERE conname = :name"
                    ),
                    {"name": FOREIGN_KEY},
                )
            ).one_or_none()
            indexes = {
                row[0]: (row[1], row[2])
                for row in await conn.execute(
                    text(
                        "SELECT c.relname, i.indisvalid, pg_get_indexdef(i.indexrelid) "
                        "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                        "WHERE c.relname IN (:events, :sessions)"
                    ),
                    {"events": INDEX, "sessions": SESSION_INDEX},
                )
            }
            head = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        return {
            "columns": columns,
            "fk": foreign_key,
            "index": indexes.get(INDEX),
            "session_index": indexes.get(SESSION_INDEX),
            "head": head,
        }
    finally:
        await engine.dispose()


def _assert_upgraded(state: dict[str, object]) -> None:
    columns = state["columns"]
    assert isinstance(columns, set)
    assert state["head"] == HEAD
    assert set(NEW_COLUMNS) <= columns
    foreign_key = state["fk"]
    assert foreign_key is not None
    definition, validated = foreign_key  # type: ignore[misc]
    # NOT VALID on the large session table: enforced on writes, not validated in the migration.
    assert validated is False
    assert "REFERENCES organizations(id)" in definition and "ON DELETE SET NULL" in definition
    index = state["index"]
    assert index is not None
    valid, index_definition = index  # type: ignore[misc]
    assert valid is True and "(received_at)" in index_definition
    session_index = state["session_index"]
    assert session_index is not None
    session_valid, session_definition = session_index  # type: ignore[misc]
    assert session_valid is True and "(sso_organization_id)" in session_definition


def test_one_head() -> None:
    _url()
    heads = _alembic("postgresql+asyncpg://unused/unused", "heads").split()
    assert heads == [HEAD, "(head)"]


async def _seed_sessions(conn: AsyncConnection) -> tuple[UUID, dict[str, UUID]]:
    org_id, user_id = uuid4(), uuid4()
    await conn.execute(
        text("INSERT INTO organizations (id, name, slug) VALUES (:id, 'm', :slug)"),
        {"id": org_id, "slug": f"m100-{org_id.hex[:12]}"},
    )
    await conn.execute(
        text(
            "INSERT INTO users (id, organization_id, external_auth_id, email) "
            "VALUES (:id, :org, :ext, :email)"
        ),
        {"id": user_id, "org": org_id, "ext": user_id.hex, "email": f"{user_id.hex}@m.example"},
    )
    rows: dict[str, UUID] = {}
    for name, method, expires, revoked in (
        ("live_sso", "sso", "now() + interval '1 hour'", "NULL"),
        ("expired_sso", "sso", "now() - interval '1 hour'", "NULL"),
        ("revoked_sso", "sso", "now() + interval '1 hour'", "now()"),
        ("live_password", "password", "now() + interval '1 hour'", "NULL"),
    ):
        row_id = uuid4()
        await conn.execute(
            text(
                "INSERT INTO auth_refresh_sessions (id, organization_id, user_id, session_id, "
                "refresh_token_hash, refresh_token_jti, expires_at, revoked_at, auth_method) "
                f"VALUES (:id, :org, :user, :sid, :hash, :jti, {expires}, {revoked}, :method)"
            ),
            {
                "id": row_id,
                "org": org_id,
                "user": user_id,
                "sid": uuid4(),
                "hash": uuid4().hex,
                "jti": uuid4().hex,
                "method": method,
            },
        )
        rows[name] = row_id
    return org_id, rows


async def test_1_0_0_migrations_round_trip_with_the_data_step() -> None:
    url = _url()
    _alembic(url, "upgrade", "head")
    _alembic(url, "downgrade", BASE_REVISION)
    down = await _state(url)
    columns = down["columns"]
    assert isinstance(columns, set)
    assert down["head"] == BASE_REVISION
    assert not set(NEW_COLUMNS) & columns
    assert down["fk"] is None and down["index"] is None and down["session_index"] is None

    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            org_id, rows = await _seed_sessions(conn)
        _alembic(url, "upgrade", "head")
        _assert_upgraded(await _state(url))
        async with engine.connect() as conn:
            values = {
                row[0]: row[1]
                for row in await conn.execute(
                    text(
                        "SELECT id, sso_organization_id FROM auth_refresh_sessions "
                        "WHERE organization_id = :org"
                    ),
                    {"org": org_id},
                )
            }
        # Live SSO sessions keep their organisation's exemption; nothing else is touched.
        assert values[rows["live_sso"]] == org_id
        assert values[rows["expired_sso"]] is None
        assert values[rows["revoked_sso"]] is None
        assert values[rows["live_password"]] is None

        # The NOT VALID foreign key is still enforced on every write.
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                savepoint = await conn.begin_nested()
                with pytest.raises(Exception, match="foreign key"):
                    await conn.execute(
                        text(
                            "UPDATE auth_refresh_sessions SET sso_organization_id = :bad "
                            "WHERE id = :id"
                        ),
                        {"bad": uuid4(), "id": rows["live_password"]},
                    )
                await savepoint.rollback()
            finally:
                await transaction.rollback()
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM organizations WHERE id = :id"), {"id": org_id})
    finally:
        await engine.dispose()


async def test_downgrade_one_step_and_back() -> None:
    url = _url()
    _alembic(url, "upgrade", "head")
    _alembic(url, "downgrade", "-1")
    state = await _state(url)
    columns = state["columns"]
    assert isinstance(columns, set)
    assert state["head"] == "20261130_0001"
    assert ("auth_refresh_sessions", "sso_organization_id") in columns
    assert ("billing_subscriptions", "reconcile_attempted_at") not in columns
    assert state["index"] is None and state["session_index"] is not None
    _alembic(url, "upgrade", "head")
    _assert_upgraded(await _state(url))
    # Rerun-safe: upgrading an up-to-date database is a no-op.
    _alembic(url, "upgrade", "head")
    _assert_upgraded(await _state(url))
