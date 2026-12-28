"""Sending account emails: once, to the right person, retried only after a real failure."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.core.config import settings
from app.db import session as session_module
from app.domains.email.account import queue
from app.domains.email.account.queue import queue_account_email, send_queued_emails
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult
from app.domains.email.repositories.email_delivery import EmailDeliveryRepository
from app.domains.email.repositories.notification_preferences import (
    NotificationPreferencesRepository,
)
from app.domains.email.services import email_service as service_module
from app.domains.email.services.email_service import DELETED_RECIPIENT, EmailOutcome, EmailService
from app.domains.team.services.invitation_service import hash_invite_token, invite_expires_at
from app.models.api_key import ApiKey
from app.models.custom_role import CustomRole
from app.models.email import EmailDeliveryLog
from app.models.enums import EmailEventType
from app.models.organization import Organization
from app.models.organization_invitation import OrganizationInvitation
from app.models.user import User
from app.workers import account_email_tasks, email_tasks
from app.workers.base_task import TransientTaskError
from tests.account_email_support import (
    deliver,
    published,  # noqa: F401 - fixture
    queued_rows,
)

FAILURE = SendResult(success=False, error_detail="HTTP 500")
REFUSAL = SendResult(success=False, error_detail="HTTP 422", retryable=False)


class Provider(AbstractEmailProvider):
    def __init__(self, *results: SendResult) -> None:
        self.results = list(results)
        self.messages: list[EmailMessage] = []

    @property
    def provider_name(self) -> str:
        return "console"

    async def send(self, message: EmailMessage) -> SendResult:
        self.messages.append(message)
        return self.results.pop(0) if self.results else SendResult(success=True)


async def _user(db: AsyncSession, org: Organization | None = None, **values: Any) -> User:
    if org is None:
        org = Organization(name="Example Company", slug=f"mail-{uuid4().hex[:8]}")
        db.add(org)
        await db.flush()
    fields: dict[str, Any] = {
        "organization_id": org.id,
        "external_auth_id": f"mail-{uuid4().hex}",
        "email": f"mail-{uuid4().hex[:8]}@example.com",
        "display_name": "Mail User",
        **values,
    }
    user = User(**fields)
    db.add(user)
    await db.commit()
    return user


async def _logs(db: AsyncSession) -> list[EmailDeliveryLog]:
    rows = await db.execute(select(EmailDeliveryLog).execution_options(populate_existing=True))
    return list(rows.scalars())


async def _queue(db: AsyncSession, kind: str, user: User, **details: Any) -> None:
    await queue_account_email(
        db, kind, organization_id=user.organization_id, user_id=user.id, **details
    )
    await db.commit()
    await send_queued_emails(db)


async def test_role_change_names_the_actor_and_both_roles(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session, preferences_json='{"language": "de"}')
    actor = await _user(db_session, display_name="Sam Sample")
    custom = CustomRole(organization_id=user.organization_id, name="Team lead", permissions=[])
    foreign = CustomRole(organization_id=actor.organization_id, name="Foreign", permissions=[])
    db_session.add_all([custom, foreign])
    await db_session.commit()
    await _queue(
        db_session,
        "role_changed",
        user,
        actor_id=actor.id,
        old_role="admin",
        old_role_custom_id=foreign.id,
        new_role="member",
        new_role_custom_id=custom.id,
    )
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    message = provider.messages[0]
    assert message.to_address == user.email
    assert message.subject == "Ihre Rolle wurde geändert: Example Company"
    assert message.text_body is not None
    assert "Sam Sample" in message.text_body and "Neue Rolle: Team lead" in message.text_body
    # The name of another organization's role is never looked up.
    assert "Foreign" not in message.text_body
    # The task holds ids and role names only.
    assert user.email not in str(published) and "Sam" not in str(published)


async def test_a_repeated_task_sends_nothing_again(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    await _queue(db_session, "password_changed", user)
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    assert await deliver(db_session, published[0], provider) is EmailOutcome.already_sent
    assert len(provider.messages) == 1
    logs = await _logs(db_session)
    assert [(str(log.id), log.status) for log in logs] == [(published[0]["message_id"], "sent")]


async def test_a_failure_is_retried_with_the_same_key_and_a_refusal_is_not(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    await _queue(db_session, "password_changed", user)
    provider = Provider(FAILURE, REFUSAL)
    first = await deliver(db_session, published[0], provider)
    assert first is EmailOutcome.failed and first.should_retry
    second = await deliver(db_session, published[0], provider)
    assert second is EmailOutcome.refused and not second.should_retry
    assert {message.idempotency_key for message in provider.messages} == {
        published[0]["message_id"]
    }
    log = (await _logs(db_session))[0]
    assert log.attempt_count == 2 and log.status == "failed" and log.error_detail == "HTTP 422"


async def test_an_attempt_in_progress_is_left_alone_until_it_times_out(
    db_session: AsyncSession,
) -> None:
    user = await _user(db_session)
    repo, message_id, now = EmailDeliveryRepository(), uuid4(), datetime.now(UTC)
    row: dict[str, Any] = {
        "message_id": message_id,
        "organization_id": user.organization_id,
        "user_id": user.id,
        "event_type": EmailEventType.password_changed,
        "recipient_email": user.email,
        "subject": "s",
        "provider": "console",
    }
    assert await repo.claim(db_session, **row) == "claimed"
    await db_session.commit()
    assert await repo.claim(db_session, **row) == "in_progress"
    assert EmailOutcome.in_progress.should_retry
    later = now + timedelta(minutes=5)
    assert await repo.claim(db_session, **row, now=later) == "claimed"


async def test_in_progress_outcome(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    await _queue(db_session, "password_changed", user)

    async def busy(*_: Any, **__: Any) -> str:
        return "in_progress"

    monkeypatch.setattr(EmailDeliveryRepository, "claim", busy)
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.in_progress
    assert provider.messages == []


async def test_opt_out_stops_optional_emails_only(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    for event in (EmailEventType.account_welcome, EmailEventType.role_changed):
        await NotificationPreferencesRepository().upsert_preference(
            db_session,
            organization_id=user.organization_id,
            user_id=user.id,
            event_type=event,
            email_enabled=False,
        )
    await _queue(db_session, "account_welcome", user, role="member")
    await _queue(db_session, "role_changed", user, old_role="member", new_role="viewer")
    provider = Provider()
    opted_out = await deliver(db_session, published[0], provider)
    assert opted_out is EmailOutcome.opted_out and not opted_out.should_retry
    assert await deliver(db_session, published[1], provider) is EmailOutcome.sent
    assert len(await _logs(db_session)) == 1


async def test_switched_off_or_unusable_address(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = await _user(db_session)
    provider = Provider()
    service = EmailService(provider=provider)
    call: dict[str, Any] = {
        "organization_id": user.organization_id,
        "user_id": user.id,
        "event_type": EmailEventType.upload_failed,
        "template_name": "upload_failure.html",
        "template_context": {},
    }
    monkeypatch.setattr(settings, "email_enabled", False)
    off = await service.deliver(db_session, recipient_email=user.email, **call)
    assert off is EmailOutcome.disabled and not off.should_retry
    monkeypatch.setattr(settings, "email_enabled", True)
    two = await service.deliver(db_session, recipient_email="a@example.com,b@example.com", **call)
    assert two is EmailOutcome.refused
    assert provider.messages == []
    assert await service.send_email(db_session, recipient_email=user.email, **call) is True


async def test_old_recovery_tasks_use_the_language_of_the_reader(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    user = await _user(db_session, preferences_json='{"language": "fr"}')
    provider = Provider()
    await EmailService(provider=provider).send_email(
        db_session,
        organization_id=user.organization_id,
        user_id=user.id,
        recipient_email=user.email,
        event_type=EmailEventType.password_reset,
        template_name="password_reset.html",
        template_context={},
    )
    assert 'lang="fr"' in provider.messages[0].html_body


async def test_who_still_gets_an_email(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session, is_active=False)
    await _queue(db_session, "account_deactivated", user, actor_id=uuid4())
    await _queue(db_session, "role_changed", user, old_role="member", new_role="viewer")
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    assert "An administrator deactivated" in str(provider.messages[0].text_body)
    assert await deliver(db_session, published[1], provider) is None
    gone = {**published[0], "user_id": str(uuid4())}
    assert await deliver(db_session, gone, provider) is None
    assert await deliver(db_session, {**published[0], "user_id": None}, provider) is None
    broken = {**published[0], "message_id": str(uuid4()), "details": {"actor_id": "no-uuid"}}
    assert await deliver(db_session, broken, provider) is EmailOutcome.sent


async def test_key_name_is_looked_up_in_the_own_organization(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    key = ApiKey(
        organization_id=user.organization_id,
        name="Nightly export",
        key_prefix="rudix_abc",
        key_hash=uuid4().hex,
        scopes=[],
        created_by_id=user.id,
    )
    db_session.add(key)
    await db_session.commit()
    await _queue(db_session, "api_key_created", user, key_id=key.id)
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    assert "Name: Nightly export" in str(provider.messages[0].text_body)
    assert "rudix_abc" not in provider.messages[0].html_body


async def test_address_of_a_deleted_account_is_used_but_not_stored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    user = await _user(db_session)
    org_id, sent = user.organization_id, []
    monkeypatch.setattr(queue, "_publish", sent.append)
    await queue.send_email_to_address(
        "account_deleted",
        organization_id=org_id,
        address="gone@example.com",
        name="Gone",
        language="es",
    )
    provider = Provider()
    assert await deliver(db_session, sent[0], provider) is EmailOutcome.sent
    assert provider.messages[0].to_address == "gone@example.com"
    assert 'lang="es"' in provider.messages[0].html_body
    log = (await _logs(db_session))[0]
    assert log.user_id is None and log.recipient_email == DELETED_RECIPIENT
    assert await queued_rows(db_session) == []
    nobody = {**sent[0], "recipient": {"email": None}}
    assert await deliver(db_session, nobody, provider) is None


async def test_send_to_address_never_fails_the_request(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[Any] = []
    call: dict[str, Any] = {"address": "gone@example.com", "name": None, "language": None}
    monkeypatch.setattr(
        account_email_tasks.send_account_email, "apply_async", lambda **kw: calls.append(kw)
    )
    monkeypatch.setattr(settings, "email_enabled", False)
    await queue.send_email_to_address("account_deleted", organization_id=uuid4(), **call)
    monkeypatch.setattr(settings, "email_enabled", True)
    await queue.send_email_to_address("account_deleted", organization_id=None, **call)
    assert calls == []
    await queue.send_email_to_address("account_deleted", organization_id=uuid4(), **call)
    assert calls[0]["kwargs"]["recipient"]["email"] == "gone@example.com"

    def broken(**_: Any) -> None:
        raise ConnectionError("no broker for gone@example.com")

    monkeypatch.setattr(account_email_tasks.send_account_email, "apply_async", broken)
    with caplog.at_level(logging.DEBUG):
        await queue.send_email_to_address("account_deleted", organization_id=uuid4(), **call)
    assert "gone@example.com" not in caplog.text


# ── Invitation ────────────────────────────────────────────────────────────────


async def _invitation(
    db: AsyncSession, inviter: User | None, email: str, org_id: UUID, **values: Any
) -> OrganizationInvitation:
    fields: dict[str, Any] = {
        "organization_id": org_id,
        "email": email,
        "role": "member",
        "token_hash": hash_invite_token(uuid4().hex),
        "status": "pending",
        "expires_at": invite_expires_at(),
        "invited_by_user_id": inviter.id if inviter else None,
        **values,
    }
    invitation = OrganizationInvitation(**fields)
    db.add(invitation)
    await db.commit()
    return invitation


async def test_the_worker_makes_the_invitation_link(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    inviter = await _user(
        db_session, display_name="Sam Sample", preferences_json='{"language": "fr"}'
    )
    org = await db_session.get(Organization, inviter.organization_id)
    invited = await _user(db_session, org)
    invitation = await _invitation(db_session, inviter, invited.email, inviter.organization_id)
    await _queue(db_session, "invite", invited, invitation_id=invitation.id)
    assert published[0]["details"] == {"invitation_id": str(invitation.id)}

    provider = Provider(FAILURE)
    assert await deliver(db_session, published[0], provider) is EmailOutcome.failed
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    tokens = [
        re.findall(r"/accept-invite#token=([\w-]+)", str(message.text_body))[0]
        for message in provider.messages
    ]
    await db_session.refresh(invitation)
    # The link in the message that arrived is the one that works.
    assert invitation.token_hash == hash_invite_token(tokens[1]) != hash_invite_token(tokens[0])
    # Another content is another message for the provider.
    assert provider.messages[0].idempotency_key != provider.messages[1].idempotency_key
    text = str(provider.messages[1].text_body)
    assert "Sam Sample" in text and "Example Company" in text and "7 jours" in text
    # A repeated task keeps the link that was sent.
    assert await deliver(db_session, published[0], provider) is EmailOutcome.already_sent
    assert len(provider.messages) == 2


async def test_no_link_for_an_invitation_that_is_over(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    invited = await _user(db_session)
    org_id, address = invited.organization_id, invited.email
    other = await _user(db_session)
    cases = [
        await _invitation(db_session, None, invited.email, org_id, status="revoked"),
        await _invitation(db_session, None, "else@example.com", org_id),
        await _invitation(
            db_session, None, invited.email, org_id, expires_at=datetime.now(UTC) - timedelta(1)
        ),
        await _invitation(db_session, None, invited.email, other.organization_id),
    ]
    for invitation in cases:
        await _queue(db_session, "invite", invited, invitation_id=invitation.id)
    await _queue(db_session, "invite", invited)
    provider = Provider()
    assert [await deliver(db_session, call, provider) for call in published] == [None] * 5
    await db_session.refresh(invited)
    good = await _invitation(db_session, None, address, org_id)
    await _queue(db_session, "invite", invited, invitation_id=good.id)
    assert await deliver(db_session, published[-1], provider) is EmailOutcome.sent
    assert "An administrator invited you" in str(provider.messages[0].text_body)


async def test_a_repeated_invite_task_after_success_keeps_the_link(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    invited = await _user(db_session)
    invitation = await _invitation(db_session, None, invited.email, invited.organization_id)
    await _queue(db_session, "invite", invited, invitation_id=invitation.id)
    provider = Provider()
    assert await deliver(db_session, published[0], provider) is EmailOutcome.sent
    await db_session.refresh(invitation)
    works = invitation.token_hash
    await deliver(db_session, published[0], provider)
    await db_session.refresh(invitation)
    assert invitation.token_hash == works


# ── Queue ─────────────────────────────────────────────────────────────────────


async def test_queue_is_part_of_the_transaction(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    org_id, user_id = user.organization_id, user.id
    assert await queue_account_email(
        db_session, "mfa_enabled", organization_id=org_id, user_id=user_id
    )
    await db_session.rollback()
    assert await queued_rows(db_session) == []
    db_session.info.pop("outbox_pending", None)
    assert not await queue_account_email(
        db_session, "mfa_enabled", organization_id=None, user_id=user_id
    )
    monkeypatch.setattr(settings, "email_enabled", False)
    assert not await queue_account_email(
        db_session, "mfa_enabled", organization_id=org_id, user_id=user_id
    )
    await send_queued_emails(db_session)
    assert published == []


async def test_a_broken_broker_leaves_the_email_to_the_relay(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)

    def broken(_: Any) -> None:
        raise ConnectionError("no broker")

    monkeypatch.setattr(outbox, "_publish", broken)
    user = await _user(db_session)
    await _queue(db_session, "mfa_enabled", user)
    assert [row.status for row in await queued_rows(db_session)] == ["pending"]

    async def fails(_: Any) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(outbox, "publish_after_commit", fails)
    await send_queued_emails(db_session)  # does not raise


async def test_lock_email_is_sent_once_in_a_window(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await _user(db_session)
    other = await _user(db_session)
    for _ in range(3):
        await queue.queue_account_locked(db_session, user)
    db_session.info.pop("organization_id", None)
    await queue.queue_account_locked(db_session, other)
    await db_session.commit()
    await send_queued_emails(db_session)
    rows = await queued_rows(db_session)
    assert sorted(row.kwargs["user_id"] for row in rows) == sorted([str(user.id), str(other.id)])
    # Left to the relay, so a failed sign-in does not take longer than any other.
    assert published == [] and all(row.available_at is not None for row in rows)
    monkeypatch.setattr(settings, "email_enabled", False)
    await queue.queue_account_locked(db_session, user)
    assert len(await queued_rows(db_session)) == 2


# ── Tasks ─────────────────────────────────────────────────────────────────────


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> list[Any]:
    """Run the coroutine of a task later, in the loop of the test."""

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    waiting: list[Any] = []
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    monkeypatch.setattr(email_tasks, "run_async", waiting.append)
    monkeypatch.setattr(settings, "email_enabled", True)
    return waiting


async def test_account_task_sends_or_skips(
    db_session: AsyncSession, worker: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = Provider()
    monkeypatch.setattr(service_module, "build_email_provider", lambda: provider)
    user = await _user(db_session)
    address = user.email
    arguments: dict[str, Any] = {
        "message_id": str(uuid4()),
        "kind": "mfa_enabled",
        "organization_id": str(user.organization_id),
        "occurred_at": "2030-01-01 10:00",
        "user_id": str(user.id),
    }
    task = account_email_tasks.send_account_email
    task.run(**arguments)
    assert await worker.pop() is EmailOutcome.sent
    assert provider.messages[0].to_address == address
    task.run(**{**arguments, "user_id": str(uuid4())})
    assert await worker.pop() is None
    task.run(**{**arguments, "kind": "from_the_future"})
    assert worker == []


async def test_plain_task_keeps_its_id_as_message_id(
    db_session: AsyncSession, worker: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = Provider()
    monkeypatch.setattr(service_module, "build_email_provider", lambda: provider)
    user = await _user(db_session)
    email_tasks.send_transactional_email.run(
        organization_id=str(user.organization_id),
        user_id=str(user.id),
        recipient_email=user.email,
        event_type="upload_failed",
        template_name="upload_failure.html",
        template_context={"document_name": "a.pdf"},
        subject="Upload failed",
    )
    assert await worker.pop() is EmailOutcome.sent
    assert "a.pdf" in str(provider.messages[0].text_body)
    same = uuid4()
    assert email_tasks.message_id_of(str(same)) == same
    assert email_tasks.message_id_of(None) != email_tasks.message_id_of(None)


@pytest.mark.parametrize(
    ("result", "retried"),
    [
        (EmailOutcome.failed, True),
        (EmailOutcome.in_progress, True),
        (EmailOutcome.refused, False),
        (EmailOutcome.disabled, False),
        (EmailOutcome.opted_out, False),
        (EmailOutcome.sent, False),
        (None, False),
        (OperationalError("insert a@example.com", {}, Exception()), True),
        (OSError("a@example.com"), True),
        (RuntimeError("a@example.com"), False),
    ],
)
def test_only_a_real_failure_is_retried(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    result: EmailOutcome | Exception | None,
    retried: bool,
) -> None:
    def fake(coroutine: Any) -> Any:
        coroutine.close()
        if isinstance(result, Exception):
            raise result
        return result

    async def send(_: AsyncSession) -> None:
        return None

    monkeypatch.setattr(email_tasks, "run_async", fake)
    call = {"event_type": "role_changed", "organization_id": "o", "message_id": "m"}
    with caplog.at_level(logging.DEBUG):
        if retried:
            with pytest.raises(TransientTaskError) as raised:
                email_tasks.run_send(send, **call)
            assert "example.com" not in str(raised.value)
            assert raised.value.__cause__ is None
        else:
            email_tasks.run_send(send, **call)
    assert "example.com" not in caplog.text


def test_every_outcome_has_a_metric_status() -> None:
    assert set(service_module._METRIC) == set(EmailOutcome)
