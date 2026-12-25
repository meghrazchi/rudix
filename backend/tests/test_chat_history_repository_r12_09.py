"""Chat history reads and summary writes (1.2.0, R12-09), with tenant and owner isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from chat_b2_support import seed_org_user
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.repositories.chat import ChatRepository
from app.domains.chat.repositories.history import (
    ChatHistoryRepository,
    MessageText,
    pair_turns,
)
from app.models.chat import ChatSession
from app.models.enums import ChatRole
from app.models.user import User

_chat = ChatRepository()
_history = ChatHistoryRepository()


async def _session_with_turns(
    db: AsyncSession, organization_id: UUID, user_id: UUID, turns: int
) -> UUID:
    chat_session = await _chat.create_chat_session(
        db, organization_id=organization_id, user_id=user_id, title="t"
    )
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for index in range(turns):
        for role, content in ((ChatRole.user, f"Q{index}"), (ChatRole.assistant, f"A{index}")):
            message = await _chat.create_chat_message(
                db, chat_session_id=chat_session.id, role=role.value, content=content
            )
            # SQLite keeps one-second timestamps; give each turn its own second.
            message.created_at = start + timedelta(seconds=index)
    await db.commit()
    return chat_session.id


def test_pair_turns_drops_orphan_answers_and_system_messages() -> None:
    messages = [
        MessageText("assistant", "orphan"),
        MessageText("user", "Q1"),
        MessageText("system", "note"),
        MessageText("assistant", "A1"),
        MessageText("assistant", "second answer"),
        MessageText("user", "Q2"),
    ]
    turns = pair_turns(messages)
    assert [(t.question, t.answer) for t in turns] == [("Q1", "A1"), ("Q2", "")]
    hidden = [MessageText("assistant", "orphan", restricted=True), *messages]
    assert pair_turns(hidden) == turns
    hidden.append(MessageText("assistant", "A2", restricted=True))
    assert [t.question for t in pair_turns(hidden)] == ["Q1"]


async def test_load_recent_returns_the_last_turns_and_the_summary(
    db_session: AsyncSession,
) -> None:
    user, organization = await seed_org_user(db_session)
    session_id = await _session_with_turns(db_session, organization.id, user.id, 4)
    row = await db_session.get(ChatSession, session_id)
    assert row is not None
    row.history_summary = "Earlier turns."
    await db_session.commit()

    history = await _history.load_recent(
        db_session,
        chat_session_id=session_id,
        organization_id=organization.id,
        user_id=user.id,
        recent_turns=2,
    )
    assert history is not None
    assert [(t.question, t.answer) for t in history.turns] == [("Q2", "A2"), ("Q3", "A3")]
    assert history.summary == "Earlier turns."
    assert history.prior_turn_count == 4
    assert await _history.count_messages(db_session, chat_session_id=session_id) == 8


@pytest.mark.isolation
async def test_load_recent_reads_nothing_for_another_user_or_organization(
    db_session: AsyncSession,
) -> None:
    user, organization = await seed_org_user(db_session)
    other_user, other_org = await seed_org_user(db_session)
    session_id = await _session_with_turns(db_session, organization.id, user.id, 1)
    colleague = User(
        organization_id=organization.id,
        external_auth_id=f"colleague-{uuid4().hex[:8]}",
        email=f"colleague-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(colleague)
    await db_session.commit()

    for org_id, user_id in (
        (organization.id, colleague.id),
        (other_org.id, other_user.id),
        (other_org.id, user.id),
    ):
        assert (
            await _history.load_recent(
                db_session,
                chat_session_id=session_id,
                organization_id=org_id,
                user_id=user_id,
                recent_turns=2,
            )
            is None
        )
    assert (
        await _history.load_summary_source(
            db_session,
            chat_session_id=session_id,
            organization_id=other_org.id,
            recent_messages=0,
        )
        is None
    )
    assert not await _history.store_summary(
        db_session,
        chat_session_id=session_id,
        organization_id=other_org.id,
        expected_count=0,
        summary="leak",
        covered_count=2,
    )


async def test_store_summary_only_moves_from_the_coverage_read(
    db_session: AsyncSession,
) -> None:
    user, organization = await seed_org_user(db_session)
    session_id = await _session_with_turns(db_session, organization.id, user.id, 3)

    source = await _history.load_summary_source(
        db_session, chat_session_id=session_id, organization_id=organization.id, recent_messages=2
    )
    assert source is not None
    assert source.user_id == user.id and source.covered_count == 0 and source.summary is None
    # Only the slice before the recent window is read.
    assert source.end_count == 4
    assert [m.content for m in source.messages] == ["Q0", "A0", "Q1", "A1"]

    assert await _history.store_summary(
        db_session,
        chat_session_id=session_id,
        organization_id=organization.id,
        expected_count=0,
        summary="S1",
        covered_count=2,
    )
    # A second run that read the old coverage writes nothing.
    assert not await _history.store_summary(
        db_session,
        chat_session_id=session_id,
        organization_id=organization.id,
        expected_count=0,
        summary="S-stale",
        covered_count=4,
    )
    await db_session.commit()
    updated = await _history.load_summary_source(
        db_session, chat_session_id=session_id, organization_id=organization.id, recent_messages=2
    )
    assert updated is not None
    assert (updated.summary, updated.covered_count, updated.end_count) == ("S1", 2, 4)
    # The read starts at the stored coverage.
    assert [m.content for m in updated.messages] == ["Q1", "A1"]
    # Nothing past the coverage before the window: no message is read.
    caught_up = await _history.load_summary_source(
        db_session, chat_session_id=session_id, organization_id=organization.id, recent_messages=4
    )
    assert caught_up is not None
    assert (caught_up.end_count, caught_up.messages) == (2, ())
