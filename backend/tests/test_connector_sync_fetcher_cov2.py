"""Coverage round 2: sync fetcher OAuth refresh decisions and source id resolution."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.connectors.services.sync.fetcher import SyncFetcher, provider_source_id
from app.models.enums import ConnectorAuthType

pytestmark = pytest.mark.asyncio


class _Lifecycle:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.refreshed: list[Any] = []

    async def refresh_oauth_credential(
        self, session: Any, *, organization_id: Any, connection_id: Any, **_: Any
    ):  # type: ignore[no-untyped-def]
        if self.fail:
            raise RuntimeError("token endpoint down: secret-token-value")
        self.refreshed.append((organization_id, connection_id))


class _Repo:
    def __init__(self, current: Any) -> None:
        self.current = current

    async def get_current_credential(
        self, session: Any, *, organization_id: Any, connection_id: Any, **_: Any
    ) -> Any:
        return self.current


def _fetcher(lifecycle: Any, current: Any = None, decrypt: Any = None) -> SyncFetcher:
    engine = SimpleNamespace(
        _oauth_lifecycle=lifecycle,
        repository=_Repo(current),
        credential_vault=SimpleNamespace(decrypt=decrypt or (lambda cred: {"access_token": "new"})),
    )
    return SyncFetcher(engine)  # type: ignore[arg-type]


def _credential(expires_in: int | None, *, auth_type: str = ConnectorAuthType.oauth2.value) -> Any:
    expires_at = None if expires_in is None else datetime.now(UTC) + timedelta(seconds=expires_in)
    return SimpleNamespace(auth_type=auth_type, expires_at=expires_at)


_CONNECTION = SimpleNamespace(id=uuid4(), provider=SimpleNamespace(key="confluence"))
_ORG = uuid4()


def test_provider_source_id_requires_a_loaded_source() -> None:
    with_source = SimpleNamespace(
        external_source_id=uuid4(), external_source=SimpleNamespace(provider_source_id="OPS")
    )
    assert provider_source_id(with_source) == "OPS"  # type: ignore[arg-type]
    unloaded = SimpleNamespace(external_source_id=uuid4(), external_source=None)
    assert provider_source_id(unloaded) is None  # type: ignore[arg-type]
    assert provider_source_id(SimpleNamespace(external_source_id=None)) is None  # type: ignore[arg-type]


async def test_token_far_from_expiry_is_not_refreshed() -> None:
    lifecycle = _Lifecycle()
    credential = _credential(3600)
    result = await _fetcher(lifecycle).refresh_oauth_if_needed(
        None,  # type: ignore[arg-type]
        connection=_CONNECTION,  # type: ignore[arg-type]
        credential=credential,
        organization_id=_ORG,
    )
    assert result is credential and lifecycle.refreshed == []


async def test_non_oauth_or_unknown_expiry_is_left_alone() -> None:
    lifecycle = _Lifecycle()
    for credential in (_credential(None), _credential(5, auth_type="api_token")):
        assert (
            await _fetcher(lifecycle).refresh_oauth_if_needed(
                None,  # type: ignore[arg-type]
                connection=_CONNECTION,  # type: ignore[arg-type]
                credential=credential,
                organization_id=_ORG,
            )
            is credential
        )
    no_lifecycle = _credential(5)
    assert (
        await _fetcher(None).refresh_oauth_if_needed(
            None,  # type: ignore[arg-type]
            connection=_CONNECTION,  # type: ignore[arg-type]
            credential=no_lifecycle,
            organization_id=_ORG,
        )
        is no_lifecycle
    )
    assert lifecycle.refreshed == []


async def test_expiring_token_is_refreshed_and_failures_keep_the_old_credential() -> None:
    fresh = _credential(3600)
    lifecycle = _Lifecycle()
    expiring = _credential(10)
    result = await _fetcher(lifecycle, current=fresh).refresh_oauth_if_needed(
        None,  # type: ignore[arg-type]
        connection=_CONNECTION,  # type: ignore[arg-type]
        credential=expiring,
        organization_id=_ORG,
    )
    assert result is fresh and lifecycle.refreshed == [(_ORG, _CONNECTION.id)]

    # no replacement row after the refresh: keep what we have
    kept = await _fetcher(_Lifecycle(), current=None).refresh_oauth_if_needed(
        None,  # type: ignore[arg-type]
        connection=_CONNECTION,  # type: ignore[arg-type]
        credential=expiring,
        organization_id=_ORG,
    )
    assert kept is expiring

    # refresh blows up: the sync continues with the existing credential
    failed = await _fetcher(_Lifecycle(fail=True)).refresh_oauth_if_needed(
        None,  # type: ignore[arg-type]
        connection=_CONNECTION,  # type: ignore[arg-type]
        credential=expiring,
        organization_id=_ORG,
    )
    assert failed is expiring


async def test_refresh_after_auth_error_paths() -> None:
    oauth = _credential(0)
    args = {"connection": _CONNECTION, "credential": oauth, "organization_id": _ORG}
    assert await _fetcher(None).refreshed_credential(None, **args) is None  # type: ignore[arg-type]
    api_token = _credential(0, auth_type="api_token")
    assert (
        await _fetcher(_Lifecycle()).refreshed_credential(  # type: ignore[arg-type]
            None, connection=_CONNECTION, credential=api_token, organization_id=_ORG
        )
        is None
    )
    # the refresh produced no current credential
    assert await _fetcher(_Lifecycle(), current=None).refreshed_credential(None, **args) is None  # type: ignore[arg-type]
    # the refresh itself fails
    assert await _fetcher(_Lifecycle(fail=True)).refreshed_credential(None, **args) is None  # type: ignore[arg-type]
    # success returns the decrypted new secret
    ok = await _fetcher(_Lifecycle(), current=_credential(3600)).refreshed_credential(None, **args)  # type: ignore[arg-type]
    assert ok == {"access_token": "new"}
