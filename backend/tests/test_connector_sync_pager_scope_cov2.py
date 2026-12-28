"""Coverage round 2: sync pager tenant guards and the factory scope's outbox failure handling."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaItem
from app.domains.connectors.services.sync import pages, scope
from app.domains.connectors.services.sync.pages import SyncPager
from app.domains.connectors.services.sync.scope import FactoryScope

pytestmark = pytest.mark.asyncio

ORG = uuid4()
CONNECTION = uuid4()


def _ctx() -> Any:
    return SimpleNamespace(
        run_id=uuid4(), organization_id=ORG, connection_id=CONNECTION, provider_key="confluence"
    )


def _item(organization_id: Any, provider_item_id: str, connection_id: Any = CONNECTION) -> Any:
    return NormalizedExternalItem(
        organization_id=organization_id,
        provider_key="confluence",
        provider_item_id=provider_item_id,
        item_type="cloud_file",
        title="T",
        source_url="https://example.test/x",
        content_hash="a" * 64,
        updated_at=datetime.now(UTC),
        sync_version=1,
        connection_id=connection_id,
    )


async def test_delta_chunk_skips_items_of_another_organization() -> None:
    engine = SimpleNamespace(
        _tombstone_item=AsyncMock(return_value=True),
        _upsert_item_if_changed=AsyncMock(return_value=False),
        _audit=AsyncMock(),
    )
    pager = SyncPager(engine)  # type: ignore[arg-type]
    seen: list[Any] = []
    chunk = [
        DeltaItem(provider_item_id="foreign", item=_item(uuid4(), "foreign")),
        DeltaItem(provider_item_id="other-connection", item=_item(ORG, "x", uuid4())),
        DeltaItem(provider_item_id="no-item", item=None),
        DeltaItem(provider_item_id="gone", is_deleted=True),
        DeltaItem(provider_item_id="mine", item=_item(ORG, "mine")),
    ]
    session = AsyncMock()
    session.begin_nested = MagicMock()
    session.begin_nested.return_value.__aexit__.return_value = False
    part = await pager._apply_delta_chunk(
        session, _ctx(), SimpleNamespace(), SimpleNamespace(), chunk, seen
    )
    assert [item.provider_item_id for item in seen] == ["mine"]
    assert part.deleted == 1 and part.upserted == 0
    engine._upsert_item_if_changed.assert_awaited_once()
    assert engine._upsert_item_if_changed.await_args.args[2].provider_item_id == "mine"


async def test_tenant_item_binds_missing_connection_to_the_run() -> None:
    pager = SyncPager(SimpleNamespace())  # type: ignore[arg-type]
    unbound = _item(ORG, "u").model_copy(update={"connection_id": None})
    bound = pager._tenant_item(_ctx(), unbound)
    assert bound.connection_id == CONNECTION
    assert pager._tenant_item(_ctx(), _item(uuid4(), "foreign")) is None


async def test_credential_refresh_without_a_current_credential_returns_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Scope:
        @asynccontextmanager
        async def transaction(self) -> Any:
            yield AsyncMock()

    async def fake_load_run(_session: Any, _ctx: Any) -> Any:
        return SimpleNamespace(connection=SimpleNamespace(id=CONNECTION))

    monkeypatch.setattr(pages, "load_run", fake_load_run)
    refreshed = AsyncMock()
    engine = SimpleNamespace(
        repository=SimpleNamespace(get_current_credential=AsyncMock(return_value=None)),
        fetcher=SimpleNamespace(refreshed_credential=refreshed),
    )
    result = await SyncPager(engine).refresh_credential(_Scope(), _ctx())  # type: ignore[arg-type]
    assert result is None
    refreshed.assert_not_awaited()
    assert engine.repository.get_current_credential.await_args.kwargs == {
        "organization_id": ORG,
        "connection_id": CONNECTION,
    }


async def test_factory_scope_survives_a_failing_outbox_publish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _Tx:
        async def __aenter__(self) -> None:
            events.append("begin")

        async def __aexit__(self, *_exc: object) -> None:
            events.append("commit")

    class _Session:
        def begin(self) -> _Tx:
            return _Tx()

    class _Factory:
        async def __aenter__(self) -> _Session:
            return _Session()

        async def __aexit__(self, *_exc: object) -> None:
            events.append("close")

    async def failing_publish(_session: Any) -> None:
        raise RuntimeError("broker down")

    warnings: list[dict[str, Any]] = []
    monkeypatch.setattr(scope.outbox, "publish_after_commit", failing_publish)
    monkeypatch.setattr(
        scope, "_logger", SimpleNamespace(warning=lambda event, **kw: warnings.append(kw))
    )
    async with FactoryScope(_Factory).transaction() as session:
        assert isinstance(session, _Session)
        events.append("work")
    assert events == ["begin", "work", "commit", "close"]
    assert warnings == [{"error_type": "RuntimeError"}]
