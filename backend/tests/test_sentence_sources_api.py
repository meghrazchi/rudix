"""Sentence sources and answer flags of stored messages: history and shared answers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage
from app.models.citation import Citation
from app.models.document import Document, DocumentChunk
from tests import test_answer_shares_f259 as base

client = base.client
CHAT = "/api/v1/chat"
ANSWER = "🚀 One holds. Two holds. Three."


async def _message(
    db: AsyncSession, metadata: dict[str, Any] | None = None
) -> tuple[ChatMessage, list[Document], dict[str, str]]:
    """An answer whose first sentence rests on two files and the second on the last one."""
    org, user, _ = await base._create_org_member(db)
    _, _, message = await base._create_session_and_messages(
        db, org_id=org.id, user_id=user.id, question="Q?", answer=ANSWER
    )
    documents, chunks = [], []
    for number in range(2):
        document = Document(
            id=uuid4(),
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"file-{number}.txt",
            file_type="txt",
            storage_bucket="b",
            storage_object_key=f"k{number}",
            status="indexed",
        )
        db.add(document)
        await db.flush()
        chunk = DocumentChunk(
            id=uuid4(),
            organization_id=org.id,
            document_id=document.id,
            chunk_index=0,
            text="Text",
            token_count=1,
            embedding_model="m",
            index_version="v1",
        )
        db.add(chunk)
        await db.flush()
        db.add(
            Citation(
                chat_message_id=message.id,
                document_id=document.id,
                chunk_id=chunk.id,
                text_snippet="Text",
                created_at=datetime.now(tz=UTC) + timedelta(seconds=number),
            )
        )
        documents.append(document)
        chunks.append(str(chunk.id))
    message.trust_metadata_json = metadata or {
        "not_found": False,
        "citation_validation_failed": True,
        "verification_failed": True,
        "sentence_sources": {
            "length": 31,
            "ranges": [
                {"start": 0, "end": 13, "chunk_ids": chunks},
                {"start": 14, "end": 24, "chunk_ids": [chunks[1]]},
            ],
        },
    }
    await db.commit()
    return message, documents, base._auth_header(base._make_token(str(user.id), str(org.id)))


async def _views(
    client: AsyncClient, message: ChatMessage, headers: dict[str, str]
) -> list[dict[str, Any]]:
    """The answer in the history, in the shared chat, and as a shared answer."""
    history = await client.get(
        f"{CHAT}/sessions/{message.chat_session_id}/messages", headers=headers
    )
    shared = await client.post(
        f"{CHAT}/sessions/{message.chat_session_id}/shares", json={}, headers=headers
    )
    session = await client.get(f"{CHAT}/shared/{shared.json()['token']}", headers=headers)
    created = await client.post(f"{CHAT}/messages/{message.id}/shares", json={}, headers=headers)
    answer = await client.get(f"{CHAT}/answer-shared/{created.json()['token']}", headers=headers)
    assert (history.status_code, session.status_code, answer.status_code) == (200, 200, 200)
    (stored,) = [item for item in history.json()["items"] if item["role"] == "assistant"]
    (listed,) = [item for item in session.json()["messages"] if item["role"] == "assistant"]
    return [stored, listed, answer.json()]


def _shown(view: dict[str, Any]) -> list[tuple[int, int, list[int]]]:
    return [
        (item["start"], item["end"], item["citation_numbers"]) for item in view["sentence_sources"]
    ]


@pytest.mark.asyncio
async def test_stored_numbers_and_flags(client: AsyncClient, db_session: AsyncSession) -> None:
    message, _, headers = await _message(db_session)
    views = await _views(client, message, headers)
    for view in views:
        assert _shown(view) == [(0, 13, [1, 2]), (14, 24, [2])]
        assert view["not_found"] is False
    for view in views[:2]:
        assert view["citation_validation_failed"] is True
        assert view["verification_failed"] is True


@pytest.mark.isolation
@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["restricted", "delete_requested", "quarantined"])
async def test_a_source_withdrawn_later_is_gone_everywhere(
    change: str, client: AsyncClient, db_session: AsyncSession
) -> None:
    message, documents, headers = await _message(db_session)
    if change == "restricted":
        documents[0].restricted_from_ai = True
    else:
        documents[0].status = change
    await db_session.commit()
    for view in await _views(client, message, headers):
        assert [citation["filename"] for citation in view["citations"]] == ["file-1.txt"]
        # The remaining file is number 1 of the list the reader gets.
        assert _shown(view) == [(0, 13, [1]), (14, 24, [1])]


@pytest.mark.asyncio
async def test_messages_from_before(client: AsyncClient, db_session: AsyncSession) -> None:
    message, _, headers = await _message(db_session, {"not_found": True})
    for view in await _views(client, message, headers):
        assert view["sentence_sources"] is None
        assert view["not_found"] is True
