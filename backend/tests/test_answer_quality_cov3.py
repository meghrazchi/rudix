"""Answer quality detail: re-checks after the report has listed the answer."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.reports.services.answer_quality_service import AnswerQualityService
from app.models.chat import ChatMessage, ChatSession
from app.models.organization import Organization
from app.models.usage import UsageEvent
from app.models.user import User


async def _seed(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="Q", slug=f"q-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex}",
        email=f"{uuid4().hex}@example.com",
    )
    db.add(user)
    await db.flush()
    return org, user


async def _add_event(db: AsyncSession, org_id: UUID, message_id: UUID) -> None:
    db.add(
        UsageEvent(
            organization_id=org_id,
            user_id=None,
            event_type="trust.answer_metrics",
            created_at=datetime.now(tz=UTC),
            metadata_json={"message_id": str(message_id)},
        )
    )
    await db.flush()


def _list_in_report(
    monkeypatch: pytest.MonkeyPatch, service: AnswerQualityService, message_id: UUID
) -> list[dict[str, Any]]:
    """Make the report list the message, as it did before a concurrent change."""
    calls: list[dict[str, Any]] = []

    async def build_report(session: Any, **kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(items=[SimpleNamespace(message_id=message_id)])

    monkeypatch.setattr(service, "build_report", build_report)
    return calls


async def test_detail_is_none_when_the_message_vanished_after_the_report(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    message_id = uuid4()
    await _add_event(db_session, org.id, message_id)
    service = AnswerQualityService()
    calls = _list_in_report(monkeypatch, service, message_id)

    detail = await service.get_detail(
        db_session,
        organization_id=org.id,
        viewer_user_id=user.id,
        viewer_roles=["admin"],
        message_id=message_id,
    )

    assert detail is None
    assert len(calls) == 1
    assert calls[0]["from_at"] < calls[0]["to_at"]
    assert calls[0]["organization_id"] == org.id


async def test_detail_is_none_when_sources_became_restricted_after_the_report(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    chat = ChatSession(organization_id=org.id, user_id=user.id, title="q")
    db_session.add(chat)
    await db_session.flush()
    message = ChatMessage(chat_session_id=chat.id, role="assistant", content="secret answer")
    db_session.add(message)
    await db_session.flush()
    await _add_event(db_session, org.id, message.id)
    service = AnswerQualityService()
    _list_in_report(monkeypatch, service, message.id)
    checked: list[list[UUID]] = []

    async def source_map(session: Any, **kwargs: Any) -> tuple[dict[UUID, Any], set[UUID]]:
        checked.append(kwargs["message_ids"])
        return {}, {message.id}

    monkeypatch.setattr(service, "_source_map", source_map)

    detail = await service.get_detail(
        db_session,
        organization_id=org.id,
        viewer_user_id=user.id,
        viewer_roles=["member"],
        message_id=message.id,
    )

    assert detail is None
    assert checked == [[message.id]]
