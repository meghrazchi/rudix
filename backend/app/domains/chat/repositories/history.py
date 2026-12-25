"""Reads and writes of chat history for follow-up questions (1.2.0, R12-09).

Every query is scoped by organization (and, on the request path, by the session's owner), so
a session id from another organization or user reads nothing and writes nothing.

A turn whose answer cites a document that a data scan policy keeps from the assistant
(``documents.restricted_from_ai``, R19-06) is not handed to a model: it is left out of the recent
turns, and a summary that may hold it is neither used nor extended while the restriction lasts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.repositories.chat import ChatRepository, message_sort_columns
from app.domains.chat.repositories.restricted_turns import restricted_answer_ids
from app.domains.chat.services.conversation_history import ConversationHistory, HistoryTurn
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import ChatRole


@dataclass(frozen=True)
class MessageText:
    role: str
    content: str
    # The answer cites a document that is kept from the assistant.
    restricted: bool = False


@dataclass(frozen=True)
class SummarySource:
    """What the summary task reads: the owner, the stored summary, and only the messages
    between the stored coverage and the recent window (``messages[covered_count:end_count]``
    of the session, oldest first)."""

    user_id: UUID
    summary: str | None
    covered_count: int
    end_count: int
    messages: tuple[MessageText, ...]
    # An older turn cites a document that is kept from the assistant.
    restricted: bool = False


def pair_turns(messages: Sequence[MessageText]) -> tuple[HistoryTurn, ...]:
    """Messages (oldest first) as question/answer turns; an answer without its question
    (cut off by the window), system messages, and restricted turns are dropped."""
    turns: list[HistoryTurn] = []
    kept: list[bool] = []
    for message in messages:
        if message.role == ChatRole.user.value:
            turns.append(HistoryTurn(question=message.content))
            kept.append(True)
        elif message.role == ChatRole.assistant.value and turns and not turns[-1].answer:
            turns[-1] = HistoryTurn(question=turns[-1].question, answer=message.content)
        if message.restricted and kept:
            kept[-1] = False
    return tuple(turn for turn, keep in zip(turns, kept, strict=True) if keep)


class ChatHistoryRepository:
    def __init__(self, chat_repository: ChatRepository | None = None) -> None:
        self._chat = chat_repository or ChatRepository()

    async def load_recent(
        self,
        session: AsyncSession,
        *,
        chat_session_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        recent_turns: int,
    ) -> ConversationHistory | None:
        """The summary and the last ``recent_turns`` turns of the user's own session;
        ``None`` when the session is not theirs."""
        row = (
            await session.execute(
                select(ChatSession.history_summary).where(
                    ChatSession.id == chat_session_id,
                    ChatSession.organization_id == organization_id,
                    ChatSession.user_id == user_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        newest_first = await self._chat.list_chat_messages(
            session,
            chat_session_id=chat_session_id,
            limit=recent_turns * 2,
            descending=True,
        )
        restricted = await restricted_answer_ids(
            session, chat_session_id=chat_session_id, organization_id=organization_id
        )
        messages = [
            MessageText(m.role, m.content, restricted=m.id in restricted)
            for m in reversed(newest_first)
        ]
        # The summary covers only messages older than these.
        summary_usable = restricted <= {m.id for m in newest_first}
        prior = (
            await session.execute(
                select(func.count(ChatMessage.id)).where(
                    ChatMessage.chat_session_id == chat_session_id,
                    ChatMessage.role == ChatRole.user.value,
                )
            )
        ).scalar_one()
        return ConversationHistory(
            turns=pair_turns(messages)[-recent_turns:],
            summary=row.history_summary if summary_usable else None,
            prior_turn_count=int(prior),
        )

    async def count_messages(self, session: AsyncSession, *, chat_session_id: UUID) -> int:
        return await self._chat.count_chat_messages(session, chat_session_id=chat_session_id)

    async def load_summary_source(
        self,
        session: AsyncSession,
        *,
        chat_session_id: UUID,
        organization_id: UUID,
        recent_messages: int,
    ) -> SummarySource | None:
        """The session's summary state and the messages not yet summarized, leaving out the
        last ``recent_messages``; ``None`` when the session does not exist in
        ``organization_id``. Only that slice is read, never the whole conversation."""
        chat_session = (
            await session.execute(
                select(ChatSession).where(
                    ChatSession.id == chat_session_id,
                    ChatSession.organization_id == organization_id,
                )
            )
        ).scalar_one_or_none()
        if chat_session is None:
            return None
        covered = chat_session.history_summary_message_count or 0
        total = await self.count_messages(session, chat_session_id=chat_session_id)
        end = max(0, total - recent_messages)
        restricted = await restricted_answer_ids(
            session, chat_session_id=chat_session_id, organization_id=organization_id
        )
        if restricted:
            recent = await self._chat.list_chat_messages(
                session, chat_session_id=chat_session_id, limit=recent_messages, descending=True
            )
            restricted -= {message.id for message in recent}
        rows: Sequence[Any] = ()
        if end > covered:
            rows = (
                await session.execute(
                    select(ChatMessage.role, ChatMessage.content)
                    .where(ChatMessage.chat_session_id == chat_session_id)
                    .order_by(*(column.asc() for column in message_sort_columns()))
                    .offset(covered)
                    .limit(end - covered)
                )
            ).all()
        return SummarySource(
            user_id=chat_session.user_id,
            summary=chat_session.history_summary,
            covered_count=covered,
            end_count=end,
            messages=tuple(MessageText(m.role, m.content) for m in rows),
            restricted=bool(restricted),
        )

    async def store_summary(
        self,
        session: AsyncSession,
        *,
        chat_session_id: UUID,
        organization_id: UUID,
        expected_count: int,
        summary: str,
        covered_count: int,
    ) -> bool:
        """Write the summary when the stored coverage is still ``expected_count``; ``False``
        when another run moved it (nothing is written then)."""
        result = await session.execute(
            update(ChatSession)
            .where(
                ChatSession.id == chat_session_id,
                ChatSession.organization_id == organization_id,
                func.coalesce(ChatSession.history_summary_message_count, 0) == expected_count,
            )
            .values(history_summary=summary, history_summary_message_count=covered_count)
            .execution_options(synchronize_session=False)
        )
        return int(getattr(result, "rowcount", 0) or 0) == 1
