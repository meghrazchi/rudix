"""Load the generated documents into a throwaway SQLite database and build their relations."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

from app.core.config import settings
from app.db.base import Base
from app.domains.documents.extraction.reference_extractor import normalize_url
from app.domains.documents.services.chunking_service import ChunkingService
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from app.models.user import User
from scripts.graph_relations.corpus import Corpus, Doc
from scripts.rag_precision.corpus import Page

START = datetime(2026, 1, 1, tzinfo=UTC)
SyncDocument = Callable[[AsyncSession, UUID, UUID], Awaitable[Any]]


@compiles(JSONB, "sqlite")
def _jsonb(_type: JSONB, _compiler: object, **_: object) -> str:
    return "JSON"


@compiles(TSVECTOR, "sqlite")
def _tsvector(_type: TSVECTOR, _compiler: object, **_: object) -> str:
    return "TEXT"


@dataclass(frozen=True)
class Chunk:
    id: UUID
    doc: Doc
    index: int
    text: str
    tokens: int


@dataclass
class World:
    ids: dict[str, UUID]
    keys: dict[str, str]
    orgs: list[UUID]
    users: list[list[UUID]] = field(default_factory=list)
    chunks: list[Chunk] = field(default_factory=list)


@asynccontextmanager
async def database(path: Path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    @event.listens_for(engine.sync_engine, "connect")
    def _connect(connection: Any, _: object) -> None:
        connection.create_function("to_tsvector", 2, lambda _c, text: text, deterministic=True)
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA journal_mode=MEMORY")

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def _tenants(session: AsyncSession) -> tuple[World, list[UUID]]:
    world = World({}, {}, [])
    connections: list[UUID] = []
    provider = ConnectorProvider(key="bench", display_name="Bench", auth_type="oauth2")
    session.add(provider)
    await session.flush()
    for number in range(2):
        org = Organization(name=f"Org {number}", slug=f"org-{number}")
        session.add(org)
        await session.flush()
        users = [
            User(organization_id=org.id, external_auth_id=f"u{number}{i}", email=f"u{number}{i}@x")
            for i in range(3)
        ]
        connection = ConnectorConnection(
            organization_id=org.id, provider_id=provider.id, display_name="Bench"
        )
        session.add_all([*users, connection])
        await session.flush()
        world.orgs.append(org.id)
        world.users.append([user.id for user in users])
        connections.append(connection.id)
    return world, connections


async def _insert(
    session: AsyncSession,
    world: World,
    connections: list[UUID],
    chunker: ChunkingService,
    doc: Doc,
    at: datetime,
) -> None:
    doc_id = uuid5(NAMESPACE_URL, doc.key)
    org = world.orgs[doc.org]
    item_id = None
    if doc.item is not None:
        item = ExternalItem(
            organization_id=org,
            connection_id=connections[doc.org],
            provider_item_id=doc.item.provider_id,
            provider_parent_id=doc.item.parent,
            item_type=doc.item.kind,
            title=doc.filename.removesuffix(".txt"),
            source_url=doc.item.url,
            content_hash="0" * 64,
            source_updated_at=at,
            metadata_json=doc.item.metadata,
        )
        session.add(item)
        await session.flush()
        item_id = item.id
    file_type = doc.filename.rpartition(".")[2]
    links = [
        {"url": normalize_url(word), "page_number": None}
        for word in doc.text.split()
        if word.startswith("https://") and file_type != "txt"
    ]
    checksum = hashlib.sha256(f"{doc.org}{doc.text}".encode()).hexdigest()
    session.add(
        Document(
            id=doc_id,
            organization_id=org,
            uploaded_by_user_id=world.users[doc.org][doc.uploader],
            filename=doc.filename,
            file_type=file_type,
            storage_bucket="documents",
            storage_object_key=f"bench/{doc_id}",
            status="indexed",
            checksum=checksum,
            created_at=at,
            language=doc.language,
            connector_external_item_id=item_id,
            reference_links=links or None,
        )
    )
    await session.flush()
    world.ids[doc.key] = doc_id
    world.keys[str(doc_id)] = doc.key
    pages = [Page(1, doc.text)]
    for chunk in await chunker.chunk(
        document_id=doc_id, pages=pages, document_context={"file_type": file_type}
    ):
        chunk_id = uuid5(doc_id, str(chunk.chunk_index))
        session.add(
            DocumentChunk(
                id=chunk_id,
                document_id=doc_id,
                organization_id=org,
                page_number=1,
                chunk_index=chunk.chunk_index,
                text=chunk.text,
                token_count=chunk.token_count,
                embedding_model="bench",
                index_version=settings.document_index_version,
                chunk_hash=hashlib.sha256(chunk.text.encode()).hexdigest(),
                chunk_type="text",
            )
        )
        world.chunks.append(Chunk(chunk_id, doc, chunk.chunk_index, chunk.text, chunk.token_count))
    await session.flush()


async def _drain(factory: async_sessionmaker[AsyncSession], sync: SyncDocument) -> int:
    """Run the relation syncs the builders queued, as the outbox relay would."""
    done = 0
    for _round in range(5):
        async with factory() as session:
            events = (await session.execute(select(OutboxMessage))).scalars().all()
            wanted = {
                (UUID(e.kwargs["organization_id"]), UUID(e.kwargs["document_id"])) for e in events
            }
            for row in events:
                await session.delete(row)
            await session.commit()
        if not wanted:
            break
        for org, doc in sorted(wanted, key=str):
            async with factory() as session:
                await sync(session, org, doc)
                await session.commit()
            done += 1
    return done


async def ingest(
    factory: async_sessionmaker[AsyncSession], corpus: Corpus, sync: SyncDocument
) -> tuple[World, int]:
    """Insert the documents one by one, syncing each as the ingestion does."""
    chunker = ChunkingService(
        strategy=settings.chunking_strategy,
        chunk_size_tokens=settings.chunk_size_tokens,
        chunk_overlap_tokens=settings.chunk_overlap_tokens,
        embedding_model="text-embedding-3-small",
    )
    async with factory() as session:
        world, connections = await _tenants(session)
        await session.commit()
    for number, doc in enumerate(corpus.docs):
        async with factory() as session:
            at = START + timedelta(hours=number)
            await _insert(session, world, connections, chunker, doc, at)
            await session.commit()
            await sync(session, world.orgs[doc.org], world.ids[doc.key])
            await session.commit()
    return world, await _drain(factory, sync)
