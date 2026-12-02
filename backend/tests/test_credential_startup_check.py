"""Startup guard: stored credentials with an empty key ring (1.1.0, R11-02)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core import lifespan as lifespan_module
from app.core.settings.enums import Environment
from app.domains.model_provider.services import startup_check
from app.domains.model_provider.services.startup_check import (
    CredentialKeyRingMissingError,
    ensure_key_ring_for_stored_credentials,
)


def _use(monkeypatch: pytest.MonkeyPatch, *, env: Environment, ring: Any, row: Any) -> MagicMock:
    from app.core.config import settings

    monkeypatch.setattr(settings, "environment", env)
    monkeypatch.setattr(settings, "model_credential_encryption_keys", ring)
    session = MagicMock()
    result = MagicMock()
    result.first.return_value = row
    session.execute = AsyncMock(return_value=result)

    @asynccontextmanager
    async def fake_maintenance() -> Any:
        yield session

    monkeypatch.setattr(startup_check.db_session_module, "maintenance_session", fake_maintenance)
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize("env", [Environment.staging, Environment.production])
async def test_empty_ring_with_rows_refuses(monkeypatch: pytest.MonkeyPatch, env: Any) -> None:
    _use(monkeypatch, env=env, ring=None, row=(1,))
    with pytest.raises(CredentialKeyRingMissingError):
        await ensure_key_ring_for_stored_credentials()


@pytest.mark.asyncio
async def test_empty_ring_without_rows_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _use(monkeypatch, env=Environment.production, ring=None, row=None)
    await ensure_key_ring_for_stored_credentials()
    session.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_configured_ring_skips_query(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _use(monkeypatch, env=Environment.production, ring=object(), row=(1,))
    await ensure_key_ring_for_stored_credentials()
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_development_skips_query(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _use(monkeypatch, env=Environment.development, ring=None, row=(1,))
    await ensure_key_ring_for_stored_credentials()
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_database_error_is_logged_and_skipped(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = _use(monkeypatch, env=Environment.staging, ring=None, row=None)
    session.execute = AsyncMock(side_effect=OSError("down"))
    with caplog.at_level("WARNING"):
        await ensure_key_ring_for_stored_credentials()
    assert any(r.message == "startup.credential_key_check_skipped" for r in caplog.records)


@pytest.mark.asyncio
async def test_missing_table_is_skipped_with_distinct_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from sqlalchemy.exc import ProgrammingError

    session = _use(monkeypatch, env=Environment.staging, ring=None, row=None)
    session.execute = AsyncMock(side_effect=ProgrammingError("s", {}, Exception("x")))
    with caplog.at_level("WARNING"):
        await ensure_key_ring_for_stored_credentials()
    assert any(r.message == "startup.credential_key_check_table_missing" for r in caplog.records)


@pytest.mark.asyncio
async def test_missing_maintenance_url_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.core.config import settings

    _use(monkeypatch, env=Environment.production, ring=None, row=None)
    monkeypatch.setattr(settings, "database_maintenance_url", None)
    with caplog.at_level("WARNING"):
        await ensure_key_ring_for_stored_credentials()
    assert any(
        r.message == "startup.credential_key_check_no_maintenance_url" for r in caplog.records
    )


@pytest.mark.asyncio
async def test_lifespan_hook_delegates(monkeypatch: pytest.MonkeyPatch) -> None:
    mock = AsyncMock()
    monkeypatch.setattr(startup_check, "ensure_key_ring_for_stored_credentials", mock)
    await lifespan_module._check_credential_key_ring()
    mock.assert_awaited_once()
