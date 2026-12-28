"""Reads behind an issue's timeline (R19-04); bounded and scoped to one organization."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentRun, AgentToolCall
from app.models.ai_activity import AiActivityEvent
from app.models.ai_security import AiSecurityIssue, AiSecurityIssueEvent
from app.models.chat import ChatMessage, ChatSession

# (sequence, event id, time)
StepRef = tuple[int, UUID, datetime]


class TimelineRepository:
    async def linked(
        self, session: AsyncSession, issue: AiSecurityIssue, *, after: int, limit: int
    ) -> list[StepRef]:
        link = AiSecurityIssueEvent
        rows = await session.execute(
            select(link.event_sequence, link.event_id, link.event_occurred_at)
            .where(
                link.organization_id == issue.organization_id,
                link.issue_id == issue.id,
                link.event_sequence > after,
            )
            .order_by(link.event_sequence)
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in rows.all()]

    async def surrounding(
        self, session: AsyncSession, issue: AiSecurityIssue, *, after: int, limit: int
    ) -> list[StepRef]:
        """The other events of the same run or session while the issue happened."""
        event = AiActivityEvent
        if issue.agent_run_id is not None:
            same: ColumnElement[bool] = event.agent_run_id == issue.agent_run_id
        elif issue.chat_session_id is not None:
            same = event.chat_session_id == issue.chat_session_id
        else:
            return []
        rows = await session.execute(
            select(event.sequence, event.id, event.occurred_at)
            .where(
                event.organization_id == issue.organization_id,
                same,
                event.occurred_at >= issue.first_seen_at,
                event.occurred_at <= issue.last_seen_at,
                event.sequence > after,
            )
            .order_by(event.sequence)
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in rows.all()]

    async def events(
        self, session: AsyncSession, *, organization_id: UUID, steps: Sequence[StepRef]
    ) -> dict[UUID, AiActivityEvent]:
        event = AiActivityEvent
        if not steps:
            return {}
        times = [step[2] for step in steps]
        rows = await session.execute(
            select(event).where(
                event.organization_id == organization_id,
                event.id.in_([step[1] for step in steps]),
                # Lets PostgreSQL skip the partitions outside the page.
                event.occurred_at >= min(times),
                event.occurred_at <= max(times),
            )
        )
        return {item.id: item for item in rows.scalars().all()}

    async def run_summary(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> tuple[AgentRun, int] | None:
        run = (
            await session.execute(
                select(AgentRun).where(
                    AgentRun.organization_id == organization_id, AgentRun.id == run_id
                )
            )
        ).scalar_one_or_none()
        if run is None:
            return None
        calls = await session.scalar(
            select(func.count(AgentToolCall.id)).where(
                AgentToolCall.organization_id == organization_id,
                AgentToolCall.agent_run_id == run_id,
            )
        )
        return run, int(calls or 0)

    async def answers(
        self, session: AsyncSession, *, organization_id: UUID, message_ids: Collection[UUID]
    ) -> dict[UUID, tuple[str | None, str]]:
        """``{assistant message id: (question, answer)}`` for messages of the organization."""
        if not message_ids:
            return {}
        rows = await session.execute(
            select(ChatMessage)
            .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
            .where(ChatSession.organization_id == organization_id, ChatMessage.id.in_(message_ids))
        )
        found: dict[UUID, tuple[str | None, str]] = {}
        for answer in rows.scalars().all():
            question = await session.scalar(
                select(ChatMessage.content)
                .where(
                    ChatMessage.chat_session_id == answer.chat_session_id,
                    ChatMessage.role == "user",
                    ChatMessage.created_at <= answer.created_at,
                )
                .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                .limit(1)
            )
            found[answer.id] = (question, answer.content)
        return found

    async def tool_calls(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        call_ids: Collection[str],
    ) -> dict[str, AgentToolCall]:
        if not call_ids:
            return {}
        call = AgentToolCall
        rows = await session.execute(
            select(call)
            .where(
                call.organization_id == organization_id,
                call.agent_run_id == run_id,
                call.call_id.in_(call_ids),
            )
            .order_by(call.attempt_number)
        )
        return {item.call_id: item for item in rows.scalars().all()}
