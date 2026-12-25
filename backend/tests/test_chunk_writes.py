"""Batched page and chunk writes store the rows the repository methods store."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories import chunk_writes
from app.domains.documents.repositories.chunk_writes import (
    insert_document_chunks,
    insert_document_pages,
)
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.document import Document, DocumentChunk, DocumentPage
from app.models.enums import DocumentStatus
from app.models.organization import Organization
from app.models.user import User

pytestmark = pytest.mark.both_dialects
_repository = DocumentRepository()
_VOLATILE = {"id", "document_id", "parent_chunk_id", "created_at", "updated_at"}


async def _document(session: AsyncSession) -> Document:
    suffix = uuid4().hex
    organization = Organization(name=f"CW {suffix}", slug=f"cw-{suffix}")
    session.add(organization)
    await session.flush()
    user = User(
        organization_id=organization.id,
        external_auth_id=f"cw-{suffix}",
        email=f"cw-{suffix}@example.com",
        display_name="CW",
    )
    session.add(user)
    await session.flush()
    document = Document(
        organization_id=organization.id,
        filename="a.txt",
        file_type="txt",
        uploaded_by_user_id=user.id,
        storage_bucket="documents",
        storage_object_key=f"uploads/{organization.id}/{suffix}.txt",
        status=DocumentStatus.processing.value,
        language="de",
    )
    session.add(document)
    await session.flush()
    return document


def _values(document: Document, config: str | None) -> list[dict[str, Any]]:
    base = {
        "document_id": document.id,
        "organization_id": document.organization_id,
        "fts_config": config,
        "token_count": 3,
        "embedding_model": "test-embedding",
        "index_version": "v1",
        "page_number": 1,
        "language": "de",
        "chunk_type": "text",
        "table_metadata": None,
    }
    child = {**base, "chunk_index": 1, "text": "Die Mitarbeiter reisen", "chunk_level": 1}
    parent = {**base, "chunk_index": 0, "text": "Urlaubsregelung", "chunk_level": 0}
    table = {
        **base,
        "chunk_index": 2,
        "text": "a | b",
        "chunk_level": None,
        "chunk_type": "table",
        "table_metadata": {"rows": 1},
    }
    rows = [child, parent, table]
    for row in rows:
        row.update(
            child_count=1 if row is parent else None,
            chunk_hash=f"h{row['chunk_index']}",
            qdrant_point_id=f"{document.id}:{row['chunk_index']}",
            section_path="A > B",
            source_start_offset=0,
            source_end_offset=5,
        )
    return rows


async def _stored(session: AsyncSession, document: Document) -> list[dict[str, Any]]:
    columns = [c for c in DocumentChunk.__table__.columns if c.name not in _VOLATILE]
    statement = (
        select(
            *columns,
            DocumentChunk.table_metadata.is_(None).label("sql_null"),
            DocumentChunk.parent_chunk_id.is_not(None).label("has_parent"),
        )
        .where(DocumentChunk.document_id == document.id)
        .order_by(DocumentChunk.chunk_index)
    )
    return [dict(row) for row in (await session.execute(statement)).mappings()]


@pytest.mark.parametrize("config", ["german", None])
async def test_batched_chunks_equal_repository_chunks(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, config: str | None
) -> None:
    monkeypatch.setattr(chunk_writes, "WRITE_BATCH_ROWS", 2)
    one, two = await _document(db_session), await _document(db_session)
    created: dict[int, UUID] = {}
    for values in sorted(_values(one, config), key=lambda v: v["chunk_index"]):
        parent = created.get(0) if values["chunk_index"] == 1 else None
        row = await _repository.create_document_chunk(db_session, parent_chunk_id=parent, **values)
        created[row.chunk_index] = row.id

    ids = {index: uuid4() for index in range(3)}
    rows = [
        {
            "id": ids[values["chunk_index"]],
            "parent_chunk_id": ids[0] if values["chunk_index"] == 1 else None,
            **values,
        }
        for values in _values(two, config)
    ]
    # The child comes first in the list; its parent is still inserted before it.
    await insert_document_chunks(db_session, rows)

    expected, actual = await _stored(db_session, one), await _stored(db_session, two)
    for row in (*expected, *actual):
        row.pop("organization_id")
        row["qdrant_point_id"] = row["qdrant_point_id"].rsplit(":", 1)[1]
    assert actual == expected and len(actual) == 3
    assert [row["has_parent"] for row in actual] == [False, True, False]
    parent_id = await db_session.scalar(
        select(DocumentChunk.parent_chunk_id).where(DocumentChunk.id == ids[1])
    )
    assert parent_id == ids[0]


async def test_postgresql_insert_writes_the_language_vector(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The statement for PostgreSQL, checked without a server; the test above runs it on one."""
    monkeypatch.setattr(chunk_writes, "WRITE_BATCH_ROWS", 2)
    executed: list[tuple[Any, list[dict[str, Any]]]] = []

    class _Connection:
        dialect = postgresql.dialect()

        async def execute(self, statement: Any, rows: list[dict[str, Any]]) -> None:
            executed.append((statement, rows))

    async def _connection() -> _Connection:
        return _Connection()

    document = await _document(db_session)
    rows = [{"id": uuid4(), **values} for values in _values(document, "german")]
    fake_session: Any = SimpleNamespace(connection=_connection)
    await insert_document_chunks(fake_session, rows)

    assert [len(batch) for _, batch in executed] == [2, 1]
    for statement, batch in executed:
        sql = str(statement.compile(dialect=postgresql.dialect()))
        assert "to_tsvector" in sql and "fts_source_text" in sql
        assert all(row["fts_source_text"] == row["text"] for row in batch)


async def test_no_rows_is_a_no_op(db_session: AsyncSession) -> None:
    await insert_document_chunks(db_session, [])
    await insert_document_pages(db_session, document_id=uuid4(), pages=[])


async def test_pages_are_inserted_in_batches(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chunk_writes, "WRITE_BATCH_ROWS", 2)
    document = await _document(db_session)
    pages = [SimpleNamespace(page_number=n, text=f"page {n}", char_count=6) for n in range(1, 6)]
    connection = await db_session.connection()
    statements: list[str] = []

    def listener(*args: Any) -> None:
        statements.append(args[2])

    event.listen(connection.sync_connection, "before_cursor_execute", listener)
    await insert_document_pages(db_session, document_id=document.id, pages=pages)
    event.remove(connection.sync_connection, "before_cursor_execute", listener)
    assert len(statements) == 3
    stored = await db_session.execute(
        select(DocumentPage.page_number, DocumentPage.text, DocumentPage.char_count)
        .where(DocumentPage.document_id == document.id)
        .order_by(DocumentPage.page_number)
    )
    assert [tuple(row) for row in stored] == [(n, f"page {n}", 6) for n in range(1, 6)]
