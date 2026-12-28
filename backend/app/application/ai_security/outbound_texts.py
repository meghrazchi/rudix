"""The exact text an exit is about to send, for the outbound guard (R19-07).

Each loader reads what the receiving side will be shown (the shared answer and session pages, a
webhook body, the arguments of a tool), in the same way as the code that shows it. They run only
when the guard is on.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.schemas.activity import as_uuid
from app.domains.chat.repositories.chat import ChatRepository
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.document import Document

TextLoader = Callable[[], Awaitable[Sequence[str]]]

# The shared session page shows this many messages.
SHARED_MESSAGES = 500
_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_FIXED_WORD = re.compile(r"[a-z][a-z_]{0,63}")
_chat = ChatRepository()


def ready(texts: Sequence[str]) -> TextLoader:
    async def load() -> Sequence[str]:
        return texts

    return load


def leaves(value: Any) -> list[str]:
    """Every string, whole number, and object key of a JSON value, without recursion. The
    caller's size limits bound it; a cap here would let text pass unread.

    Ids and fractions are left out: their digits look like card and phone numbers. Repeated
    keys, as in a list of rows, count once."""
    found: list[str] = []
    keys: dict[str, None] = {}
    stack = [value]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            keys.update(dict.fromkeys(map(str, node)))
            stack += node.values()
        elif isinstance(node, list | tuple):
            stack += node
        elif isinstance(node, float):
            if node.is_integer():  # a number that went through JavaScript
                found.append(str(int(node)))
        elif node is not None and not isinstance(node, bool):
            found.append(str(node))
    return [text for text in (*found[::-1], *keys) if not _ID.fullmatch(text)]


def content_of(data: Any) -> list[str]:
    """What a webhook's ``data`` holds beyond ids and fixed words."""
    return [
        text for text in leaves(data) if as_uuid(text) is None and not _FIXED_WORD.fullmatch(text)
    ]


async def _citation_texts(
    session: AsyncSession, organization_id: UUID, message_ids: Sequence[UUID]
) -> list[str]:
    rows = await session.execute(
        select(Citation.text_snippet, Document.filename)
        .join(Document, Document.id == Citation.document_id)
        .where(
            Citation.chat_message_id.in_(message_ids), Document.organization_id == organization_id
        )
        .order_by(Citation.id)
    )
    return [text for row in rows.all() for text in row if text]


def shared_answer(session: AsyncSession, organization_id: UUID, message_id: UUID) -> TextLoader:
    """The question, the answer, and its citations (``get_shared_answer``)."""

    async def load() -> Sequence[str]:
        answer = (
            await session.execute(
                select(ChatMessage)
                .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
                .where(ChatMessage.id == message_id, ChatSession.organization_id == organization_id)
            )
        ).scalar_one()
        question = await session.scalar(
            select(ChatMessage.content)
            .where(
                ChatMessage.chat_session_id == answer.chat_session_id,
                ChatMessage.role == "user",
                ChatMessage.created_at < answer.created_at,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        cited = await _citation_texts(session, organization_id, [message_id])
        return [question or "", answer.content, *cited]

    return load


class SharedSession:
    """The title and messages of a session (``get_shared_session``). ``until`` is the time of
    the last one that was read: the share shows no later message, because nobody checked it.
    ``None``: nothing was read (the guard is off, or its check failed before that)."""

    def __init__(self, session: AsyncSession, organization_id: UUID, chat: ChatSession) -> None:
        self._session = session
        self._organization_id = organization_id
        self._chat_id, self._title, self._start = chat.id, chat.title, chat.created_at
        self.until: datetime | None = None

    async def __call__(self) -> Sequence[str]:
        messages = await _chat.list_chat_messages(
            self._session, chat_session_id=self._chat_id, limit=SHARED_MESSAGES
        )
        self.until = messages[-1].created_at if messages else self._start
        cited = await _citation_texts(
            self._session, self._organization_id, [message.id for message in messages]
        )
        return [self._title or "", *(message.content for message in messages), *cited]
