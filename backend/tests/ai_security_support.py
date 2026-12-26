"""Shared builders of the AI Protect tests (1.9.0)."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib import util
from itertools import count
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.ai_security.emit import TASK_NAME
from app.domains.ai_security.schemas.activity import ActivityBatch, ActivityEventPayload
from app.models.ai_activity import AiActivityEvent
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.connector import (
    ConnectorConnection,
    ConnectorProvider,
    ExternalItem,
    ExternalSource,
)
from app.models.data_scope import DataScopeAssignment, DataScopeLabel
from app.models.document import Document, DocumentChunk
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from app.models.user import User

VERSIONS = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def load_migration(name: str) -> ModuleType:
    spec = util.spec_from_file_location(f"migration_{name}", VERSIONS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakePostgresOp:
    """Records the SQL a migration executes on PostgreSQL."""

    def __init__(self, scalar: Any = None) -> None:
        self.statements: list[str] = []
        self._scalar = scalar

    def get_bind(self) -> SimpleNamespace:
        return SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            execute=self.execute,
            exec_driver_sql=self.execute,
        )

    def execute(self, statement: Any, *_: Any, **__: Any) -> None:
        self.statements.append(str(statement))

    def __getattr__(self, _name: str) -> Any:
        return lambda *args, **kwargs: None


async def make_org(session: AsyncSession, name: str = "Org") -> tuple[Organization, User]:
    org = Organization(name=f"{name} {uuid4().hex[:8]}", slug=f"ais-{uuid4().hex[:10]}")
    session.add(org)
    await session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"ais-{uuid4().hex}",
        email=f"ais-{uuid4().hex[:10]}@example.com",
        display_name=f"{name} Person",
    )
    session.add(user)
    await session.flush()
    return org, user


async def make_document(
    session: AsyncSession, org: Organization, user: User, **values: Any
) -> Document:
    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=values.pop("filename", f"{uuid4().hex[:6]}.txt"),
        file_type="txt",
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4()}.txt",
        status="indexed",
        **values,
    )
    session.add(document)
    await session.flush()
    return document


async def make_collection(
    session: AsyncSession,
    org: Organization,
    user: User,
    documents: list[Document] | None = None,
    **values: Any,
) -> Collection:
    collection = Collection(
        organization_id=org.id, owner_id=user.id, name=f"c-{uuid4().hex[:8]}", **values
    )
    session.add(collection)
    await session.flush()
    session.add_all(
        CollectionDocument(collection_id=collection.id, document_id=item.id)
        for item in documents or []
    )
    await session.flush()
    return collection


async def make_label(
    session: AsyncSession,
    org: Organization,
    value: str,
    *,
    scope_type: str = "customer",
    collections: list[Collection] | None = None,
    is_active: bool = True,
) -> DataScopeLabel:
    label = DataScopeLabel(
        organization_id=org.id,
        scope_type=scope_type,
        scope_value=value,
        display_name=value.title(),
        is_active=is_active,
    )
    session.add(label)
    await session.flush()
    session.add_all(
        DataScopeAssignment(organization_id=org.id, label_id=label.id, collection_id=item.id)
        for item in collections or []
    )
    await session.flush()
    return label


async def make_source(session: AsyncSession, org: Organization) -> tuple[ExternalSource, UUID]:
    """A connector source and the id of one item in it."""
    provider = ConnectorProvider(
        key=f"p-{uuid4().hex[:8]}", display_name="Provider", auth_type="none"
    )
    session.add(provider)
    await session.flush()
    connection = ConnectorConnection(
        organization_id=org.id,
        provider_id=provider.id,
        display_name="Connection",
        external_account_id=uuid4().hex,
    )
    session.add(connection)
    await session.flush()
    source = ExternalSource(
        organization_id=org.id,
        connection_id=connection.id,
        provider_source_id=uuid4().hex,
        source_type="folder",
        name="Source",
    )
    session.add(source)
    await session.flush()
    item = ExternalItem(
        organization_id=org.id,
        connection_id=connection.id,
        external_source_id=source.id,
        provider_item_id=uuid4().hex,
        item_type="cloud_file",
        title="item",
        source_url="https://example.com/item",
        content_hash="a" * 64,
        source_updated_at=datetime.now(UTC),
    )
    session.add(item)
    await session.flush()
    return source, item.id


def factory_of(session: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """Sessions on the test's own database; the test commits before the code under test runs."""
    return async_sessionmaker(
        bind=session.bind,
        class_=AsyncSession,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )


def activity(key: str | None = None, **values: Any) -> ActivityEventPayload:
    fields: dict[str, Any] = {
        "idempotency_key": key or f"test:{uuid4()}",
        "occurred_at": datetime.now(UTC),
        "surface": "web",
        "kind": "retrieve",
    }
    documents = values.pop("documents", None)
    if documents is not None:
        fields.update(document_ids=documents, document_count=len(documents))
    return ActivityEventPayload(**{**fields, **values})


_chunk_index = count()


async def make_chat(
    session: AsyncSession,
    org: Organization,
    user: User,
    documents: list[Document] | None = None,
    *,
    snippet: str = "snippet",
) -> tuple[ChatSession, ChatMessage]:
    """A chat session with one answer that cites ``documents``."""
    chat = ChatSession(organization_id=org.id, user_id=user.id, title="Chat")
    session.add(chat)
    await session.flush()
    message = ChatMessage(chat_session_id=chat.id, role="assistant", content="An answer.")
    session.add(message)
    await session.flush()
    for document in documents or []:
        chunk = DocumentChunk(
            document_id=document.id,
            chunk_index=next(_chunk_index),
            text="chunk",
            token_count=1,
            embedding_model="test",
        )
        session.add(chunk)
        await session.flush()
        session.add(
            Citation(
                chat_message_id=message.id,
                document_id=document.id,
                chunk_id=chunk.id,
                text_snippet=snippet,
            )
        )
    await session.flush()
    return chat, message


async def stored_events(session: AsyncSession, organization_id: UUID) -> list[AiActivityEvent]:
    stmt = (
        select(AiActivityEvent)
        .where(AiActivityEvent.organization_id == organization_id)
        .order_by(AiActivityEvent.sequence)
        .execution_options(populate_existing=True)
    )
    return list((await session.execute(stmt)).scalars().all())


async def queued_events(session: AsyncSession, organization_id: UUID) -> list[ActivityEventPayload]:
    """Events waiting in the outbox, oldest first."""
    stmt = (
        select(OutboxMessage)
        .where(
            OutboxMessage.organization_id == organization_id,
            OutboxMessage.task_name == TASK_NAME,
        )
        .order_by(OutboxMessage.available_at)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [event for row in rows for event in ActivityBatch.model_validate(row.kwargs).events]
