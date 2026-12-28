"""Answers of a session that cite a document kept from the assistant (R19-06).

The cited documents come from the citation rows and from the answer's stored trust metadata:
citation rows are deleted with the chunks when their document is indexed again, the metadata
stays. Without a restricted document in the organization, one indexed lookup is all it costs.
"""

from __future__ import annotations

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.schemas.activity import as_uuid
from app.models.chat import ChatMessage
from app.models.citation import Citation
from app.models.document import Document
from app.models.enums import ChatRole

_CHUNK_SIZE = 500


async def restricted_answer_ids(
    session: AsyncSession, *, chat_session_id: UUID, organization_id: UUID
) -> set[UUID]:
    restricted = select(Document.id).where(
        Document.organization_id == organization_id, Document.restricted_from_ai
    )
    if (await session.execute(restricted.limit(1))).first() is None:
        return set()
    answers = (
        ChatMessage.chat_session_id == chat_session_id,
        ChatMessage.role == ChatRole.assistant.value,
    )
    by_document: dict[UUID, set[UUID]] = defaultdict(set)
    cited = await session.execute(
        select(Citation.document_id, Citation.chat_message_id)
        .join(ChatMessage, ChatMessage.id == Citation.chat_message_id)
        .where(*answers)
    )
    for document_id, message_id in cited.all():
        by_document[document_id].add(message_id)
    stored = await session.execute(
        select(ChatMessage.id, ChatMessage.trust_metadata_json["citations"]).where(
            *answers, ChatMessage.trust_metadata_json.is_not(None)
        )
    )
    for message_id, citations in stored.all():
        for citation in citations if isinstance(citations, list) else ():
            document = as_uuid(citation.get("document_id")) if isinstance(citation, dict) else None
            if document is not None:
                by_document[document].add(message_id)
    ids, found = list(by_document), set[UUID]()
    for start in range(0, len(ids), _CHUNK_SIZE):
        rows = await session.scalars(
            restricted.where(Document.id.in_(ids[start : start + _CHUNK_SIZE]))
        )
        found.update(*(by_document[document_id] for document_id in rows.all()))
    return found
