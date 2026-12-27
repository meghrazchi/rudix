"""Event-driven relation syncs (R14-03): debounce, isolation, and every change hook."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.graph.relation_events import (
    NEO4J_REASONS,
    SYNC_TASK_NAME,
    request_relation_sync,
    request_relation_sync_for_external_item,
    window_end,
)
from app.core.config import settings
from app.domains.chat.repositories.chat import ChatRepository, CitationInsert
from app.domains.collections.repositories.collections import CollectionRepository
from app.domains.collections.services.dynamic_rule_service import DynamicRuleService
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.services.version_service import create_document_version
from app.domains.metadata.repositories.metadata import DocumentMetadataRepository
from app.models.chat import ChatMessage, ChatSession
from app.models.collection import Collection
from app.models.connector import ExternalItem
from app.models.document import Document
from app.models.enums import DocumentVersionChangeReason
from app.models.metadata import MetadataField
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from app.models.user import User

NOW = datetime(2026, 12, 4, 10, 7, 30, tzinfo=UTC)


async def _org(session: AsyncSession) -> tuple[UUID, UUID]:
    suffix = uuid4().hex[:10]
    org = Organization(name=f"Ev {suffix}", slug=f"ev-{suffix}")
    session.add(org)
    await session.flush()
    user = User(organization_id=org.id, external_auth_id=suffix, email=f"{suffix}@x.test")
    session.add(user)
    await session.flush()
    return org.id, user.id


async def _doc(session: AsyncSession, org: UUID, user: UUID, **fields: Any) -> Document:
    document = Document(
        organization_id=org,
        uploaded_by_user_id=user,
        filename=f"{uuid4().hex[:6]}.txt",
        file_type=fields.pop("file_type", "txt"),
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4()}.txt",
        status="indexed",
        **fields,
    )
    session.add(document)
    await session.flush()
    return document


async def _queued(session: AsyncSession) -> list[OutboxMessage]:
    rows = await session.execute(
        select(OutboxMessage).where(OutboxMessage.task_name == SYNC_TASK_NAME)
    )
    return list(rows.scalars())


@pytest.fixture
def graph_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)


def test_window_end_is_the_end_of_the_current_window() -> None:
    window, end = window_end(NOW, 300)
    assert end == datetime(2026, 12, 4, 10, 10, tzinfo=UTC)
    assert window == int(end.timestamp() // 300) - 1
    assert window_end(end, 300)[0] == window + 1


async def test_nothing_is_queued_while_relations_are_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    org, user = await _org(db_session)
    document = await _doc(db_session, org, user)
    assert await request_relation_sync(db_session, [document.id], reason="x") == 0
    assert await request_relation_sync_for_external_item(db_session, uuid4(), reason="x") == 0
    assert await _queued(db_session) == []


async def test_changes_only_neo4j_reads_queue_nothing_without_it(
    db_session: AsyncSession,
) -> None:
    org, user = await _org(db_session)
    document = await _doc(db_session, org, user)
    for reason in NEO4J_REASONS:
        assert await request_relation_sync(db_session, [document.id], reason=reason) == 0
    assert await request_relation_sync(db_session, [document.id], reason="new_name") == 1


async def test_row_is_delayed_deduped_per_window_and_scoped(
    db_session: AsyncSession, graph_on: None
) -> None:
    org_a, user_a = await _org(db_session)
    org_b, user_b = await _org(db_session)
    a = await _doc(db_session, org_a, user_a)
    b = await _doc(db_session, org_b, user_b)
    assert await request_relation_sync(db_session, [], reason="x") == 0
    ids = [a.id, a.id, b.id, uuid4()]
    assert await request_relation_sync(db_session, ids, reason="x", now=NOW) == 2
    # Same window: collapsed. The next window: a second row.
    assert await request_relation_sync(db_session, [a.id], reason="y", now=NOW) == 0
    later = NOW + timedelta(seconds=settings.graph_relations_debounce_seconds)
    assert await request_relation_sync(db_session, [a.id], reason="y", now=later) == 1
    rows = await _queued(db_session)
    assert len(rows) == 3
    owners = {(r.kwargs["document_id"], r.organization_id) for r in rows}
    assert owners == {(str(a.id), org_a), (str(b.id), org_b)}
    for row in rows:
        assert set(row.kwargs) == {"organization_id", "document_id"}
        assert row.kwargs["organization_id"] == str(row.organization_id)
        assert row.status == "pending" and row.dedupe_key.startswith("graph_relations:")
    # Delayed rows are left to the relay: nothing is published after commit.
    assert await outbox.publish_after_commit(db_session) == []


async def test_event_is_capped_and_logged(
    db_session: AsyncSession, graph_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_relations_event_max_documents", 1)
    org, user = await _org(db_session)
    docs = [await _doc(db_session, org, user) for _ in range(2)]
    assert await request_relation_sync(db_session, [d.id for d in docs], reason="x") == 1


async def test_outbox_enqueue_with_available_at_is_not_published_after_commit(
    db_session: AsyncSession,
) -> None:
    org, _ = await _org(db_session)
    when = datetime(2030, 1, 1, tzinfo=UTC)
    message_id = await outbox.enqueue(
        db_session, organization_id=org, task_name="t", kwargs={}, available_at=when
    )
    immediate = await outbox.enqueue(db_session, organization_id=org, task_name="t", kwargs={})
    assert message_id and immediate
    row = await db_session.get(OutboxMessage, message_id)
    assert row is not None and row.available_at.replace(tzinfo=UTC) == when
    assert db_session.info["outbox_pending"][0].message_id == immediate
    assert len(db_session.info["outbox_pending"]) == 1


# --- hooks ------------------------------------------------------------------------------


async def test_collection_changes_queue_a_sync(db_session: AsyncSession, graph_on: None) -> None:
    org, user = await _org(db_session)
    document = await _doc(db_session, org, user)
    collection = Collection(organization_id=org, name="C")
    db_session.add(collection)
    await db_session.flush()
    repo = CollectionRepository()
    await repo.add_document(db_session, collection_id=collection.id, document_id=document.id)
    assert len(await _queued(db_session)) == 1
    assert await repo.remove_document(
        db_session, collection_id=collection.id, document_id=document.id
    )
    assert not await repo.remove_document(
        db_session, collection_id=collection.id, document_id=document.id
    )
    await repo.set_document_collections(
        db_session, document_id=document.id, organization_id=org, collection_ids=[collection.id]
    )
    assert len(await _queued(db_session)) == 1  # one window, one row


async def test_taxonomy_changes_queue_a_sync(db_session: AsyncSession, graph_on: None) -> None:
    org, user = await _org(db_session)
    document = await _doc(db_session, org, user)
    field = MetadataField(organization_id=org, name="dept", display_name="d", field_type="select")
    db_session.add(field)
    await db_session.flush()
    repo = DocumentMetadataRepository()
    kwargs = {"document_id": document.id, "field_id": field.id, "organization_id": org}
    await repo.upsert_value(db_session, value_text="Legal", value_json=None, **kwargs)
    assert len(await _queued(db_session)) == 1
    await db_session.execute(OutboxMessage.__table__.delete())
    await repo.upsert_value(db_session, value_text="HR", value_json=None, **kwargs)
    assert len(await _queued(db_session)) == 1
    await db_session.execute(OutboxMessage.__table__.delete())
    assert await repo.delete_value(db_session, document_id=document.id, field_id=field.id)
    assert len(await _queued(db_session)) == 1
    await db_session.execute(OutboxMessage.__table__.delete())
    assert not await repo.delete_value(db_session, document_id=document.id, field_id=field.id)
    assert await _queued(db_session) == []


async def test_trust_status_change_syncs_both_documents(
    db_session: AsyncSession, graph_on: None
) -> None:
    org, user = await _org(db_session)
    new = await _doc(db_session, org, user)
    old = await _doc(db_session, org, user)
    repo = DocumentRepository()
    await repo.update_document_trust_status(
        db_session, document_id=old.id, trust_status="superseded", superseded_by_document_id=new.id
    )
    assert {r.kwargs["document_id"] for r in await _queued(db_session)} == {
        str(old.id),
        str(new.id),
    }
    await db_session.execute(OutboxMessage.__table__.delete())
    await repo.update_document_trust_status(db_session, document_id=new.id, trust_status="current")
    assert {r.kwargs["document_id"] for r in await _queued(db_session)} == {str(new.id)}


async def test_version_promotion_queues_a_sync(db_session: AsyncSession, graph_on: None) -> None:
    org, user = await _org(db_session)
    document = await _doc(db_session, org, user)
    await create_document_version(
        db_session, document=document, change_reason=DocumentVersionChangeReason.content_update
    )
    assert [r.kwargs["document_id"] for r in await _queued(db_session)] == [str(document.id)]


async def _answer(session: AsyncSession, org: UUID, user: UUID) -> UUID:
    chat = ChatSession(organization_id=org, user_id=user, title="t")
    session.add(chat)
    await session.flush()
    message = ChatMessage(chat_session_id=chat.id, role="assistant", content="a")
    session.add(message)
    await session.flush()
    return message.id


def _insert(document: Document) -> CitationInsert:
    return CitationInsert(
        document_id=document.id,
        chunk_id=uuid4(),
        text_snippet="s",
        page_number=1,
    )


async def test_new_citations_queue_syncs_only_for_multi_document_answers(
    db_session: AsyncSession, graph_on: None
) -> None:
    org, user = await _org(db_session)
    a, b = await _doc(db_session, org, user), await _doc(db_session, org, user)
    one = await _answer(db_session, org, user)
    await ChatRepository().create_citations_bulk(
        db_session, chat_message_id=one, rows=[_insert(a), _insert(a)]
    )
    assert await _queued(db_session) == []
    two = await _answer(db_session, org, user)
    await ChatRepository().create_citations_bulk(
        db_session, chat_message_id=two, rows=[_insert(a), _insert(b)]
    )
    assert {r.kwargs["document_id"] for r in await _queued(db_session)} == {str(a.id), str(b.id)}


async def test_dynamic_collection_refresh_syncs_only_changed_documents(
    db_session: AsyncSession, graph_on: None
) -> None:
    org, user = await _org(db_session)
    pdf = await _doc(db_session, org, user, file_type="pdf")
    txt = await _doc(db_session, org, user, file_type="txt")
    collection = Collection(
        organization_id=org,
        name="Dyn",
        is_dynamic=True,
        rule_schema={
            "logic": "and",
            "conditions": [{"field": "file_type", "operator": "eq", "value": "pdf"}],
        },
    )
    db_session.add(collection)
    await db_session.flush()
    service = DynamicRuleService()
    await service.refresh_membership(db_session, collection=collection)
    assert {r.kwargs["document_id"] for r in await _queued(db_session)} == {str(pdf.id)}
    await db_session.execute(OutboxMessage.__table__.delete())
    await service.refresh_membership(db_session, collection=collection)  # nothing changed
    assert await _queued(db_session) == []
    collection.rule_schema = {
        "logic": "and",
        "conditions": [{"field": "file_type", "operator": "eq", "value": "txt"}],
    }
    await service.refresh_membership(db_session, collection=collection)
    assert {r.kwargs["document_id"] for r in await _queued(db_session)} == {
        str(pdf.id),
        str(txt.id),
    }


async def test_connector_move_and_rename_queue_a_sync(
    db_session: AsyncSession, graph_on: None
) -> None:
    from tests.test_connector_sync_f240 import HASH_A, _create_sync_context, _norm_item

    engine = ConnectorSyncEngine()
    ctx = await _create_sync_context(db_session)
    job = await engine.create_sync_job(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, name="j"
    )
    run = await engine.trigger_manual_sync(
        db_session, organization_id=ctx.org_id, connection_id=ctx.connection.id, job_id=job.id
    )
    item = _norm_item(ctx.org_id, ctx.connection.id, content_hash=HASH_A)
    await engine.differ.upsert_item_if_changed(db_session, run, item)
    existing = (
        await db_session.execute(
            select(ExternalItem).where(ExternalItem.provider_item_id == item.provider_item_id)
        )
    ).scalar_one()
    existing.provider_parent_id = "old-parent"
    document = await _doc(
        db_session, ctx.org_id, ctx.user_id, connector_external_item_id=existing.id
    )
    differ = engine.differ
    moved = item.model_copy(update={"provider_parent_id": "new-parent"})
    await differ.detect_unchanged_item_conflicts(db_session, run, existing, moved)
    assert [r.kwargs["document_id"] for r in await _queued(db_session)] == [str(document.id)]
    await db_session.execute(OutboxMessage.__table__.delete())
    existing.provider_parent_id = None
    renamed = item.model_copy(update={"title": "Renamed"})
    await differ.detect_unchanged_item_conflicts(db_session, run, existing, renamed)
    assert [r.kwargs["document_id"] for r in await _queued(db_session)] == [str(document.id)]
