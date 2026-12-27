"""Continue with a result in a new chat (AU-05)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.results import load, visible_parts
from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.errors import AutomationError
from app.domains.chat.repositories.chat import ChatRepository, CitationInsert
from app.models.document import DocumentChunk
from app.models.enums import ChatRole

_FOLLOW_UP_CHARS = 8000
_MAX_CITATIONS = 50
_chat = ChatRepository()


def _plain(part: dict[str, Any]) -> str:
    """One part as plain text for the chat history of a follow-up."""
    content = part["content"]
    if content.get("text"):
        return str(content["text"])
    title = content.get("title") or content.get("name")
    if not title or "value" in content:
        return ""
    details = (
        content.get("date"),
        content.get("quote"),
        content.get("problem"),
    )
    return f"- {title}" + "".join(f": {detail}" for detail in details if detail)


def _references(parts: tuple[dict[str, Any], ...]) -> list[dict[str, Any]]:
    """Cited passages first, in the order of their numbers, then the listed documents."""
    cited = [c for part in parts for c in part["content"].get("citations", ())]
    listed = [part["content"] for part in parts if part["content"].get("document_id")]
    return (cited + listed)[:_MAX_CITATIONS]


async def _citations(
    session: AsyncSession, *, organization_id: UUID, parts: tuple[dict[str, Any], ...]
) -> list[CitationInsert]:
    """The same documents as sources of the chat message, so that later answers in the chat
    follow the rules for messages with sources. A passage that was indexed again is replaced
    by the first one of its document."""
    references = _references(parts)
    documents = {UUID(item["document_id"]) for item in references}
    wanted = {UUID(item["chunk_id"]) for item in references if item.get("chunk_id")}
    rows = await session.execute(
        select(DocumentChunk.id, DocumentChunk.document_id, DocumentChunk.page_number)
        .where(
            DocumentChunk.organization_id == organization_id,
            DocumentChunk.document_id.in_(documents),
            DocumentChunk.id.in_(wanted) | (DocumentChunk.chunk_index == 0),
        )
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index)
    )
    chunks: dict[UUID, tuple[UUID, int | None]] = {}
    first: dict[UUID, tuple[UUID, int | None]] = {}
    for chunk_id, document_id, page in rows.all():
        chunks[chunk_id] = (chunk_id, page)
        first.setdefault(document_id, (chunk_id, page))
    inserts = []
    for item in references:
        document_id = UUID(item["document_id"])
        chunk_id = UUID(item["chunk_id"]) if item.get("chunk_id") else None
        chunk = chunks.get(chunk_id) if chunk_id else None
        found = chunk or first.get(document_id)
        if found is not None:
            snippet = str(item.get("snippet") or item.get("quote") or item.get("title") or "")
            inserts.append(
                CitationInsert(
                    document_id=document_id,
                    chunk_id=found[0],
                    text_snippet=snippet[:500],
                    page_number=found[1],
                )
            )
    return inserts


async def follow_up(
    session: AsyncSession, *, principal: AuthenticatedPrincipal, user_id: UUID, result_id: UUID
) -> tuple[UUID, dict[str, Any]]:
    """A new chat of the reader with the parts they may see. Returns its ID and the place the
    automation looks at; every answer in it uses the reader's own permissions."""
    organization_id = UUID(str(principal.organization_id))
    result, automation = await load(
        session, organization_id=organization_id, user_id=user_id, result_id=result_id
    )
    visible = await visible_parts(
        session, principal=principal, result=result, automation=automation
    )
    text = "\n".join(filter(None, (_plain(part) for part in visible.parts)))[:_FOLLOW_UP_CHARS]
    if not text:
        code = "result_hidden" if visible.hidden else "result_empty"
        raise AutomationError(code, "There is nothing to ask about", status_code=409)
    chat = await _chat.create_chat_session(
        session, organization_id=organization_id, user_id=user_id, title=automation.name
    )
    question = str(automation.settings.get("question") or automation.name)
    await _chat.create_chat_message(session, chat_session_id=chat.id, content=question)
    message = await _chat.create_chat_message(
        session, chat_session_id=chat.id, content=text, role=ChatRole.assistant.value
    )
    await _chat.create_citations_bulk(
        session,
        chat_message_id=message.id,
        rows=await _citations(session, organization_id=organization_id, parts=visible.parts),
    )
    return chat.id, dict(automation.settings.get("scope") or {"mode": "all"})
