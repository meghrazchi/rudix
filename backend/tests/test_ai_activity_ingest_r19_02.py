# ruff: noqa: I001
"""Storing activity (1.9.0, R19-02): order, exactly once, enrichment, retention, settings."""

from tests.cov_http3_support import seed_org, seed_user

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import dispatch, gate, ingest, retention
from app.application.ai_security.emit import PARKED_FROM, TASK_NAME, enqueue_events
from app.application.ai_security.enrich import enrich_events
from app.core import metrics_ai_security
from app.core.config import settings
from app.core.metrics import registry
from app.db import ai_activity_partitions as partitions
from app.domains.ai_security.errors import ConflictError
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.schemas.settings import AiSecuritySettingsRequest
from app.domains.ai_security.services.settings_service import AiSecuritySettingsService
from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState, OrgAiSecuritySettings
from app.models.bot import BotInstallation
from app.models.enums import OrganizationRole
from app.models.outbox import OutboxMessage
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.workers import ai_security_tasks as tasks
from tests.ai_security_support import (
    FakePostgresOp,
    activity,
    factory_of,
    load_migration,
    make_chat,
    make_collection,
    make_document,
    make_label,
    make_org,
    stored_events,
)

pytest_plugins = ["tests.cov_http3_support"]

SETTINGS = "/api/v1/ai-security/settings"
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    gate.forget_all()
    yield
    gate.forget_all()


async def _queue(session: AsyncSession, org_id: UUID, *keys: str, **values: Any) -> None:
    for key in keys:
        await enqueue_events(session, org_id, [activity(key, **values)])
    await session.commit()


async def _state(session: AsyncSession, org_id: UUID) -> AiSecurityEngineState:
    state = await session.get(AiSecurityEngineState, org_id, populate_existing=True)
    assert state is not None
    return state


# --- ingest -----------------------------------------------------------------------------


async def test_events_are_stored_once_in_order_and_leave_the_outbox(
    db_session: AsyncSession,
) -> None:
    org, _ = await make_org(db_session)
    await _queue(db_session, org.id, "a", "b", "c")
    factory = factory_of(db_session)
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 3
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 0
    stored = await stored_events(db_session, org.id)
    assert [(item.sequence, item.idempotency_key) for item in stored] == [
        (1, "a"),
        (2, "b"),
        (3, "c"),
    ]
    assert await db_session.scalar(select(func.count(OutboxMessage.id))) == 0
    # The same action again, after its outbox row (and dedupe key) is gone.
    await _queue(db_session, org.id, "b", "d")
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 2
    await _queue(db_session, org.id, "d")
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 1
    stored = await stored_events(db_session, org.id)
    assert [item.idempotency_key for item in stored] == ["a", "b", "c", "d"]
    assert (await _state(db_session, org.id)).last_sequence == 4


async def test_a_bad_payload_is_set_aside(db_session: AsyncSession) -> None:
    org, _ = await make_org(db_session)
    db_session.add(
        OutboxMessage(
            organization_id=org.id,
            task_name=TASK_NAME,
            kwargs={"events": [{"prompt": "secret text"}]},
            status="pending",
            attempts=0,
            available_at=PARKED_FROM,
        )
    )
    await db_session.commit()
    factory = factory_of(db_session)
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 1
    await _queue(db_session, org.id, "good")
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 1
    assert len(await stored_events(db_session, org.id)) == 1
    row = (await db_session.execute(select(OutboxMessage))).scalar_one()
    await db_session.refresh(row)
    assert (row.status, row.last_error) == ("failed", "ValidationError")


async def test_one_poisonous_row_does_not_stop_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    await _queue(db_session, org.id, "a", "bad", "c")

    async def enrich(session: Any, *, organization_id: UUID, events: Any) -> list[dict[str, Any]]:
        if any(event.idempotency_key.startswith("bad") for event in events):
            raise ValueError("cannot store")
        return await enrich_events(session, organization_id=organization_id, events=events)

    monkeypatch.setattr(ingest, "enrich_events", enrich)
    factory = factory_of(db_session)
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 3
    assert [e.idempotency_key for e in await stored_events(db_session, org.id)] == ["a", "c"]
    # A full round of single rows ends at the batch size.
    monkeypatch.setattr(settings, "ai_security_ingest_batch_size", 2)
    await _queue(db_session, org.id, "bad2", "bad3", "e")
    assert await ingest.ingest_batch(org.id, session_factory=factory) == 2


async def test_a_busy_organization_is_left_to_its_worker(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    await _queue(db_session, org.id, "a")

    async def locked(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(ActivityRepository, "lock_state", locked)
    factory = factory_of(db_session)
    with pytest.raises(ingest.OrganizationBusyError):
        await ingest.ingest_batch(org.id, session_factory=factory)
    assert not await dispatch.process_organization(org.id, session_factory=factory)
    assert await stored_events(db_session, org.id) == []


# --- enrichment -------------------------------------------------------------------------


async def test_facts_are_added_from_the_organizations_own_rows(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    db_session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="member"))
    found = await make_document(db_session, org, user, dlp_scan_result={"total_findings": 3})
    clean = await make_document(db_session, org, user, dlp_scan_result={"total_findings": "x"})
    collection = await make_collection(db_session, org, user, [found])
    label = await make_label(db_session, org, "acme", collections=[collection])
    chat, message = await make_chat(db_session, org, user, [found, clean])
    scope = {"collection_ids": [str(collection.id)]}
    installation = BotInstallation(
        organization_id=org.id,
        provider="slack",
        external_workspace_id="T1",
        external_tenant_id="",
        external_team_id="",
        display_name="Bot",
        status="enabled",
        default_source_scope_json={},
        config_json={
            "channel_scopes": [
                {**scope, "channel_id": "C1", "scope_label_id": str(label.id)},
                {**scope, "channel_id": "C2"},
            ]
        },
    )
    db_session.add(installation)
    await db_session.commit()

    bot = {"kind": "send", "destination_type": "bot_channel", "audience_kind": "channel"}
    rows = await enrich_events(
        db_session,
        organization_id=org.id,
        events=[
            activity("read", documents=[found.id, clean.id], actor_user_id=user.id),
            activity(
                "bot", chat_message_id=message.id, destination_id=f"{installation.id}:C1", **bot
            ),
            activity(
                "unlabelled",
                chat_message_id=message.id,
                destination_id=f"{installation.id}:C2",
                **bot,
            ),
            activity(
                "session",
                kind="share",
                chat_session_id=chat.id,
                destination_type="chat_share",
                audience_kind="organization",
            ),
            activity("nothing", kind="share", destination_type="webhook"),
            activity("prompt", kind="prompt", audience_kind="organization", audience_size=9),
        ],
    )
    read, sent, unlabelled, shared, nothing, prompt = rows
    for row in (read, sent, shared):
        assert set(row["document_ids"]) == {str(found.id), str(clean.id)}
        assert row["document_count"] == 2 and row["sensitive_finding_count"] == 3
        assert row["scope_label_ids"] == [str(label.id)]
        assert row["collection_ids"] == [str(collection.id)]
        assert row["actor_user_id"] == user.id
    assert sent["chat_session_id"] == chat.id
    assert sent["destination_scope_label_id"] == label.id
    assert unlabelled["destination_scope_label_id"] is None
    assert shared["audience_size"] == 1 and prompt["audience_size"] == 9
    assert nothing["document_ids"] == [] and nothing["actor_user_id"] is None


@pytest.mark.isolation
async def test_enrichment_and_ingest_ignore_other_organizations(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    other, _ = await make_org(db_session)
    document = await make_document(db_session, org, user, dlp_scan_result={"total_findings": 2})
    collection = await make_collection(db_session, org, user, [document])
    await make_label(db_session, org, "acme", collections=[collection])
    chat, message = await make_chat(db_session, org, user, [document])
    await db_session.commit()
    share = {"kind": "share", "destination_type": "answer_share"}
    await _queue(db_session, other.id, "read", documents=[document.id])
    await _queue(db_session, other.id, "message", chat_message_id=message.id, **share)
    await _queue(db_session, other.id, "session", chat_session_id=chat.id, **share)
    await _queue(db_session, org.id, "own")
    assert await ingest.ingest_batch(other.id, session_factory=factory_of(db_session)) == 3
    for event in await stored_events(db_session, other.id):
        assert event.organization_id == other.id and event.actor_user_id is None
        assert event.scope_label_ids == event.collection_ids == []
        assert event.sensitive_finding_count == 0
        assert event.document_ids == ([str(document.id)] if event.kind == "retrieve" else [])
    # The same key in two organizations is two events.
    await _queue(db_session, org.id, "read")
    await ingest.ingest_batch(org.id, session_factory=factory_of(db_session))
    assert [e.idempotency_key for e in await stored_events(db_session, org.id)] == ["own", "read"]


# --- dispatch ---------------------------------------------------------------------------


def test_metrics_can_be_off(monkeypatch: pytest.MonkeyPatch) -> None:
    metrics_ai_security.set_lag(7)
    monkeypatch.setattr(settings, "metrics_enabled", False)
    metrics_ai_security.set_lag(9)
    assert registry.get_sample_value("rudix_ai_security_lag_seconds") == 7


async def test_dispatch_leases_each_waiting_organization_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = factory_of(db_session)
    sent: list[UUID] = []
    assert await dispatch.dispatch_waiting(sent.append, session_factory=factory) == 0
    assert registry.get_sample_value("rudix_ai_security_lag_seconds") == 0
    orgs = [(await make_org(db_session))[0].id for _ in range(3)]
    for org_id in orgs[:2]:
        await _queue(db_session, org_id, "a")
    # Ingested, but its worker died before the evaluation.
    db_session.add(
        AiSecurityEngineState(organization_id=orgs[2], last_sequence=5, processed_sequence=3)
    )
    await db_session.commit()
    later = datetime.now(UTC) + timedelta(seconds=30)
    assert await dispatch.dispatch_waiting(sent.append, now=later, session_factory=factory) == 3
    assert set(sent) == set(orgs) and sent[2] == orgs[2]
    assert (registry.get_sample_value("rudix_ai_security_lag_seconds") or 0) >= 29
    assert await dispatch.dispatch_waiting(sent.append, now=later, session_factory=factory) == 0
    expired = later + timedelta(seconds=settings.ai_security_dispatch_lease_seconds + 1)
    monkeypatch.setattr(settings, "ai_security_dispatch_max_organizations", 2)
    assert await dispatch.dispatch_waiting(sent.append, now=expired, session_factory=factory) == 2


async def test_processing_works_in_bounded_batches_and_releases_the_lease(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    await _queue(db_session, org.id, "a", "b", "c")
    monkeypatch.setattr(settings, "ai_security_ingest_batch_size", 1)
    monkeypatch.setattr(settings, "ai_security_max_batches_per_run", 2)
    factory = factory_of(db_session)
    await dispatch.dispatch_waiting(lambda _: None, session_factory=factory)
    assert (await _state(db_session, org.id)).dispatched_at is not None
    await db_session.commit()
    assert await dispatch.process_organization(org.id, session_factory=factory) is True
    assert await dispatch.process_organization(org.id, session_factory=factory) is False
    assert (await _state(db_session, org.id)).dispatched_at is None
    assert len(await stored_events(db_session, org.id)) == 3


def test_tasks_run_their_step(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(tasks, "run_async", lambda value: value)
    monkeypatch.setattr(tasks.process_activity, "delay", lambda **kw: sent.append(kw))
    monkeypatch.setattr(tasks, "dispatch_waiting", lambda send: send(org) or 1)
    monkeypatch.setattr(tasks, "ensure_partitions", lambda: ["2027-01-01"])
    monkeypatch.setattr(tasks, "purge_expired", lambda: {"events": 0})
    org = uuid4()
    assert tasks.dispatch_activity.run() == 1
    monkeypatch.setattr(tasks, "process_organization", lambda _: True)
    assert tasks.process_activity.run(organization_id=str(org)) is True
    monkeypatch.setattr(tasks, "process_organization", lambda _: False)
    assert tasks.process_activity.run(organization_id=str(org)) is False
    assert sent == [{"organization_id": str(org)}] * 2
    assert tasks.ensure_activity_partitions.run() == ["2027-01-01"]
    assert tasks.purge_activity.run() == {"events": 0}


# --- retention --------------------------------------------------------------------------


async def _aged(session: AsyncSession, org_id: UUID, *days: int) -> None:
    for sequence, age in enumerate(days, start=1):
        await session.flush()
        session.add(
            AiActivityEvent(
                organization_id=org_id,
                occurred_at=NOW - timedelta(days=age),
                sequence=sequence,
                idempotency_key=f"age:{age}",
                surface="web",
                kind="prompt",
            )
        )
    session.add(AiSecurityEngineState(organization_id=org_id, last_sequence=len(days)))


async def test_retention_uses_each_organizations_window(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    default, _ = await make_org(db_session)
    short, _ = await make_org(db_session)
    await _aged(db_session, default.id, 100, 80, 10)
    await _aged(db_session, short.id, 100, 80, 10)
    db_session.add(OrgAiSecuritySettings(organization_id=short.id, event_retention_days=30))
    db_session.add(
        OutboxMessage(
            organization_id=short.id,
            task_name=TASK_NAME,
            kwargs={},
            status="failed",
            attempts=1,
            available_at=PARKED_FROM,
            created_at=NOW - timedelta(days=91),
        )
    )
    await db_session.commit()
    factory = factory_of(db_session)
    monkeypatch.setattr(retention, "_ORGANIZATION_PAGE", 1)
    monkeypatch.setattr(settings, "ai_security_retention_batch_size", 1)
    result = await retention.purge_expired(NOW, session_factory=factory)
    assert result == {
        "partitions_dropped": 0,
        "events": 3,
        "issues": 0,
        "rejected_payloads": 1,
        "complete": True,
    }
    assert [e.idempotency_key for e in await stored_events(db_session, default.id)] == [
        "age:80",
        "age:10",
    ]
    assert [e.idempotency_key for e in await stored_events(db_session, short.id)] == ["age:10"]


async def test_retention_stops_at_its_budget_and_goes_on_next_time(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    other, _ = await make_org(db_session)
    await _aged(db_session, org.id, 100, 99, 98)
    await _aged(db_session, other.id)
    await db_session.commit()
    monkeypatch.setattr(retention, "_ORGANIZATION_PAGE", 1)
    monkeypatch.setattr(settings, "ai_security_retention_batch_size", 1)
    monkeypatch.setattr(settings, "ai_security_retention_max_batches", 2)
    factory = factory_of(db_session)
    first = await retention.purge_expired(NOW, session_factory=factory)
    assert (first["events"], first["complete"]) == (2, False)
    second = await retention.purge_expired(session_factory=factory)
    assert (second["events"], second["complete"]) == (1, True)


async def test_partition_upkeep(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    await db_session.commit()
    assert await retention.ensure_partitions(session_factory=factory_of(db_session)) == []

    class _Postgres:
        class dialect:
            name = "postgresql"

        def __init__(self) -> None:
            self.months: list[str] = []

        async def execute(self, statement: Any, params: dict[str, Any]) -> Any:
            self.months.append(str(params))
            # The first month exists already.
            value = len(self.months) > 1
            return type("R", (), {"scalar": lambda _self: value})()

    async def report(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(partitions, "report_missing_partition", report)
    conn = _Postgres()
    created = await partitions.ensure_event_partitions(conn, now=NOW, months_ahead=2)  # type: ignore[arg-type]
    assert created == ["2027-01-01", "2027-02-01"]
    assert await partitions.drop_event_partitions(conn, cutoff=NOW) == 1  # type: ignore[arg-type]


# --- settings API -----------------------------------------------------------------------


async def test_retention_settings(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.security_admin)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, admin = await seed_user(db_session, org, OrganizationRole.admin)
    first = (await cov_client.get(SETTINGS, headers=headers)).json()
    assert first == {
        "monitoring_enabled": False,
        "event_retention_days": 90,
        "issue_retention_days": 365,
        "event_retention_is_default": True,
        "issue_retention_is_default": True,
    }
    changed = await cov_client.put(SETTINGS, headers=headers, json={"event_retention_days": 30})
    assert changed.status_code == 200, changed.text
    assert changed.json()["event_retention_days"] == 30
    assert not changed.json()["event_retention_is_default"]
    back = await cov_client.put(SETTINGS, headers=headers, json={"issue_retention_days": 60})
    assert back.json()["event_retention_is_default"] and back.json()["issue_retention_days"] == 60
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert actions.count("ai_security.settings.updated") == 2
    assert (await cov_client.get(SETTINGS, headers=member)).status_code == 403
    assert (await cov_client.get(SETTINGS, headers=admin)).status_code == 200
    assert (await cov_client.put(SETTINGS, headers=admin, json={})).status_code == 403
    low = await cov_client.put(SETTINGS, headers=headers, json={"event_retention_days": 1})
    assert low.status_code == 422


@pytest.mark.isolation
async def test_settings_belong_to_one_organization(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    mine, theirs = await seed_org(db_session), await seed_org(db_session)
    _, headers = await seed_user(db_session, mine, OrganizationRole.owner)
    _, others = await seed_user(db_session, theirs, OrganizationRole.owner)
    await cov_client.put(SETTINGS, headers=headers, json={"event_retention_days": 30})
    assert (await cov_client.get(SETTINGS, headers=others)).json()["event_retention_days"] == 90


async def test_a_concurrent_first_write_is_a_conflict(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await make_org(db_session)
    db_session.add(OrgAiSecuritySettings(organization_id=org.id))
    await db_session.flush()
    service = AiSecuritySettingsService()

    async def nothing(*_: Any) -> None:
        return None

    monkeypatch.setattr(service, "_row", nothing)
    with pytest.raises(ConflictError):
        await service.update(
            db_session,
            organization_id=org.id,
            user_id=user.id,
            payload=AiSecuritySettingsRequest(),
            request_id=None,
        )


# --- migration --------------------------------------------------------------------------


def test_migration_matches_the_models_on_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration("20261220_0002_ai_activity_events")
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE users (id CHAR(32) PRIMARY KEY)"))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        inspector = sa.inspect(connection)
        for model in (AiActivityEvent, AiSecurityEngineState, OrgAiSecuritySettings):
            table = model.__table__
            columns = {item["name"]: item for item in inspector.get_columns(table.name)}
            assert set(columns) == set(table.columns.keys())
            assert all(columns[c.name]["nullable"] == c.nullable for c in table.columns)
            assert {i["name"] for i in inspector.get_indexes(table.name)} == {
                i.name for i in table.indexes
            }
        migration.downgrade()
        assert set(sa.inspect(connection).get_table_names()) == {"organizations", "users"}


def test_migration_protects_every_partition(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration("20261220_0002_ai_activity_events")
    recorder = FakePostgresOp()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    text = "\n".join(recorder.statements)
    assert "lock_timeout" in text
    assert "ai_activity_events_default ENABLE ROW LEVEL SECURITY" in text
    assert text.count("SELECT public.ai_activity_ensure_partition(DATE") == 3
    migration.downgrade()
    assert "DROP FUNCTION IF EXISTS public.ai_activity_drop_partitions" in "\n".join(
        recorder.statements
    )
