"""Earlier turns about a restricted document stay out of the history (1.9.0, R19-06)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat import history_summary
from app.core.config import settings
from app.domains.chat.repositories.history import ChatHistoryRepository
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.document import Document, DocumentChunk
from tests.ai_scan_support import add_chunks
from tests.ai_security_support import factory_of, make_document, make_org

pytestmark = pytest.mark.both_dialects
_history = ChatHistoryRepository()
TURNS = 5


class World:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(self) -> None:
        """Five turns; every answer cites a document of its own."""
        session = self.session
        org, user = await make_org(session)
        self.org_id, self.user_id = org.id, user.id
        chat = ChatSession(organization_id=org.id, user_id=user.id, title="t")
        chat.history_summary, chat.history_summary_message_count = "Q0 was about A0.", 2
        session.add(chat)
        await session.flush()
        self.chat_id, self.documents = chat.id, []
        start = datetime(2026, 12, 1, tzinfo=UTC)
        for index in range(TURNS):
            document = await make_document(session, org, user)
            await add_chunks(session, document, [f"Text {index}"])
            chunk = await session.scalar(
                select(DocumentChunk.id).where(DocumentChunk.document_id == document.id)
            )
            for role in ("user", "assistant"):
                message = ChatMessage(
                    chat_session_id=chat.id,
                    role=role,
                    content=f"{'Q' if role == 'user' else 'A'}{index}",
                    created_at=start + timedelta(seconds=index),
                )
                session.add(message)
                await session.flush()
            session.add(
                Citation(
                    chat_message_id=message.id,
                    document_id=document.id,
                    chunk_id=chunk,
                    text_snippet="x",
                )
            )
            self.documents.append(document)
        await session.commit()

    async def restrict(self, document: Document, value: bool = True) -> None:
        document.restricted_from_ai = value
        await self.session.commit()

    async def recent(self) -> tuple[list[str], str | None]:
        found = await _history.load_recent(
            self.session,
            chat_session_id=self.chat_id,
            organization_id=self.org_id,
            user_id=self.user_id,
            recent_turns=3,
        )
        assert found is not None
        return [turn.question for turn in found.turns], found.summary


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    built = World(db_session)
    await built.build()
    return built


async def test_a_restricted_turn_is_left_out(world: World) -> None:
    summary = "Q0 was about A0."
    assert await world.recent() == (["Q2", "Q3", "Q4"], summary)
    await world.restrict(world.documents[3])
    assert await world.recent() == (["Q2", "Q4"], summary)
    await world.restrict(world.documents[0])
    assert await world.recent() == (["Q2", "Q4"], None), "the summary may repeat A0"
    await world.restrict(world.documents[0], False)
    assert (await world.recent())[1] == summary


async def test_an_answer_is_known_after_its_document_was_indexed_again(world: World) -> None:
    """The citation rows went with the old chunks; the trust metadata names the document."""
    session = world.session
    await session.execute(delete(Citation))
    answers = await session.scalars(
        select(ChatMessage)
        .where(ChatMessage.role == "assistant")
        .order_by(ChatMessage.created_at.desc())
    )
    newest, second, *others = answers.all()
    newest.trust_metadata_json = {"citations": [{"document_id": str(world.documents[0].id)}]}
    second.trust_metadata_json = {"citations": ["?", {"document_id": "no id"}]}
    others[0].trust_metadata_json = {"citations": None}
    await session.commit()
    assert (await world.recent())[0] == ["Q2", "Q3", "Q4"]
    await world.restrict(world.documents[0])
    assert (await world.recent())[0] == ["Q2", "Q3"]


async def test_no_summary_is_made_of_a_restricted_turn(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "chat_history_recent_turns", 3)
    asked: list[list[str]] = []

    class Service:
        async def summarize(self, summary: str, turns: list, **_: object) -> SimpleNamespace:
            asked.append([turn.question for turn in turns])
            return SimpleNamespace(summary=None, usage=None)

    async def run(organization_id: UUID) -> str:
        return await history_summary.summarize_session(
            organization_id=organization_id,
            chat_session_id=world.chat_id,
            session_factory=factory_of(world.session),
            service=Service(),  # type: ignore[arg-type]
        )

    await world.restrict(world.documents[4])  # in the recent window: the summary goes on
    assert await run(world.org_id) == "failed" and asked == [["Q1"]]
    await world.restrict(world.documents[1])
    assert await run(world.org_id) == "restricted" and len(asked) == 1
