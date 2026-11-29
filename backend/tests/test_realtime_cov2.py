"""Realtime observers and stream reader edge cases (coverage round 2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.realtime import observers
from app.application.realtime import stream_http as rsh
from app.core.config import settings
from app.models.connector import ConnectorConnection, ConnectorProvider
from app.models.connector_sync import ConnectorSyncRun
from app.models.document import Document
from app.models.incident import Incident
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.user import User


def test_observers_ignore_partially_loaded_instances() -> None:
    # Transient instances without their key columns produce no events.
    assert observers._document(Document(), deleted=False) == []
    assert observers._document(Document(), deleted=True) == []
    assert observers._notification(Notification()) == []
    assert observers._incident(Incident()) == []
    assert observers._sync_run(SimpleNamespace(), ConnectorSyncRun()) == []  # type: ignore[arg-type]
    assert observers.connection_creator(SimpleNamespace(), None) is None  # type: ignore[arg-type]


def test_complete_instances_produce_events() -> None:
    org, notification_id, user_id = uuid4(), uuid4(), uuid4()
    notification = Notification(id=notification_id, organization_id=org, user_id=user_id)
    (event,) = observers._notification(notification)
    assert event.organization_id == str(org)
    incident = Incident(id=uuid4(), organization_id=org, status="investigating")
    (incident_event,) = observers._incident(incident)
    assert incident_event.organization_id == str(org)
    document = Document(
        id=uuid4(),
        organization_id=org,
        uploaded_by_user_id=user_id,
        status="indexed",
    )
    assert observers._document(document, deleted=False)
    assert observers._document(document, deleted=True)


@pytest.mark.asyncio
async def test_connection_creator_reads_identity_map_then_database(
    db_session: AsyncSession,
) -> None:
    org = Organization(name="Obs", slug=f"obs-{uuid4().hex}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4().hex}", email=f"{uuid4().hex}@e.com"
    )
    provider = ConnectorProvider(
        key=f"obs-{uuid4().hex[:6]}",
        display_name="Obs",
        auth_type="oauth2",
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db_session.add_all([user, provider])
    await db_session.flush()
    connection = ConnectorConnection(
        organization_id=org.id,
        provider_id=provider.id,
        display_name="Conn",
        status="active",
        auth_config_json={},
        created_by_user_id=user.id,
    )
    db_session.add(connection)
    await db_session.flush()

    def creator(connection_id: Any) -> Any:
        return db_session.run_sync(lambda sync: observers.connection_creator(sync, connection_id))

    # Loaded in the identity map: no query needed.
    assert await creator(connection.id) == user.id
    # Evicted: read through the connection.
    db_session.expunge(connection)
    assert await creator(connection.id) == user.id
    assert await creator(uuid4()) is None


def test_stream_reader_remembers_a_bounded_window_of_event_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "realtime_buffer_max_events", 1)
    reader = rsh.RealtimeStreamReader(
        organization_id="org", user_id="u", roles=[" Admin ", ""], last_event_id=-5, redis=None
    )
    assert reader.roles == frozenset({"admin"}) and reader.floor == 0
    for event_id in (1, 2, 3, 4):
        reader._remember(event_id)
    # Only the newest two (twice the configured buffer) are kept.
    assert reader._seen == {3, 4}


@pytest.mark.asyncio
async def test_close_pubsub_tolerates_missing_and_failing_methods() -> None:
    calls: list[str] = []

    class OnlyClose:
        async def aclose(self) -> None:
            calls.append("aclose")

    class Failing:
        async def unsubscribe(self) -> None:
            calls.append("unsubscribe")
            raise RuntimeError("closed")

        async def aclose(self) -> None:
            calls.append("aclose")
            raise RuntimeError("closed")

    await rsh._close_pubsub(OnlyClose())
    await rsh._close_pubsub(Failing())
    await rsh._close_pubsub(object())
    assert calls == ["aclose", "unsubscribe", "aclose"]
