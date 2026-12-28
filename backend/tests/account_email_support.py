"""Fixtures and helpers for the account email tests: nothing here reaches a broker or provider."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.config import settings
from app.domains.email.account.delivery import AccountEmailRequest, deliver_account_email
from app.domains.email.account.queue import ACCOUNT_EMAIL_TASK
from app.domains.email.providers.base import AbstractEmailProvider
from app.domains.email.services.email_service import EmailOutcome, EmailService
from app.models.outbox import OutboxMessage


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Switch email on and collect the task arguments of every account email."""
    calls: list[dict[str, Any]] = []

    def publish(dispatch: outbox.PendingDispatch) -> None:
        if dispatch.task_name == ACCOUNT_EMAIL_TASK:
            calls.append(dispatch.kwargs)

    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(outbox, "_publish", publish)
    return calls


async def queued_rows(db_session: AsyncSession) -> list[OutboxMessage]:
    rows = await db_session.execute(
        select(OutboxMessage)
        .where(OutboxMessage.task_name == ACCOUNT_EMAIL_TASK)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


async def deliver(
    db_session: AsyncSession, call: dict[str, Any], provider: AbstractEmailProvider
) -> EmailOutcome | None:
    """What the worker does with one published task, in the session of the test."""
    outcome = await deliver_account_email(
        db_session,
        AccountEmailRequest(
            message_id=UUID(call["message_id"]),
            kind=call["kind"],
            organization_id=UUID(call["organization_id"]),
            user_id=UUID(call["user_id"]) if call.get("user_id") else None,
            occurred_at=call["occurred_at"],
            details=call["details"],
            recipient=call.get("recipient"),
        ),
        service=EmailService(provider=provider),
    )
    # As the task does: only what ``deliver`` committed itself stays.
    await db_session.rollback()
    return outcome


def kinds(calls: list[dict[str, Any]]) -> list[str]:
    return [call["kind"] for call in calls]
